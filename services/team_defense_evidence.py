"""waiver.defense_matchup_evidence.v1: observed team-defense and opponent-offense statistics for the Waivers Defense Options section.

Source: nflverse stats_team_week (one row per team per game; nflverse data, CC BY 4.0). The scheduled nflverse refresh
(refresh_opportunity_evidence.py) downloads it, keeps regular-season rows through the latest week the stored automated nflverse schedule marks
complete, and publishes them to instance/nflverse-team-defense.json in one atomic replace; a failed refresh writes nothing. Viewing /waivers only
reads that file and the stored schedule.

Everything here is descriptive: per-game averages over completed games with their sample sizes. A missing value is never a zero, nothing is
projected, scored, rated, or ranked, and a comparison names a defense only when every observed indicator favors it or is even. It never changes a
waiver move, a protection, a FAAB figure, or the order of anything.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from services.game_lock import SCHEDULE_SOURCE_PREFIX, kickoff_display, utc_datetime
from services.integrity.integrity_service import opportunity_evidence_threshold
from services.player_opportunity_calculation import _opportunity_freshness
from services.team_codes import canonical_team
from services.waiver_role_evidence import completed_week_boundary

CONTRACT_ID = "waiver.defense_matchup_evidence.v1"
SOURCE_KEY = "stats_team_week"
RELEASE_URL = "https://github.com/nflverse/nflverse-data/releases/download/stats_team/stats_team_week_{season}.csv.gz"
TIMESTAMP_URL = "https://github.com/nflverse/nflverse-data/releases/download/stats_team/timestamp.txt"
EVIDENCE_FILE = "nflverse-team-defense.json"
SOURCE_LABEL = "nflverse stats_team_week"
ATTRIBUTION = "nflverse data (CC BY 4.0)"
AUTOMATED_SOURCE = "automated:nflverse"
RECENT_GAMES = 4
STAT_FIELDS = ("def_sacks", "def_interceptions", "fumble_recovery_opp", "def_tds", "sacks_suffered", "passing_interceptions", "fumbles_lost_total")
REQUIRED_COLUMNS = frozenset({"season", "week", "season_type", "team", "opponent_team", "game_id", *STAT_FIELDS})
MISSING_TEXT = {"", "NA", "NAN", "NULL", "NONE"}
CURRENT_FRESHNESS = ("FRESH", "AGING")
EASTERN = ZoneInfo("America/New_York")
# Every indicator is oriented so that a higher value is better for the defense it describes: its own sacks and takeaways, and the sacks and
# giveaways its opponent's offense has allowed.
INDICATORS = (("sacks", "defense", ("def_sacks",), "Sacks per game"),
              ("takeaways", "defense", ("def_interceptions", "fumble_recovery_opp"), "Takeaways per game (interceptions + fumble recoveries)"),
              ("sacks_allowed", "opponent", ("sacks_suffered",), "Opponent offense: sacks allowed per game"),
              ("giveaways", "opponent", ("passing_interceptions", "fumbles_lost_total"), "Opponent offense: giveaways per game (interceptions + fumbles lost)"))
SHORT_LABELS = {"sacks": "sacks", "takeaways": "takeaways", "sacks_allowed": "opponent sacks allowed", "giveaways": "opponent giveaways"}
WINDOWS = (("season", "season to date"), ("recent", f"last {RECENT_GAMES} games"))
CALL_RULE = (f"A defense is named only when every observed indicator — season to date and over each team's last {RECENT_GAMES} games — favors it "
             "or is even; otherwise the indicators are mixed and no winner is named. Defensive touchdowns are shown but not compared (rare events).")
POINTS_ALLOWED_MISSING = ("Points allowed, a major part of this league's defense scoring, is not in this source, and the stored schedule keeps only each "
                          "game's final margin, so it is not shown or compared.")
NOT_A_PROJECTION = ("Observed results from completed games, not a projection; opponents' figures are not adjusted for the defenses they faced, and "
                    "playoff matchups use the statistics available today.")
INJURY_NOTE = ("Sleeper's current injury listing for each team's top-of-depth-chart defenders; screening only, not part of any comparison. Designations "
               "can be carried over from the last game until this week's practice reports.")
INJURY_ORDER = {"OUT": 0, "IR": 0, "PUP": 0, "SUS": 0, "DOUBTFUL": 1, "QUESTIONABLE": 2}
DEFENSIVE_POSITIONS = frozenset({"DL", "DE", "DT", "NT", "EDGE", "LB", "OLB", "ILB", "MLB", "DB", "CB", "S", "SS", "FS"})


def _int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _stat(value: Any) -> tuple[float | int | None, bool]:
    """A verified number, or None when the source leaves it blank or NA (unavailable, never zero); the flag marks an unusable value."""
    if value is None or str(value).strip().upper() in MISSING_TEXT:
        return None, False
    try:
        number = float(str(value).strip())
    except ValueError:
        return None, True
    if not math.isfinite(number) or number < 0:
        return None, True
    return (int(number) if number.is_integer() else number), False


def _source_time(text: str) -> str:
    """nflverse timestamp.txt ('2026-12-08 16:19:35 EST') as UTC ISO time; an unknown or contradictory zone is rejected, never guessed."""
    try:
        wall, zone = str(text or "").strip().rsplit(" ", 1)
        stamp = datetime.strptime(wall, "%Y-%m-%d %H:%M:%S").replace(tzinfo=EASTERN)
    except (TypeError, ValueError) as exc:
        raise ValueError("NFLVERSE_TEAM_STATS_SOURCE_TIMESTAMP_INVALID") from exc
    if zone not in ("EST", "EDT") or stamp.tzname() != zone:
        raise ValueError("NFLVERSE_TEAM_STATS_SOURCE_TIMEZONE_UNVERIFIED")
    return stamp.astimezone(timezone.utc).isoformat()


def normalize_team_weeks(rows: Sequence[Mapping[str, Any]] | None, *, season: int, through_week: int) -> dict[str, Any]:
    """One verified row per team and completed regular-season week of `season`, with canonical (Sleeper) team codes. Rows from another season,
    the postseason, or a week after `through_week` are excluded and counted, and so are rows whose team identity does not resolve. Identical
    duplicates collapse; conflicting duplicates are all excluded, so the week is reported incomplete instead of picking one."""
    rows = list(rows or [])
    missing = sorted(REQUIRED_COLUMNS.difference(rows[0] if rows else ()))
    if missing:
        raise ValueError(f"NFLVERSE_TEAM_STATS_SCHEMA_UNVERIFIED: {missing}")
    excluded, invalid, kept, conflicts = Counter(), Counter(), {}, set()
    for raw in rows:
        if str(raw.get("season") or "").strip() != str(season):
            excluded["OTHER_SEASON"] += 1
            continue
        if str(raw.get("season_type") or "").strip().upper() != "REG":
            excluded["NOT_REGULAR_SEASON"] += 1
            continue
        week = _int(raw.get("week"))
        if week is None or week < 1:
            excluded["WEEK_INVALID"] += 1
            continue
        if week > through_week:
            excluded["WEEK_NOT_COMPLETED"] += 1
            continue
        team, opponent = canonical_team(raw.get("team")), canonical_team(raw.get("opponent_team"))
        if not team or not opponent or team == opponent:
            excluded["TEAM_IDENTITY_UNRESOLVED"] += 1
            continue
        row: dict[str, Any] = {"week": week, "team": team, "opponent": opponent, "game_id": str(raw.get("game_id") or "").strip() or None}
        for field in STAT_FIELDS:
            row[field], unusable = _stat(raw.get(field))
            invalid[field] += unusable
        key = (week, team)
        if key in conflicts:
            excluded["DUPLICATE_CONFLICT"] += 1
        elif key in kept:
            if kept[key] == row:
                excluded["DUPLICATE_IDENTICAL"] += 1
            else:
                del kept[key]
                conflicts.add(key)
                excluded["DUPLICATE_CONFLICT"] += 2
        else:
            kept[key] = row
    ordered = sorted(kept.values(), key=lambda item: (item["week"], item["team"]))
    return {"rows": ordered, "weeks": sorted({row["week"] for row in ordered}), "excluded": dict(sorted(excluded.items())),
            "invalid_values": {field: count for field, count in sorted(invalid.items()) if count},
            "missing_values": {field: sum(row[field] is None for row in ordered) for field in STAT_FIELDS},
            "reconciliation": _cross_check(ordered)}


def _cross_check(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Each defense's own figures against the opposing offense's figures for the same game. Informational only: every statistic is always taken
    from its own team's row (a defense's sacks from its row, an offense's sacks allowed from the offense's row)."""
    by_key = {(row["week"], row["team"]): row for row in rows}
    pairs = {"sack_differences": ("def_sacks", "sacks_suffered"), "interception_differences": ("def_interceptions", "passing_interceptions"),
             "fumble_recovery_differences": ("fumble_recovery_opp", "fumbles_lost_total")}
    result = {"team_games_checked": 0, "opponent_row_unmatched": 0, **{name: 0 for name in pairs}}
    for row in rows:
        other = by_key.get((row["week"], row["opponent"]))
        if not other or other["opponent"] != row["team"]:
            result["opponent_row_unmatched"] += 1
            continue
        result["team_games_checked"] += 1
        for name, (mine, theirs) in pairs.items():
            if row[mine] is not None and other[theirs] is not None and row[mine] != other[theirs]:
                result[name] += 1
    return result


def build_team_defense_evidence(path: str | Path, *, season: int, through_week: int, now: datetime | None = None) -> dict[str, Any]:
    """Acquire and validate one stats_team_week artifact (read-only download). Only the release URL counts as the automated source; anything
    else is labelled unverified and can never be published."""
    from imports.import_nflverse_weekly_stats import load_weekly_stats
    from urllib.request import urlopen
    location = str(path)
    verified = location == RELEASE_URL.format(season=season)
    rows, checksum = load_weekly_stats(path)
    recorded = _source_time(urlopen(TIMESTAMP_URL, timeout=30).read().decode("utf-8-sig")) if verified else None
    retrieved = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    normalized = normalize_team_weeks(rows, season=season, through_week=through_week)
    source = AUTOMATED_SOURCE if verified else (f"remote:unverified:{location}" if location.startswith(("http://", "https://")) else f"fixture:{Path(location).name}")
    return {"contract_id": CONTRACT_ID, "season": int(season), "through_week": int(through_week), **normalized,
            "provenance": {"source": source, "source_authority": AUTOMATED_SOURCE if verified else "UNVERIFIED", "source_location": location,
                           "version": f"stats_team_week_{season}", "checksum": checksum, "source_recorded_at": recorded, "retrieved_at": retrieved,
                           "attribution": ATTRIBUTION}}


def publication_blocker(evidence: Mapping[str, Any]) -> str | None:
    provenance = evidence.get("provenance") or {}
    if provenance.get("source_authority") != AUTOMATED_SOURCE:
        return "NFLVERSE_TEAM_STATS_SOURCE_UNVERIFIED"
    if not provenance.get("source_recorded_at") or not provenance.get("retrieved_at"):
        return "NFLVERSE_TEAM_STATS_TIMESTAMPS_UNAVAILABLE"
    if not evidence.get("rows"):
        return "NFLVERSE_TEAM_STATS_NO_COMPLETED_ROWS"
    return None


def _load(path: str | Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def publish_team_defense(path: str | Path, evidence: Mapping[str, Any], *, now: datetime | None = None) -> int:
    """Replace the stored evidence in one atomic rename. Nothing is written when the evidence is unverified, or when it would drop a team-week the
    stored file already holds for this season (a shrunken artifact never replaces fuller verified data)."""
    blocker = publication_blocker(evidence)
    if blocker:
        raise ValueError(blocker)
    path = Path(path)
    stored = _load(path)
    if stored and _int(stored.get("season")) == _int(evidence.get("season")):
        new = {(row["week"], row["team"]) for row in evidence["rows"]}
        lost = {(row.get("week"), row.get("team")) for row in stored.get("rows") or [] if isinstance(row, Mapping)} - new
        if lost:
            raise ValueError(f"NFLVERSE_TEAM_STATS_COVERAGE_REGRESSION: {len(lost)} stored team-weeks are missing from the new artifact")
    payload = {**evidence, "published_at": (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()}
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as output:
            json.dump(payload, output, sort_keys=True, default=str)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return len(evidence["rows"])


def stored_summary(path: str | Path, season: int) -> dict[str, Any]:
    """What the evidence file holds for the season before a refresh (the refresh's stored_before entry)."""
    payload = _load(path)
    rows = [row for row in (payload or {}).get("rows") or [] if isinstance(row, Mapping)] if payload and _int(payload.get("season")) == _int(season) else []
    provenance = (payload or {}).get("provenance") or {} if rows else {}
    weeks = [row.get("week") for row in rows if _int(row.get("week"))]
    return {"rows": len(rows), "first_week": min(weeks) if weeks else None, "last_week": max(weeks) if weeks else None,
            "oldest_retrieved_at": provenance.get("retrieved_at"), "newest_retrieved_at": provenance.get("retrieved_at"),
            "source_recorded_at": provenance.get("source_recorded_at"), "checksums": [provenance["checksum"]] if provenance.get("checksum") else []}


def _schedule_games(schedule_rows: Sequence[Mapping[str, Any]] | None) -> dict[tuple[int, str], dict[str, Any]]:
    games = {}
    for row in schedule_rows or []:
        if not isinstance(row, Mapping):
            continue
        week, home, away = _int(row.get("week")), canonical_team(row.get("home_team")), canonical_team(row.get("away_team"))
        if not week or not home or not away:
            continue
        games[(week, home)] = {"opponent": away, "home": True, "text": f"vs {away}"}
        games[(week, away)] = {"opponent": home, "home": False, "text": f"@{home}"}
    return games


# Public name for other read-only consumers (My Team DEF rule); same function, unchanged behavior.
schedule_games = _schedule_games


def _time_text(value: Any) -> str | None:
    stamp = utc_datetime(value)
    return kickoff_display(stamp) if stamp else None


def read_team_defense(path: str | Path, *, season: Any, schedule_rows: Sequence[Mapping[str, Any]] | None, environ: Mapping[str, str] | None = None,
                      now: Any = None) -> dict[str, Any]:
    """The stored evidence as /waivers may use it (file read only). It is CURRENT only when it covers every team that played in every completed
    week, each row's opponent matches the stored nflverse schedule, and it was retrieved within the opportunity.evidence.v1 limit. Otherwise it is
    NOT_CURRENT (rows are still shown, labelled, and never compared), UNAVAILABLE, or BLOCKED."""
    threshold = opportunity_evidence_threshold(environ)
    completed = completed_week_boundary(schedule_rows)
    view: dict[str, Any] = {"contract_id": CONTRACT_ID, "source": SOURCE_KEY, "label": SOURCE_LABEL, "attribution": ATTRIBUTION, "season": season,
                            "rows": [], "currency": "UNAVAILABLE", "completeness": "UNAVAILABLE", "freshness_state": "UNAVAILABLE",
                            "verified_through_week": 0, "completed_through_week": completed, "stored_through_week": None, "retrieved_at": None,
                            "source_recorded_at": None, "threshold_id": threshold["id"], "threshold_seconds": threshold.get("seconds"), "blocker": None,
                            "reason": None, "mismatched_rows": 0, "reconciliation": {}, "excluded": {}, "missing_values": {}}
    if not Path(path).exists():
        return {**view, "blocker": "TEAM_DEFENSE_NOT_STORED", "reason": "No team statistics are stored yet; the scheduled nflverse refresh publishes them."}
    payload = _load(path)
    if payload is None:
        return {**view, "currency": "BLOCKED", "blocker": "TEAM_DEFENSE_UNREADABLE", "reason": "The stored team statistics could not be read."}
    provenance = payload.get("provenance") or {}
    if payload.get("contract_id") != CONTRACT_ID or not isinstance(payload.get("rows"), list) or provenance.get("source_authority") != AUTOMATED_SOURCE:
        return {**view, "currency": "BLOCKED", "blocker": "TEAM_DEFENSE_SOURCE_UNVERIFIED",
                "reason": "The stored team statistics are not a verified automated nflverse publication."}
    if _int(payload.get("season")) != _int(season):
        return {**view, "blocker": "TEAM_DEFENSE_OTHER_SEASON", "reason": f"The stored team statistics cover {payload.get('season')}, not {season}."}
    games = _schedule_games(schedule_rows)
    stored = {}
    for row in payload["rows"]:
        if isinstance(row, Mapping) and _int(row.get("week")) and canonical_team(row.get("team")):
            stored[(int(row["week"]), canonical_team(row["team"]))] = dict(row, team=canonical_team(row["team"]), opponent=canonical_team(row.get("opponent")))
    usable = [row for key, row in sorted(stored.items()) if key[0] <= completed and (games.get(key) or {}).get("opponent") == row["opponent"]]
    mismatched = sum(1 for key, row in stored.items() if key[0] <= completed and (games.get(key) or {}).get("opponent") != row["opponent"])
    present = {(row["week"], row["team"]) for row in usable}
    verified = 0
    for week in range(1, completed + 1):
        expected = {key for key in games if key[0] == week}
        if not expected or not expected <= present:
            break
        verified = week
    freshness, freshness_blocker, age = _opportunity_freshness(provenance.get("retrieved_at"), now, threshold.get("seconds"))
    completeness = "NOT_STARTED" if not completed else "COMPLETE" if verified == completed else "PARTIAL" if verified else "INCOMPLETE"
    # Partial coverage keeps only the fully verified weeks, so every figure matches the "through Week N" it is labelled with.
    usable = usable if completeness == "COMPLETE" else [row for row in usable if row["week"] <= verified]
    view.update(rows=usable, completeness=completeness, freshness_state=freshness, verified_through_week=verified, mismatched_rows=mismatched,
                stored_through_week=max((week for week, _ in stored), default=None), retrieved_at=provenance.get("retrieved_at"),
                source_recorded_at=provenance.get("source_recorded_at"), checksum=provenance.get("checksum"), age_seconds=age,
                reconciliation=payload.get("reconciliation") or {}, excluded=payload.get("excluded") or {}, missing_values=payload.get("missing_values") or {})
    retrieved = _time_text(view["retrieved_at"]) or "an unrecorded time"
    if not threshold.get("seconds"):
        return {**view, "currency": "BLOCKED", "blocker": "TEAM_DEFENSE_FRESHNESS_THRESHOLD_UNVERIFIED",
                "reason": f"The {threshold['id']} freshness limit is not configured, so currency cannot be checked."}
    if completeness == "NOT_STARTED":
        return {**view, "currency": "UNAVAILABLE", "blocker": "NO_COMPLETED_WEEK", "reason": "No week of this season is complete yet."}
    if completeness != "COMPLETE":
        return {**view, "currency": "NOT_CURRENT", "blocker": "TEAM_DEFENSE_PIPELINE_INCOMPLETE",
                "reason": (f"Stored statistics cover completed games only through Week {verified}; Week {verified + 1}"
                           + (f"–{completed}" if completed > verified + 1 else "") + " is not fully stored yet, so nothing is compared.")}
    if freshness == "UNAVAILABLE":
        return {**view, "currency": "BLOCKED", "blocker": "TEAM_DEFENSE_RETRIEVAL_TIME_UNAVAILABLE",
                "reason": "The stored team statistics have no valid retrieval time, so their freshness cannot be checked."}
    if freshness not in CURRENT_FRESHNESS:
        hours = int(threshold["seconds"]) // 3600
        return {**view, "currency": "NOT_CURRENT", "blocker": "TEAM_DEFENSE_STALE",
                "reason": f"Retrieved {retrieved}, older than the {hours}-hour {threshold['id']} limit, so it is not presented as current or compared."}
    return {**view, "currency": "CURRENT",
            "reason": (f"Completed games through Week {verified} (every game final in the stored nflverse schedule); published by nflverse "
                       f"{_time_text(view['source_recorded_at']) or 'at an unrecorded time'}; retrieved {retrieved} ({freshness.lower()}).")}


def _rate(sample: Sequence[Mapping[str, Any]], fields: Sequence[str]) -> dict[str, Any]:
    """Per-game average over the games in `sample` where every field has a verified value; missing values shrink the sample, never add zeros."""
    totals = [sum(row[field] for field in fields) for row in sample if all(row.get(field) is not None for field in fields)]
    return {"value": sum(totals) / len(totals) if totals else None, "total": sum(totals) if totals else None, "games": len(totals),
            "unavailable": len(sample) - len(totals), "weeks": [row["week"] for row in sample]}


def team_profile(rows: Sequence[Mapping[str, Any]], team: str) -> dict[str, Any]:
    """One team's observed defense (its own rows) and offense (the giveaways and sacks it allowed), season to date and over its last games."""
    games = sorted((row for row in rows if row.get("team") == team), key=lambda row: row["week"])
    windows = {"season": games, "recent": games[-RECENT_GAMES:]}
    profile = {"team": team, "games": len(games), "weeks": [row["week"] for row in games],
               "recent_weeks": [row["week"] for row in windows["recent"]], "metrics": {}}
    for key, _side, fields, _label in INDICATORS:
        profile["metrics"][key] = {window: _rate(sample, fields) for window, sample in windows.items()}
    profile["def_tds"] = _rate(games, ("def_tds",))
    profile["interceptions"] = _rate(games, ("def_interceptions",))
    profile["fumble_recoveries"] = _rate(games, ("fumble_recovery_opp",))
    return profile


def defense_injuries(catalog: Mapping[str, Any] | None, team: Any) -> dict[str, Any]:
    """Sleeper's injury designations for a team's defenders listed first on its depth chart (screening only)."""
    code = canonical_team(team)
    if not isinstance(catalog, Mapping) or not catalog or not code:
        return {"state": "UNAVAILABLE", "players": [], "text": "Sleeper's player list is unavailable, so defensive injuries are not shown."}
    players = []
    for item in catalog.values():
        if not isinstance(item, Mapping) or canonical_team(item.get("team")) != code:
            continue
        status = str(item.get("injury_status") or "").strip().upper()
        if (str(item.get("position") or "").upper() not in DEFENSIVE_POSITIONS or status not in INJURY_ORDER
                or _int(item.get("depth_chart_order")) != 1):
            continue
        name = item.get("full_name") or " ".join(part for part in (item.get("first_name"), item.get("last_name")) if part) or "Unnamed player"
        players.append({"player": name, "slot": item.get("depth_chart_position") or item.get("position"), "status": item.get("injury_status"),
                        "body_part": item.get("injury_body_part")})
    players.sort(key=lambda entry: (INJURY_ORDER[str(entry["status"]).upper()], str(entry["slot"]), entry["player"]))
    text = ("; ".join(f"{entry['player']} ({entry['slot']}) {entry['status']}" + (f" — {entry['body_part']}" if entry.get("body_part") else "")
                      for entry in players) if players else "No top-of-depth-chart defender carries an injury designation.")
    return {"state": "AVAILABLE", "players": players, "text": text}


def _number(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _measure(profiles, team, key, window) -> dict[str, Any]:
    rate = ((profiles.get(team) or {}).get("metrics") or {}).get(key, {}).get(window) or {"value": None, "games": 0, "unavailable": 0, "weeks": []}
    return {"team": team, "value": rate["value"], "games": rate["games"], "unavailable": rate["unavailable"], "weeks": rate["weeks"],
            "text": f"{_number(rate['value'])} ({rate['games']} g)" if rate["value"] is not None else f"unavailable ({rate['games']} g)"}


def _favors(mine: float | None, theirs: float | None) -> str:
    if mine is None or theirs is None:
        return "UNAVAILABLE"
    if abs(mine - theirs) < 1e-9:
        return "EVEN"
    return "CURRENT" if mine > theirs else "ALTERNATIVE"


def compare_week(profiles: Mapping[str, Any], *, current: str, alternative: str, current_game: Mapping[str, Any] | None,
                 alternative_game: Mapping[str, Any] | None) -> dict[str, Any]:
    """Side-by-side observed indicators for one week's two matchups and the unanimity call (FAVORS_CURRENT, FAVORS_ALTERNATIVE, EVEN, MIXED, or
    INSUFFICIENT). No indicator is weighted, summed, or scored."""
    if not current_game or not alternative_game:
        missing = current if not current_game else alternative
        return {"indicators": [], "call": "INSUFFICIENT", "reason": f"{missing} has no game this week in the stored schedule."}
    indicators = []
    for key, side, _fields, label in INDICATORS:
        mine_team, their_team = (current, alternative) if side == "defense" else (current_game["opponent"], alternative_game["opponent"])
        for window, window_label in WINDOWS:
            mine, theirs = _measure(profiles, mine_team, key, window), _measure(profiles, their_team, key, window)
            indicators.append({"key": key, "side": side, "window": window, "label": f"{label} — {window_label}", "current": mine, "alternative": theirs,
                               "favors": _favors(mine["value"], theirs["value"])})
    states = {item["favors"] for item in indicators}
    if "UNAVAILABLE" in states:
        call = "INSUFFICIENT"
    elif states == {"EVEN"}:
        call = "EVEN"
    elif "ALTERNATIVE" not in states:
        call = "FAVORS_CURRENT"
    elif "CURRENT" not in states:
        call = "FAVORS_ALTERNATIVE"
    else:
        call = "MIXED"
    return {"indicators": indicators, "call": call, "reason": None if call != "INSUFFICIENT" else "Some indicators have no verified observations."}


def _family_text(items: Sequence[Mapping[str, Any]], favored: str) -> str:
    """'takeaways (season 1.50 vs 1.17; last 4 games 1.25 vs 0.50)' — the favored side's value first; opponents are named for offense figures."""
    parts = []
    for key in dict.fromkeys(item["key"] for item in items):
        rows = [item for item in items if item["key"] == key]
        values = []
        for item in rows:
            first, second = (item["current"], item["alternative"]) if favored == "CURRENT" else (item["alternative"], item["current"])
            window = "season" if item["window"] == "season" else f"last {RECENT_GAMES} games"
            if item["side"] == "opponent":
                values.append(f"{window} {first['team']} {_number(first['value'])} vs {second['team']} {_number(second['value'])}")
            else:
                values.append(f"{window} {_number(first['value'])} vs {_number(second['value'])}")
        parts.append(f"{SHORT_LABELS[key]} ({'; '.join(values)})")
    return ", ".join(parts)


def _even_text(items: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(f"{SHORT_LABELS[item['key']]} ({'season' if item['window'] == 'season' else f'last {RECENT_GAMES} games'} "
                     f"{_number(item['current']['value'])} each)" for item in items)


def _explain(comparison: Mapping[str, Any], current: str, alternative: str) -> str:
    if comparison["call"] == "INSUFFICIENT":
        return comparison.get("reason") or "Some indicators have no verified observations."
    groups = {state: [item for item in comparison["indicators"] if item["favors"] == state] for state in ("ALTERNATIVE", "CURRENT", "EVEN")}
    sentences = []
    if groups["ALTERNATIVE"]:
        sentences.append(f"Favoring {alternative}: {_family_text(groups['ALTERNATIVE'], 'ALTERNATIVE')}.")
    if groups["CURRENT"]:
        sentences.append(f"Favoring {current}: {_family_text(groups['CURRENT'], 'CURRENT')}.")
    if groups["EVEN"]:
        sentences.append(f"Even: {_even_text(groups['EVEN'])}.")
    return " ".join(sentences)


CALL_HEADLINES = {"FAVORS_CURRENT": "{current_name} — every observed indicator favors it or is even",
                  "FAVORS_ALTERNATIVE": "{alternative_name} — every observed indicator favors it or is even",
                  "EVEN": "NO CLEAR WINNER — every observed indicator is even", "MIXED": "NO CLEAR WINNER — the observed indicators are mixed",
                  "INSUFFICIENT": "NOT ENOUGH EVIDENCE", "WITHHELD": "NOT COMPARED"}
SHORT_CALLS = {"EVEN": "no clear winner (all even)", "MIXED": "no clear winner (mixed)", "INSUFFICIENT": "not enough evidence", "WITHHELD": "not compared"}


def _round_label(round_number: int, rounds: int) -> str:
    if round_number == rounds:
        return "championship"
    if round_number == rounds - 1:
        return "semifinal"
    return f"playoff round {round_number}"


def defense_matchup_view(evidence: Mapping[str, Any] | None, *, current: Mapping[str, Any] | None, alternative: Mapping[str, Any] | None,
                         alternative_basis: str | None, week: int, playoffs: Mapping[str, Any] | None, schedule_rows: Sequence[Mapping[str, Any]] | None,
                         catalog: Mapping[str, Any] | None, week_expert: str | None = None, playoff_expert: str | None = None) -> dict[str, Any]:
    """Current defense vs the top available alternative, this week and each playoff week, from stored observations only. Informational: the
    caller's decision, options, protections, and FAAB context are never read back from it."""
    evidence = dict(evidence or {})
    currency = evidence.get("currency") or "UNAVAILABLE"
    current_team = canonical_team((current or {}).get("team"))
    alternative_team = canonical_team((alternative or {}).get("team"))
    names = {current_team: (current or {}).get("player") or current_team, alternative_team: (alternative or {}).get("player") or alternative_team}
    playoffs = dict(playoffs or {})
    round_weeks = {int(r): int(w) for r, w in (playoffs.get("round_weeks") or {}).items() if _int(r) and _int(w)}
    rounds = max(round_weeks) if round_weeks else 0
    bye = playoffs.get("position") == "BYE"
    # Your remaining playoff games: every round from this week on, without the first round when Sleeper's provisional bracket gives you a bye.
    playoff_path = [round_weeks[r] for r in sorted(round_weeks) if round_weeks[r] >= week and not (bye and r == 1)]
    championship = round_weeks.get(rounds) if round_weeks.get(rounds, 0) >= week else None
    games = _schedule_games(schedule_rows)
    labels = {}
    for number in sorted(round_weeks):
        note = " (your bye in Sleeper's provisional bracket)" if bye and number == 1 else ""
        labels[round_weeks[number]] = (f"Week {round_weeks[number]} · {_round_label(number, rounds)}{note}",
                                       "PLAYOFF_BYE" if note else "CHAMPIONSHIP" if number == rounds else "PLAYOFF")
    weeks = [{"week": week, "label": labels.get(week, (f"Week {week} · this week",))[0], "role": "THIS_WEEK"}]
    weeks += [{"week": number, "label": label, "role": role} for number, (label, role) in sorted(labels.items()) if number > week]
    teams = {current_team, alternative_team}
    for item in weeks:
        for team, key in ((current_team, "current_game"), (alternative_team, "alternative_game")):
            item[key] = games.get((item["week"], team)) if team else None
            if item[key]:
                teams.add(item[key]["opponent"])
    profiles = {team: team_profile(evidence.get("rows") or [], team) for team in sorted(t for t in teams if t)}
    comparable = currency == "CURRENT" and current_team and alternative_team
    for item in weeks:
        comparison = (compare_week(profiles, current=current_team, alternative=alternative_team, current_game=item["current_game"],
                                   alternative_game=item["alternative_game"]) if current_team and alternative_team
                      else {"indicators": [], "call": "INSUFFICIENT", "reason": "No available alternative defense to compare."})
        # Not-current evidence is shown but never compared; a week with no scheduled game is insufficient whatever the evidence.
        call = comparison["call"] if comparable or (comparison["call"] == "INSUFFICIENT" and not comparison["indicators"]) else "WITHHELD"
        indicators = comparison["indicators"] if call != "WITHHELD" else [dict(item, favors="WITHHELD") for item in comparison["indicators"]]
        item.update(indicators=indicators, call=call,
                    call_label=CALL_HEADLINES[call].format(current_name=names.get(current_team), alternative_name=names.get(alternative_team)),
                    explanation=(_explain(comparison, current_team, alternative_team) if call != "WITHHELD"
                                 else evidence.get("reason") or "The stored team statistics are not current."))
    by_week = {item["week"]: item for item in weeks}

    def short(call: str) -> str:
        if call in ("FAVORS_CURRENT", "FAVORS_ALTERNATIVE"):
            return f"favors {current_team if call == 'FAVORS_CURRENT' else alternative_team}"
        return SHORT_CALLS[call]

    def summary(label: str, scope_text: str | None, scope: Sequence[int], expert: str | None) -> dict[str, Any]:
        items = [by_week[w] for w in scope if w in by_week]
        calls = {item["call"] for item in items}
        if not items:
            state, team = "INSUFFICIENT", None
        elif len(calls) == 1 and calls <= {"FAVORS_CURRENT", "FAVORS_ALTERNATIVE"}:
            state, team = items[0]["call"], current_team if items[0]["call"] == "FAVORS_CURRENT" else alternative_team
        elif "WITHHELD" in calls:
            state, team = "WITHHELD", None
        elif "INSUFFICIENT" in calls:
            state, team = "INSUFFICIENT", None
        else:
            state, team = ("EVEN" if calls == {"EVEN"} else "MIXED"), None
        if state == "WITHHELD":
            text = evidence.get("reason") or "The stored team statistics are not current."
        elif len(items) == 1:
            text = items[0]["explanation"]
        else:
            text = "; ".join(f"Week {item['week']}: {short(item['call'])}" for item in items) + ". Each week's indicators are in the playoff comparison."
        headline = CALL_HEADLINES[state].format(current_name=names.get(current_team), alternative_name=names.get(alternative_team))
        if team and len(items) > 1:
            headline = f"{names.get(team)} — every observed indicator favors it or is even in each of these weeks"
        return {"label": label, "scope": scope_text, "state": state, "team": team, "headline": headline, "text": text, "expert": expert}

    calls = [summary(f"BEST WEEK {week} DEFENSE", None, [week], week_expert)]
    if playoff_path:
        span = f"Week {playoff_path[0]}" if len(playoff_path) == 1 else f"Weeks {playoff_path[0]}–{playoff_path[-1]}"
        calls.append(summary("BEST PLAYOFF DEFENSE", span + (", your games with Sleeper's provisional bye" if bye else ""), playoff_path, playoff_expert))
    if championship:
        calls.append(summary("BEST CHAMPIONSHIP DEFENSE", f"Week {championship}", [championship],
                             "Rest-of-season expert ranks cover every remaining week; none isolates the championship week."))
    stats_rows = [profiles[team] for team in (current_team, alternative_team) if team in profiles]
    opponents = [profiles[team] for team in sorted(profiles) if team not in (current_team, alternative_team)]
    reconciliation = evidence.get("reconciliation") or {}
    cross = (f"Cross-check: of {reconciliation.get('team_games_checked')} team-games, {reconciliation.get('sack_differences', 0)} credit a defense with "
             f"a different number of sacks than the opposing offense recorded and {reconciliation.get('fumble_recovery_differences', 0)} differ on "
             f"fumble recoveries ({reconciliation.get('interception_differences', 0)} on interceptions); each figure here comes from its own team's row."
             if reconciliation.get("team_games_checked") else None)
    if currency == "CURRENT":
        state, limitation = "AVAILABLE", POINTS_ALLOWED_MISSING
    elif currency == "NOT_CURRENT":
        state, limitation = "NOT_CURRENT", f"Observed team statistics are not current: {evidence.get('reason')}"
    else:
        state = "BLOCKED" if currency == "BLOCKED" else "UNAVAILABLE"
        limitation = f"Observed team statistics are unavailable: {evidence.get('reason') or 'nothing is stored.'}"
    return {
        "contract_id": CONTRACT_ID, "state": state, "currency": currency, "reason": evidence.get("reason"), "recommendation_impact": "INFORMATIONAL_ONLY",
        "current": {"team": current_team, "player": names.get(current_team)},
        "alternative": {"team": alternative_team, "player": names.get(alternative_team), "basis": alternative_basis} if alternative_team else None,
        "weeks": weeks, "calls": calls, "rule": CALL_RULE, "defenses": stats_rows, "opponents": opponents,
        "injuries": {team: defense_injuries(catalog, team) for team in (current_team, alternative_team) if team}, "injury_note": INJURY_NOTE,
        "evidence": {"source": f"{SOURCE_LABEL} · {ATTRIBUTION}", "currency": currency, "reason": evidence.get("reason"),
                     "through_week": evidence.get("verified_through_week"), "completed_through_week": evidence.get("completed_through_week"),
                     "published": _time_text(evidence.get("source_recorded_at")), "retrieved": _time_text(evidence.get("retrieved_at")),
                     "freshness": evidence.get("freshness_state"), "threshold": evidence.get("threshold_id"), "cross_check": cross,
                     "missing_values": {field: count for field, count in (evidence.get("missing_values") or {}).items() if count},
                     "mismatched_rows": evidence.get("mismatched_rows") or 0},
        "limitation": limitation,
        "limitations": [POINTS_ALLOWED_MISSING, NOT_A_PROJECTION, "Defensive touchdowns and safeties are rare events, so they are shown but not compared.",
                        INJURY_NOTE, "These statistics are informational: they never change a waiver move, a protection, a FAAB figure, or any order."],
    }
