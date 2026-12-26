"""waiver.playoff_push.v1: the top of /waivers during a playoff push. It answers "what should I do to win this week?" and keeps that apart
from the championship (rest-of-season) plan.

Pure and read-only. It restates the shared waiver decision (waiver.roster_decision.v1) and adds only verified league facts (records, this
week's opponent, Sleeper's provisional playoff bracket, the stored NFL schedule) and labelled screening evidence (Sleeper depth-chart
listings and the W6 observed roles). It never creates, removes, or reorders a move, never releases a protected player, never compares ranks
across positions or horizons, never derives a bid, and submits nothing.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from services.game_lock import _display_zone, kickoff_display
from services.league_scoring import rule_group
from services.team_codes import canonical_team
from services.team_defense_evidence import defense_matchup_view
from services.waiver_roster_decision import (CURRENT_WEEK_NOT_YET_PUBLISHED, VALUE_BID_UNAVAILABLE, consensus_rank, normalize_position,
                                             ros_materiality)

CONTRACT_ID = "waiver.playoff_push.v1"
AT_RISK_HEALTH = ("QUESTIONABLE", "DOUBTFUL", "OUT", "IR")
# Another team's top-listed RB with one of these designations opens a backup's role; Questionable is a watch, not an opening.
OPENING_PRIORITY = {"OUT": 0, "IR": 0, "PUP": 0, "SUS": 0, "DOUBTFUL": 1, "QUESTIONABLE": 2}
SCREENING_NOTE = ("Screening only: Sleeper's depth-chart listing and a player's observed past role do not forecast his role this week "
                  "or how long it lasts. An injured starter does not guarantee his backup more work.")
ROS_ORDER_NOTE = "Ordered by fresh rest-of-season consensus (positional ECR, lower is better); this is not a this-week rank."
# The product's action states: ESTABLISHED evidence -> RECOMMENDATION, PRELIMINARY -> PRELIMINARY RECOMMENDATION (with disclosure),
# INSUFFICIENT -> NO RECOMMENDATION, CONTRADICTORY or unsafe -> BLOCKED, plus the engine's MONITOR and screening-only watchlists.
RECOMMENDATION, PRELIMINARY, WATCHLIST, MONITOR, NO_RECOMMENDATION, BLOCKED = (
    "RECOMMENDATION", "PRELIMINARY RECOMMENDATION", "INFORMATIONAL WATCHLIST", "MONITOR", "NO RECOMMENDATION", "BLOCKED")
# The Top Priority tag for an executable engine move whose urgency is OPTIONAL (a close call), so the tag follows the move's urgency.
OPTIONAL_MOVE = "OPTIONAL"
ACTION_STATES = (RECOMMENDATION, PRELIMINARY, OPTIONAL_MOVE, WATCHLIST, MONITOR, NO_RECOMMENDATION, BLOCKED)
CALL_ACTIONS = {"SUPPORTED": RECOMMENDATION, "MONITOR": MONITOR, "SCREENING": WATCHLIST, "BLOCKED": BLOCKED}
NO_SAFE_DROP = "NO SAFE DROP VERIFIED"
DEADLINE_NOT_VERIFIED = "DEADLINE NOT VERIFIED — CHECK SLEEPER"
DEFENSE_STATS_MISSING = ("2026 team-defense and opponent-offense statistics (sacks, takeaways, sacks allowed, giveaways) are not stored for this "
                         "season yet, so no defensive matchup is compared.")
SKILL_POSITIONS = ("QB", "RB", "WR", "TE")
HOLD_EXTRA_DEFENSE = "ADD AN EXTRA PLAYOFF DEFENSE"
PLAYOFF_DEFENSE_OPTION = "PLAYOFF DEFENSE TO WATCH"
DEFENSE_SCORING_FIELDS = (
    ("pts_allow_0", "Points allowed: 0"),
    ("pts_allow_1_6", "Points allowed: 1-6"),
    ("pts_allow_7_13", "Points allowed: 7-13"),
    ("pts_allow_14_20", "Points allowed: 14-20"),
    ("pts_allow_21_27", "Points allowed: 21-27"),
    ("pts_allow_28_34", "Points allowed: 28-34"),
    ("pts_allow_35p", "Points allowed: 35+"),
    ("sack", "Sack"),
    ("int", "Interception"),
    ("fum_rec", "Fumble recovery"),
    ("def_td", "Defensive touchdown"),
    ("safe", "Safety"),
    ("blk_kick", "Blocked kick"),
)
KICKER_SCORING_FIELDS = (
    ("fgm_0_19", "Field goal: 0-19 yards"),
    ("fgm_20_29", "Field goal: 20-29 yards"),
    ("fgm_30_39", "Field goal: 30-39 yards"),
    ("fgm_40_49", "Field goal: 40-49 yards"),
    ("fgm_50_59", "Field goal: 50-59 yards"),
    ("xpm", "Extra point made"),
)


def _move_action(move: Mapping[str, Any] | None) -> str:
    """The one tag for an executable Priority Move wherever it is restated: RECOMMENDATION for a required or material move, else OPTIONAL."""
    return RECOMMENDATION if (move or {}).get("urgency") in ("REQUIRED", "MATERIAL") else OPTIONAL_MOVE


def _action(call: Mapping[str, Any] | None) -> str:
    """The action state of a restated call; anything that is not an executable, monitored, screening, or blocked call recommends nothing.
    A call that restates an executable Priority Move carries that move's urgency tag."""
    if (call or {}).get("state") == "SUPPORTED" and "urgency" in (call or {}):
        return _move_action(call)
    return CALL_ACTIONS.get((call or {}).get("state"), NO_RECOMMENDATION)


def _clock(value: datetime) -> str:
    return f"{value.hour % 12 or 12}:{value:%M} {'AM' if value.hour < 12 else 'PM'}"


def waiver_deadline(history: Mapping[str, Any] | None) -> dict[str, Any]:
    """The league's waiver deadline is not published by Sleeper's public API, so it is never verified here. Stored league transactions only
    show when past waiver runs processed (descriptive history, not a promise about this week)."""
    view = {"state": "NOT_VERIFIED", "label": DEADLINE_NOT_VERIFIED, "recent_runs": [], "pattern": None,
            "basis": "Sleeper's public API publishes no waiver deadline or processing time for this league."}
    runs = set()
    for row in (history or {}).get("rows") or []:
        payload = row.get("payload") if isinstance(row, Mapping) else None
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = None
        for item in payload if isinstance(payload, list) else []:
            if not isinstance(item, Mapping):
                continue
            stamp = _int(item.get("status_updated"))
            if item.get("type") == "waiver" and item.get("status") in ("complete", "failed") and stamp:
                runs.add(datetime.fromtimestamp(stamp / 1000, timezone.utc).replace(second=0, microsecond=0))
    if not runs:
        return {**view, "pattern": "No stored waiver processing history is available to describe past runs."}
    recent = sorted(runs, reverse=True)[:12]
    zone = _display_zone()
    groups: dict[tuple[str, int], list[datetime]] = {}
    for stamp in recent:
        local = stamp.astimezone(zone)
        groups.setdefault((f"{local:%A}", local.hour), []).append(local)
    (weekday, _), stamps = max(groups.items(), key=lambda item: (len(item[1]), max(item[1])))
    span = _clock(min(stamps, key=lambda value: (value.hour, value.minute)))
    latest = _clock(max(stamps, key=lambda value: (value.hour, value.minute)))
    window = span if span == latest else f"{span} and {latest}"
    pattern = (f"Observed history, not a deadline: {len(stamps)} of the last {len(recent)} recorded waiver runs processed on {weekday} "
               f"{'at' if span == latest else 'between'} {window} ({getattr(zone, 'key', None) or 'local time'}); the most recent processed "
               f"{kickoff_display(recent[0])}.")
    return {**view, "recent_runs": [kickoff_display(stamp) for stamp in recent[:3]], "pattern": pattern}


def _ecr(value: Any) -> str | None:
    """A consensus rank formatted to one decimal, or None when it is missing or not a number (never raises on a string or bool)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return None


def final_fantasy_week(settings: Mapping[str, Any] | None, bracket: Sequence[Mapping[str, Any]] | None = None) -> int | None:
    """The league's last fantasy week (its championship week), only for one-week playoff rounds (playoff_round_type 0): from Sleeper's bracket
    rounds when available, otherwise from the playoff team count. Any other format, or missing settings, returns None (never guessed)."""
    settings = settings if isinstance(settings, Mapping) else {}
    start, teams = _int(settings.get("playoff_week_start")), _int(settings.get("playoff_teams"))
    if not start or settings.get("playoff_round_type") != 0:
        return None
    rounds = {_int(match.get("r")) for match in bracket or [] if isinstance(match, Mapping) and _int(match.get("r"))}
    if rounds:
        return start + max(rounds) - 1
    if not teams or teams < 2:
        return None
    return start + max(1, (teams - 1).bit_length()) - 1


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _team_name(user: Mapping[str, Any] | None) -> str | None:
    user = user or {}
    return (user.get("metadata") or {}).get("team_name") or user.get("display_name")


def owner_roster_id(users: Sequence[Mapping[str, Any]] | None, rosters: Sequence[Mapping[str, Any]] | None) -> Any:
    """The owner's roster by the rule the FAAB balance uses: exactly one league owner and exactly one roster for that owner."""
    owners = [user for user in users or [] if isinstance(user, Mapping) and user.get("is_owner") is True and user.get("user_id")]
    if len(owners) != 1:
        return None
    matches = [roster for roster in rosters or [] if isinstance(roster, Mapping) and str(roster.get("owner_id")) == str(owners[0]["user_id"])]
    return matches[0].get("roster_id") if len(matches) == 1 else None


def _standings(users, rosters) -> list[dict[str, Any]] | None:
    """Every roster's record and points for, ordered by record and then points for; None when any record is incomplete."""
    names = {str(user.get("user_id")): _team_name(user) for user in users or [] if isinstance(user, Mapping)}
    rows = []
    for roster in rosters or []:
        if not isinstance(roster, Mapping):
            return None
        settings = roster.get("settings") or {}
        wins, losses, ties, points = (_int(settings.get(key)) for key in ("wins", "losses", "ties", "fpts"))
        if None in (wins, losses, ties, points):
            return None
        points_for = round(points + (_int(settings.get("fpts_decimal")) or 0) / 100, 2)
        rows.append({"roster_id": roster.get("roster_id"), "team": names.get(str(roster.get("owner_id"))) or f"Roster {roster.get('roster_id')}",
                     "wins": wins, "losses": losses, "ties": ties, "points_for": points_for,
                     "record": f"{wins}-{losses}" + (f"-{ties}" if ties else "")})
    rows.sort(key=lambda row: (-(row["wins"] + row["ties"] / 2), -row["points_for"], str(row["team"])))
    return rows or None


def _bracket(bracket, owner_id, settings, week=None) -> dict[str, Any]:
    start, teams, round_type = _int(settings.get("playoff_week_start")), _int(settings.get("playoff_teams")), settings.get("playoff_round_type")
    matches = [match for match in bracket or [] if isinstance(match, Mapping) and _int(match.get("r"))]
    rounds = sorted({match["r"] for match in matches})
    # Week numbers are stated only for one-week rounds (playoff_round_type 0); any other format keeps them unverified.
    round_weeks = {r: start + r - 1 for r in rounds} if start and round_type == 0 else {}
    view = {"playoff_week_start": start, "playoff_teams": teams, "rounds": len(rounds) or None, "round_weeks": {str(r): w for r, w in round_weeks.items()},
            "championship_week": round_weeks.get(rounds[-1]) if rounds else None, "position": "UNAVAILABLE", "first_game_week": None, "byes": None}
    if not matches or owner_id is None:
        return {**view, "state": "UNAVAILABLE", "text": "Sleeper's playoff bracket is not available, so first-round byes cannot be shown."}
    first = {team for match in matches if match["r"] == 1 and match.get("p") is None for team in (match.get("t1"), match.get("t2")) if team is not None}
    seeded = {team for match in matches if match["r"] == 2 and match.get("p") is None for team in (match.get("t1"), match.get("t2")) if team is not None} - first
    position = "ROUND_1" if owner_id in first else "BYE" if owner_id in seeded else "OUTSIDE"
    first_week = round_weeks.get(2 if position == "BYE" else 1) if position != "OUTSIDE" else None
    view.update(state="AVAILABLE", position=position, byes=len(seeded), first_game_week=first_week)
    final_after = f" Seeding is final after Week {start - 1}." if start else ""
    # Once the playoffs have started the bracket is seeded, so it is no longer described as provisional standings.
    started = bool(start and week and week >= start)
    source = "Sleeper's playoff bracket" if started else "Sleeper's provisional bracket (current standings)"
    if position == "BYE":
        text = (f"{source} {'gave' if started else 'gives'} you a first-round bye"
                + (f": Week {round_weeks.get(1)} off, first playoff game Week {first_week}" if first_week and round_weeks.get(1) else "") + ".")
    elif position == "ROUND_1":
        text = f"{source} {'placed' if started else 'has'} you in the first round" + (f" (Week {first_week})" if first_week else "") + "."
    else:
        text = f"{source} does not include your team."
    if view["championship_week"]:
        text += f" Championship: Week {view['championship_week']}."
    return {**view, "text": text + ("" if started else final_after)}


def _opponent(matchups, owner_id, standings) -> dict[str, Any]:
    unavailable = {"state": "UNAVAILABLE", "team": None, "record": None, "points_for": None, "text": "This week's opponent is not available from Sleeper."}
    mine = next((row for row in matchups or [] if isinstance(row, Mapping) and row.get("roster_id") == owner_id and owner_id is not None), None)
    if not mine or mine.get("matchup_id") is None:
        return unavailable
    others = [row for row in matchups if isinstance(row, Mapping) and row.get("matchup_id") == mine["matchup_id"] and row.get("roster_id") != owner_id]
    if len(others) != 1:
        return unavailable
    row = next((item for item in standings or [] if item["roster_id"] == others[0].get("roster_id")), None)
    if not row:
        return unavailable
    return {"state": "AVAILABLE", "team": row["team"], "record": row["record"], "points_for": row["points_for"],
            "text": f"{row['team']} ({row['record']}, {row['points_for']:,.2f} points for)"}


def _schedule(rows) -> dict[str, Any]:
    games, weeks, teams = {}, set(), set()
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        week, home, away = _int(row.get("week")), canonical_team(row.get("home_team")), canonical_team(row.get("away_team"))
        if not week or not home or not away:
            continue
        games[(home, week)], games[(away, week)] = f"vs {away}", f"@{home}"
        weeks.add(week)
        teams.update((home, away))
    return {"games": games, "weeks": weeks, "teams": teams}


def _game(schedule, team, week) -> str | None:
    """Opponent text for one team and week: 'vs X' at home, '@X' away, 'BYE' when the stored week lists no game; None when unstored."""
    code = canonical_team(team)
    if not code or week not in schedule["weeks"]:
        return None
    return schedule["games"].get((code, week), "BYE")


def _games(schedule, team, weeks) -> list[dict[str, Any]]:
    return [{"week": week, "text": _game(schedule, team, week) or "schedule unavailable"} for week in weeks]


def _span(value: Mapping[str, Any] | None) -> str | None:
    value = value or {}
    if value.get("range_state") != "VALID" or value.get("expert_best_rank") is None or value.get("expert_worst_rank") is None:
        return None
    return f"{value['expert_best_rank']:g}–{value['expert_worst_rank']:g}"


def push_candidate_facts(candidate: Mapping[str, Any] | None) -> dict[str, Any]:
    """The identity, team, health and Sleeper depth-chart listing of one published waiver candidate (no ranking input)."""
    candidate = dict(candidate or {})
    evidence = candidate.get("evidence_context") or {}
    order = candidate.get("sleeper_depth_chart_order")
    return {"player_id": str(candidate.get("player_id") or ""), "player": candidate.get("player"), "position": normalize_position(candidate.get("position")),
            "team": canonical_team((candidate.get("identity_resolution") or {}).get("catalog_team") or candidate.get("nfl_team")),
            "health_state": evidence.get("health_state"), "depth_chart_position": candidate.get("sleeper_depth_chart_position"),
            "depth_chart_order": _int(order)}


class _Context:
    """Shared, read-only lookups for one build."""

    def __init__(self, *, decision, rankings, roles, schedule, season, week, playoff_weeks, market, facts):
        self.decision = decision
        self.ros_roster = (decision.get("ros_value") or {}).get("roster") or {}
        self.ros_candidates = (decision.get("ros_value") or {}).get("candidates") or {}
        self.this_week = dict(((rankings or {}).get("horizons") or {}).get("this_week") or {})
        self.week_ranks = (decision.get("evidence") or {}).get("this_week_state") == "AVAILABLE"
        self.roles = roles or {}
        self.schedule = schedule
        self.season, self.week, self.playoff_weeks = season, week, playoff_weeks
        self.market = market or {}
        self.facts = {item["player_id"]: item for item in facts}
        self.move_adds = {}
        for move in decision.get("moves") or []:
            if move.get("add"):
                self.move_adds.setdefault(str(move["add"].get("player_id")), move.get("priority"))

    def ros_pool(self, position):
        """The decision's rest-of-season replacement pool at one position, with its already-recommended adds put back in ECR order."""
        block = ((self.decision.get("replacement") or {}).get("positions") or {}).get(position) or {}
        entries = [dict(entry) for entry in block.get("comparison") or []]
        for add in block.get("recommended_adds") or []:
            value = self.ros_candidates.get(str(add.get("player_id"))) or {}
            if value.get("evidence_state") == "RANKED":
                entries.append({**value, "player": add.get("player"), "team": (self.facts.get(str(add.get("player_id"))) or {}).get("team")})
        entries.sort(key=lambda entry: (entry.get("ros_ecr") if entry.get("ros_ecr") is not None else float("inf"), str(entry.get("player") or ""),
                                        str(entry.get("player_id"))))
        # Every pool member is healthy and addable by the engine's own rule, so health is stated rather than looked up again.
        return [{**entry, "health_state": "HEALTHY"} for entry in entries]

    def week_rank(self, player_id, position):
        if not self.week_ranks:
            return None
        rank = consensus_rank(self.this_week, player_id, position=position, horizon="this_week", season=self.season, week=self.week)
        return rank["ecr"] if rank.get("state") == "RANKED" else None

    def role_text(self, player_id):
        role = self.roles.get(str(player_id)) or {}
        text = role.get("text")
        return text.get("role") if isinstance(text, Mapping) else None

    def player(self, item, *, rostered):
        pid, position = str(item.get("player_id") or ""), normalize_position(item.get("position"))
        value = (self.ros_roster if rostered else self.ros_candidates).get(pid) or {}
        return {"player_id": pid, "player": item.get("player"), "position": position, "team": canonical_team(item.get("team")) or item.get("team"),
                "health_state": item.get("health_state"), "week_game": _game(self.schedule, item.get("team"), self.week),
                "playoff_games": _games(self.schedule, item.get("team"), self.playoff_weeks), "ros_ecr": value.get("ros_ecr"), "ros_range": _span(value),
                "week_ecr": self.week_rank(pid, position), "role": self.role_text(pid), "depth_chart_order": item.get("depth_chart_order"),
                "priority_move": None if rostered else self.move_adds.get(pid)}

    def market_line(self, position):
        if self.market.get("state") not in ("AVAILABLE", "PARTIAL"):
            return None
        summary = (self.market.get("position_summaries") or {}).get(position) or {}
        completed = (summary.get("completed_bids") or {}).get("text")
        if not completed:
            return None
        contested, uncontested = (summary.get("contested_bids") or {}).get("text"), (summary.get("uncontested_bids") or {}).get("text")
        return (f"League {position} claims ({self.market.get('scope_text') or 'completed weeks'}): completed bids {completed}"
                + (f"; contested {contested}" if contested else "") + (f"; uncontested {uncontested}" if uncontested else "")
                + ". Historical league evidence only; not a recommended bid.")


def _week_call(decision, position, label) -> dict[str, Any]:
    """The decision's current-week outcome at one position, restated (never re-derived)."""
    evidence = decision.get("evidence") or {}
    week = decision.get("week")
    moves = [move for move in decision.get("moves") or [] if move.get("position") == position and move.get("kind") in ("MUST_FILL", "CURRENT_WEEK_UPGRADE")]
    if moves:
        move = moves[0]
        add, drop = move.get("add") or {}, move.get("drop") or {}
        executable = move.get("decision") in ("ADD", "ADD_DROP")
        if executable:
            text = f"ADD {add.get('player')}" + (f" · DROP {drop.get('player')}" if drop else " (open roster spot)") + f" — Priority Move #{move.get('priority')}."
        else:
            text = (f"No add is supported yet (Priority Move #{move.get('priority')} is monitored): "
                    + str(move.get("monitor_detail") or move.get("why") or "see Priority Moves."))
        return {"state": "SUPPORTED" if executable else "MONITOR", "label": label, "player": add.get("player") if executable else None, "text": text,
                "urgency": move.get("urgency")}
    summary = (decision.get("positions") or {}).get(position) or {}
    status, reason = summary.get("status"), summary.get("reason")
    if status == "INSUFFICIENT_EVIDENCE" and evidence.get("this_week_blocker") == CURRENT_WEEK_NOT_YET_PUBLISHED:
        return {"state": "WAITING", "label": label, "player": None,
                "text": f"Not supported yet: Week {week} consensus ranks are not published, so no available {position} can be compared with yours this week."}
    if status == "HOLD":
        return {"state": "HOLD", "label": label, "player": None, "text": f"None needed: {reason}"}
    if status == "LOCKED":
        return {"state": "LOCKED", "label": label, "player": None, "text": str(reason)}
    if status == "BLOCKED":
        return {"state": "BLOCKED", "label": label, "player": None, "text": "Withheld: a hard safety check failed."}
    return {"state": "NOT_SUPPORTED", "label": label, "player": None, "text": f"Not supported: {reason or 'no current-week comparison was completed.'}"}


# Readable labels for common Sleeper K/DEF scoring keys outside the fixed field lists (key-literal ranges; nothing is inferred).
EXTRA_SCORING_LABELS = {
    "fgm_60p": "Field goal: 60+ yards", "fgm_50p": "Field goal: 50+ yards", "fgm": "Field goal made", "fgm_yds": "Field goal yards",
    "fgmiss": "Missed field goal", "xpmiss": "Missed extra point", "pts_allow": "Points allowed (per point)", "yds_allow": "Yards allowed (per yard)",
    "def_st_td": "Special-teams touchdown", "def_st_fum_rec": "Special-teams fumble recovery", "def_st_ff": "Special-teams forced fumble",
    "ff": "Forced fumble", "def_2pt": "Defensive two-point return", "def_kr_td": "Kick-return touchdown", "def_pr_td": "Punt-return touchdown",
    "def_4_and_stop": "Fourth-down stop", "def_3_and_out": "Three-and-out", "tkl_loss": "Tackle for loss", "qb_hit": "QB hit",
}


def _scoring_label(key: str, labels: Mapping[str, str]) -> str | None:
    """A manager-readable label for a scoring key, or None when there is none (the key is then omitted, never shown raw)."""
    if key in labels:
        return labels[key]
    if key in EXTRA_SCORING_LABELS:
        return EXTRA_SCORING_LABELS[key]
    for prefix, name in (("yds_allow_", "Yards allowed"), ("pts_allow_", "Points allowed"), ("fgmiss_", "Missed field goal"), ("fgm_", "Field goal")):
        if key.startswith(prefix):
            span = key[len(prefix):]
            unit = " yards" if prefix in ("fgm_", "fgmiss_") else ""
            if span.endswith("p") and span[:-1].isdigit():
                return f"{name}: {span[:-1]}+{unit}"
            low, _, high = span.partition("_")
            if low.isdigit() and high.isdigit():
                return f"{name}: {low}-{high}{unit}"
    return None


def _scoring_rows(settings: Mapping[str, Any] | None, fields: Sequence[tuple[str, str]], group: str) -> dict[str, Any]:
    settings = settings if isinstance(settings, Mapping) else {}
    labels = dict(fields)
    rules = [(str(key), value) for key, value in settings.items() if rule_group(str(key)) == group]
    order = {key: index for index, (key, _) in enumerate(fields)}
    rules.sort(key=lambda item: (item[0] not in order, order.get(item[0], len(order)), item[0]))
    # A key worth zero points changes no score, so it is not listed (its absence is not "missing": the league sets it to 0). Only the labelled
    # points-allowed tier ladder keeps its zero rows, so that ladder has no gap. Keys without a readable label are omitted, never shown raw.
    ladder = {key for key, _ in fields if key.startswith("pts_allow_")}
    rows, unlabeled = [], 0
    for key, value in rules:
        if value is None or (value == 0 and key not in ladder):
            continue
        label = _scoring_label(key, labels)
        if label is None:
            unlabeled += 1
            continue
        rows.append({"label": label, "points": value})
    missing = [label for key, label in fields if settings.get(key) is None]
    state = "UNAVAILABLE" if not settings else "AVAILABLE" if not missing else "PARTIAL"
    return {"state": state, "rows": rows, "missing": missing, "unlabeled_count": unlabeled}


def _best_additional_player(ctx: _Context) -> dict[str, Any]:
    """Restate only a shared QB/RB/WR/TE move; otherwise show a position-separated ROS shortlist without ranking across positions."""
    moves = [move for move in ctx.decision.get("moves") or []
             if move.get("position") in SKILL_POSITIONS and move.get("kind") in ("MUST_FILL", "CURRENT_WEEK_UPGRADE", "DEPTH_UPGRADE")]
    move = next((item for item in moves if item.get("decision") in ("ADD", "ADD_DROP")), None)
    if move:
        add = move.get("add") or {}
        position = normalize_position(add.get("position") or move.get("position"))
        player = ctx.player({**add, "position": position}, rostered=False)
        drop = move.get("drop") or None
        week_rank = _ecr((add.get("rank") or {}).get("ecr"))
        current_week = (f"Week {ctx.week} consensus ECR {week_rank} (lower is better)." if week_rank is not None
                        else (ctx.decision.get("evidence") or {}).get("this_week_reason") or "This-week consensus rank unavailable.")
        ros_value = _ecr((add.get("ros_value") or {}).get("ros_ecr"))
        rest_of_season = (f"Rest-of-season consensus ECR {ros_value} (position-specific; lower is better)." if ros_value is not None
                          else "Rest-of-season consensus is unavailable.")
        return {
            "action": _move_action(move), "state_label": "VERIFIED RECOMMENDATION", "player": player,
            "drop": {"player": drop.get("player"), "position": drop.get("position")} if drop else None,
            "priority": move.get("priority"), "why": move.get("why") or "See the shared Priority Move.",
            "week_value": current_week, "playoff_value": rest_of_season,
            "safe_drop": (f"Verified by Priority Move #{move.get('priority')}." if drop else "No release needed: the shared move uses an open roster spot."),
        }

    monitored = next((item for item in moves if item.get("decision") == "MONITOR"), None)
    alternatives = []
    for position in SKILL_POSITIONS:
        pool = ctx.ros_pool(position)
        if pool:
            player = ctx.player(pool[0], rostered=False)
            alternatives.append(player)

    if monitored:
        add = monitored.get("add") or {}
        return {
            "action": MONITOR, "state_label": "MONITOR", "player": ctx.player(add, rostered=False) if add else None,
            "drop": None, "priority": monitored.get("priority"),
            "why": monitored.get("monitor_detail") or monitored.get("why") or "The shared decision is monitoring this option.",
            "week_value": (ctx.decision.get("evidence") or {}).get("this_week_reason") or "See the shared Priority Move.",
            "playoff_value": (monitored.get("rest_of_season") or {}).get("text") or "Rest-of-season value is unavailable.",
            "safe_drop": "No release is authorized by a monitored move.", "alternatives": alternatives,
        }

    evidence = ctx.decision.get("evidence") or {}
    if evidence.get("this_week_blocker") == CURRENT_WEEK_NOT_YET_PUBLISHED:
        why = (f"Week {ctx.week} consensus ranks are not published. Fresh rest-of-season options are shown by position below, "
               f"but they do not establish a Week {ctx.week} lineup or FLEX upgrade.")
    else:
        why = "The shared waiver decision has no executable QB, RB, WR, or TE Priority Move."
    return {"action": NO_RECOMMENDATION, "state_label": "NO UPGRADE VERIFIED", "player": None, "drop": None, "priority": None,
            "why": why, "week_value": evidence.get("this_week_reason") or "No supported current-week comparison.",
            "playoff_value": "Rest-of-season options below are separate by position; no cross-position rank or value is inferred.",
            "safe_drop": "No additional add beyond the Priority Moves.", "alternatives": alternatives}


def _kicker(ctx: _Context, roster: Sequence[Mapping[str, Any]] | None, scoring_settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """Show same-position kicker context, actual league scoring, and only the shared decision's executable move."""
    mine = [player for player in roster or [] if normalize_position(player.get("position")) == "K"]
    current = next((player for player in mine if player.get("is_starter") is True), mine[0] if mine else None)
    current_view = ctx.player(current, rostered=True) if current else None
    alternatives = [ctx.player(item, rostered=False) for item in ctx.ros_pool("K")[:3]]
    best = alternatives[0] if alternatives else None
    decision = ctx.decision
    week_call = _week_call(decision, "K", f"BEST KICKER FOR WEEK {ctx.week}")
    moves = [move for move in decision.get("moves") or []
             if move.get("position") == "K" and move.get("kind") in ("MUST_FILL", "CURRENT_WEEK_UPGRADE", "DEPTH_UPGRADE")]
    move = next((item for item in moves if item.get("decision") in ("ADD", "ADD_DROP")), None)
    monitored = next((item for item in moves if item.get("decision") == "MONITOR"), None)
    current_rank = (ctx.ros_roster.get(str(current.get("player_id"))) or {}) if current else {}
    best_rank = (ctx.ros_candidates.get(str(best.get("player_id"))) or {}) if best else {}
    comparison = ros_materiality(best_rank, current_rank, candidate_name=(best or {}).get("player"), roster_name=(current or {}).get("player")) if best and current else None
    drop_status = ((decision.get("ros_value") or {}).get("drop_status") or {}).get(str((current or {}).get("player_id"))) or {}

    if move:
        add, drop = move.get("add") or {}, move.get("drop") or {}
        action, state_label = _move_action(move), "VERIFIED RECOMMENDATION"
        text = f"Priority Move #{move.get('priority')}: ADD {add.get('player')}" + (
            f" · DROP {drop.get('player')}" if drop else " (open roster spot)") + "."
        safe_drop = f"Verified by Priority Move #{move.get('priority')}." if drop else "No release needed: the shared move uses an open roster spot."
    elif monitored:
        action, state_label = MONITOR, "MONITOR"
        text = monitored.get("monitor_detail") or monitored.get("why") or "The shared decision is monitoring this kicker option."
        safe_drop = "No release is authorized by a monitored move."
    elif current and not ctx.week_ranks and comparison and comparison.get("state") == "CLEAR_EDGE":
        action, state_label = PRELIMINARY, "PRELIMINARY PLAYOFF OPTION"
        text = (f"{best['player']} has a clear rest-of-season consensus edge over {current['player']}, but the Week {ctx.week} ranking check is missing. "
                "This is not an executable add/drop.")
        safe_drop = drop_status.get("reason") or "No release is authorized by the shared decision."
    elif current and ctx.week_ranks and week_call.get("state") == "HOLD":
        action, state_label = NO_RECOMMENDATION, "NO UPGRADE VERIFIED"
        text = f"KEEP {current['player']}: {week_call['text']}"
        safe_drop = drop_status.get("reason") or "The shared decision does not authorize releasing your kicker."
    elif current and current_rank.get("evidence_state") == "RANKED":
        action, state_label = NO_RECOMMENDATION, "NO UPGRADE VERIFIED"
        if best and comparison:
            text = (f"KEEP {current['player']} for now. {best['player']} is the highest-ranked available kicker by fresh rest-of-season consensus, "
                    f"but {comparison.get('reason') or 'does not establish a clear upgrade'}")
        else:
            text = f"KEEP {current['player']} for now: no available kicker has a fresh rest-of-season rank that establishes an upgrade."
        if not ctx.week_ranks:
            text += f" Week {ctx.week} consensus ranks are not published yet."
        safe_drop = drop_status.get("reason") or "No release is authorized by the shared decision."
    else:
        action, state_label = NO_RECOMMENDATION, "INSUFFICIENT EVIDENCE"
        text = "No kicker change is supported: a current kicker or fresh same-position rest-of-season comparison is unavailable."
        safe_drop = "No release is authorized by the shared decision."

    scoring = _scoring_rows(scoring_settings, KICKER_SCORING_FIELDS, "K")
    missing = []
    if not ctx.week_ranks:
        missing.append(f"Week {ctx.week} kicker consensus ranks are unavailable.")
    if any(game["week"] > ctx.week for game in (current_view or {}).get("playoff_games") or []):
        missing.append("A separate kicker ranking for the championship week is not available in the current-week source.")
    missing.extend(("Kicker-specific recent field-goal and extra-point attempts are not part of this comparison.",
                    "Game weather and wind are not part of this comparison."))
    return {
        "action": action, "state_label": state_label, "text": text, "current": current_view, "week": week_call,
        "add": {"player": (move.get("add") or {}).get("player")} if move else None,
        "drop": {"player": (move.get("drop") or {}).get("player")} if move and move.get("drop") else None,
        "alternatives": alternatives, "comparison": comparison, "safe_drop": safe_drop, "scoring": scoring,
        "missing": missing, "submits_transactions": False,
    }


def _rest_of_season_call(decision, position, label) -> dict[str, Any]:
    ros = decision.get("rest_of_season") or {}
    if ros.get("state") != "AVAILABLE":
        return {"state": "UNAVAILABLE", "label": label, "player": None, "text": f"Not supported: {ros.get('reason') or 'rest-of-season consensus is unavailable.'}"}
    moves = [move for move in decision.get("moves") or [] if move.get("position") == position and move.get("kind") == "DEPTH_UPGRADE"]
    if moves:
        move = moves[0]
        add, drop = move.get("add") or {}, move.get("drop") or {}
        if move.get("decision") in ("ADD", "ADD_DROP"):
            return {"state": "SUPPORTED", "label": label, "player": add.get("player"),
                    "text": f"ADD {add.get('player')}" + (f" · DROP {drop.get('player')}" if drop else " (open roster spot)")
                            + f" — Priority Move #{move.get('priority')}. {move.get('why') or ''}".rstrip()}
        return {"state": "MONITOR", "label": label, "player": None,
                "text": f"No stash is supported yet (Priority Move #{move.get('priority')} is monitored): {move.get('monitor_detail') or move.get('why') or ''}".rstrip()}
    note = next((item for item in decision.get("depth_notes") or [] if item.get("position") == position), None)
    if note:
        return {"state": note.get("state") or "CLOSE_CALL", "label": label, "player": None, "text": f"None supported: {note.get('text')}"}
    return {"state": "NONE", "label": label, "player": None,
            "text": f"None supported: no available {position} is a verified rest-of-season upgrade over your {position} bench."}


def _running_backs(ctx, roster, candidates, catalog, owner_ids) -> dict[str, Any]:
    week = ctx.week
    mine = [ctx.player(player, rostered=True) | {"starter": player.get("is_starter") is True, "slot": player.get("lineup_slot") or "BENCH"}
            for player in roster if normalize_position(player.get("position")) == "RB"]
    by_team: dict[str, list] = {}
    for candidate in candidates:
        if candidate["position"] == "RB" and candidate["team"]:
            by_team.setdefault(candidate["team"], []).append(candidate)
    for options in by_team.values():
        options.sort(key=lambda item: (item.get("depth_chart_order") or 99, str(item.get("player") or ""), item["player_id"]))

    def options_for(team):
        return [ctx.player(item, rostered=False) for item in (by_team.get(team) or [])[:2]]

    insurance = []
    for player in sorted((item for item in mine if item["starter"]), key=lambda item: (item["health_state"] not in AT_RISK_HEALTH, str(item["player"]))):
        insurance.append({"for": player["player"], "team": player["team"], "health_state": player["health_state"], "options": options_for(player["team"])})
    covered = next((row for row in insurance if row["health_state"] in AT_RISK_HEALTH and row["options"]), None)
    openings = []
    for player_id, record in (catalog or {}).items():
        record = record if isinstance(record, Mapping) else {}
        status = str(record.get("injury_status") or "").upper()
        team = canonical_team(record.get("team"))
        if (normalize_position(record.get("position")) != "RB" or record.get("depth_chart_position") != "RB" or record.get("depth_chart_order") != 1
                or status not in OPENING_PRIORITY or not team or str(player_id) in owner_ids or not by_team.get(team)):
            continue
        openings.append({"team": team, "starter": record.get("full_name") or " ".join(str(record.get(key) or "") for key in ("first_name", "last_name")).strip(),
                         "injury_status": status.title() if status not in ("IR", "PUP") else status, "body_part": record.get("injury_body_part"),
                         "priority": OPENING_PRIORITY[status], "options": options_for(team)[:1]})
    openings.sort(key=lambda row: (row["priority"], (row["options"][0].get("depth_chart_order") or 99) if row["options"] else 99, row["team"]))
    leaders = [ctx.player(entry, rostered=False) for entry in ctx.ros_pool("RB")[:5]]
    week_call = _week_call(ctx.decision, "RB", f"BEST SUPPORTED WEEK {week} RB OPTION")
    ros_call = _rest_of_season_call(ctx.decision, "RB", "BEST PLAYOFF DEPTH OPTION")
    insurance_call = ({"state": "SCREENING", "label": "BEST INJURY INSURANCE OPTION", "player": covered["options"][0]["player"],
                       "text": (f"{covered['options'][0]['player']} ({covered['team']}) — same NFL team as your {covered['health_state'].title()} starter "
                                f"{covered['for']}" + (f"; Sleeper lists him RB{covered['options'][0]['depth_chart_order']}" if covered['options'][0].get('depth_chart_order') else "")
                                + ". Screening only: his starter's injury does not guarantee him more work.")}
                      if covered else {"state": "NONE", "label": "BEST INJURY INSURANCE OPTION", "player": None,
                                       "text": "None needed now: none of your starting RBs carries an injury designation." if not any(
                                           row["health_state"] in AT_RISK_HEALTH for row in insurance)
                                       else "None available: no verified available RB plays for your injured starter's team."})
    for call in (week_call, insurance_call, ros_call):
        call["action"] = _action(call)
    return {
        "mine": mine, "need": _rb_need(ctx.decision, week, ctx.week_ranks), "week": week_call, "insurance_call": insurance_call, "insurance": insurance,
        "openings": openings[:6], "rest_of_season": ros_call,
        "leaders": leaders, "leaders_note": ROS_ORDER_NOTE, "screening_note": SCREENING_NOTE, "market": ctx.market_line("RB"),
    }


def _rb_need(decision, week, ranks_ready) -> dict[str, Any]:
    """Whether the roster needs an RB to field this week's lineup, from the decision's own slot needs, coverage notes, and health watch."""
    fills = [move for move in decision.get("moves") or [] if move.get("kind") == "MUST_FILL" and move.get("position") == "RB"]
    if fills:
        move = fills[0]
        return {"label": "RB ADD NEEDED", "action": _move_action(move) if move.get("decision") in ("ADD", "ADD_DROP") else MONITOR,
                "text": f"Priority Move #{move.get('priority')} ({move.get('state_label')}): {move.get('why') or move.get('monitor_detail') or 'a required RB slot needs a player.'}"}
    watch = [item for item in decision.get("health_watch") or [] if item.get("position") == "RB"]
    uncovered = [item for item in watch if not item.get("backups")]
    if uncovered:
        names = ", ".join(f"{item['player']} ({str(item['health_state']).title()})" for item in uncovered)
        return {"label": "RB COVER NOT VERIFIED", "action": MONITOR, "text": f"No healthy bench cover is verified for {names}; check his status before kickoff."}
    covers = [f"{item['backups'][0]['player']} covers {item['player']} ({str(item['health_state']).title()})" for item in watch]
    covers += [note["note"] for note in decision.get("lineup_notes") or [] if str(note.get("slot") or "").upper() in ("RB", "FLEX") and note.get("note")]
    upgrade = (f"Whether an available RB would be an upgrade this week waits for Week {week} ranks." if not ranks_ready
               else f"Whether an available RB is an upgrade this week is the Week {week} option below.")
    return {"label": "NO RB ADD NECESSARY", "action": NO_RECOMMENDATION,
            "text": "Every RB and FLEX slot can be filled this week" + (f": {'; '.join(covers)}." if covers else " with healthy players.") + f" {upgrade}"}


def _defense(ctx, roster, *, playoffs=None, schedule_rows=None, catalog=None, evidence=None) -> dict[str, Any]:
    decision, week = ctx.decision, ctx.week
    mine = [player for player in roster if normalize_position(player.get("position")) == "DEF"]
    current = next((player for player in mine if player.get("is_starter") is True), mine[0] if mine else None)
    current_view = ctx.player(current, rostered=True) if current else None
    current_value = ctx.ros_roster.get(str(current.get("player_id"))) if current else None
    board = []
    for entry in ctx.ros_pool("DEF"):
        view = ctx.player(entry, rostered=False)
        if current_value:
            materiality = ros_materiality(entry, current_value, candidate_name=entry.get("player"), roster_name=current.get("player"))
            view.update(edge=materiality.get("state"), edge_label=materiality.get("label"))
        board.append(view)
    clearly = [row for row in board if row.get("edge") == "CLEAR_EDGE"]
    week_call = _week_call(decision, "DEF", f"BEST DEFENSE FOR WEEK {week}")
    if (decision.get("rest_of_season") or {}).get("state") != "AVAILABLE":
        playoff_call = {"state": "UNAVAILABLE", "label": "BEST DEFENSE FOR THE PLAYOFFS", "player": None,
                        "text": f"Not supported: {(decision.get('rest_of_season') or {}).get('reason') or 'rest-of-season consensus is unavailable.'}"}
    elif clearly:
        best = clearly[0]
        playoff_call = {"state": "SUPPORTED", "label": "BEST DEFENSE FOR THE PLAYOFFS", "player": best["player"],
                        "text": f"{best['player']} — every published expert ranks them ahead of {current.get('player')} for the rest of the season "
                                f"(DEF ROS ECR {best['ros_ecr']:.1f}, experts {best['ros_range']} vs {current_view['ros_ecr']:.1f}, experts {current_view['ros_range']})."}
    elif current:
        playoff_call = {"state": "NONE", "label": "BEST DEFENSE FOR THE PLAYOFFS", "player": None,
                        "text": f"No available defense is clearly ahead of {current.get('player')} for the rest of the season (expert ranges overlap or trail)."}
    else:
        playoff_call = {"state": "NOT_SUPPORTED", "label": "BEST DEFENSE FOR THE PLAYOFFS", "player": None, "text": "No rostered defense was found to compare."}
    # Bench releases still free after the Priority Moves: a drop an executable move already takes is never offered again.
    releasable = _spare_releases(decision)
    stash_call = ({"state": "COST", "label": "BEST DEFENSE TO STASH", "player": None,
                   "text": "Holding a second defense needs a bench release; the engine lists these as releasable: "
                           + ", ".join(f"{entry['player']} ({entry['position']})" for entry in releasable[:3]) + ". Weigh that cost before stashing."}
                  if releasable else
                  {"state": "NOT_SUPPORTED", "label": "BEST DEFENSE TO STASH", "player": None,
                   "text": "Not supported: holding a second defense needs a bench release, and no bench player is verified as releasable."})
    keep = {"label": f"KEEP {str((current or {}).get('player') or 'YOUR DEFENSE').upper()}?", "state": "UNAVAILABLE", "text": "No rostered defense was found."}
    move = next((item for item in decision.get("moves") or [] if item.get("position") == "DEF" and item.get("decision") in ("ADD", "ADD_DROP")), None)
    if current:
        status = ((decision.get("ros_value") or {}).get("drop_status") or {}).get(str(current.get("player_id"))) or {}
        if move and (move.get("drop") or {}).get("player_id") == str(current.get("player_id")):
            keep.update(state="REPLACE", label=f"{str(current.get('player')).upper()}: RELEASED",
                        text=f"Replace: Priority Move #{move.get('priority')} adds {(move.get('add') or {}).get('player')} and releases {current.get('player')}.")
        elif move:
            keep.update(state="KEEP", text=f"KEEP. Priority Move #{move.get('priority')} adds {(move.get('add') or {}).get('player')} without releasing {current.get('player')}.")
        else:
            state = week_call["state"]
            check = (f"which waits for Week {week} ranks." if state == "WAITING" else "which the current-week ranks do not show." if state == "HOLD"
                     else "which current-week evidence cannot check yet.")
            ahead = (f" For the playoffs, {clearly[0]['player']} is clearly ahead; releasing {current.get('player')} also needs them to rank ahead this week, "
                     + check) if clearly else ""
            keep.update(state="KEEP", text=f"KEEP for now. {status.get('reason') or 'No supported replacement exists.'}{ahead}")
    for call in (week_call, playoff_call):
        call["action"] = _action(call)
    alternative = clearly[0] if clearly else (board[0] if board else None)
    matchup = _defense_matchup(ctx, current, current_view, alternative, bool(clearly), playoff_call, playoffs, schedule_rows, catalog, evidence) if current else None
    stats = ({"missing": [matchup["limitation"]], "evidence": [f"Observed nflverse team statistics through Week {matchup['evidence']['through_week']} "
                                                             "(informational; they never change this option)"]}
             if matchup and matchup["state"] == "AVAILABLE" else
             {"missing": [matchup["limitation"] if matchup and matchup["state"] != "UNAVAILABLE" else DEFENSE_STATS_MISSING], "evidence": []})
    others = [player.get("player") for player in mine if player is not current and player.get("player")]
    options = _defense_options(ctx, current, current_view, week_call, playoff_call, clearly, releasable, move, stats, others=others) if current else []
    name = (current or {}).get("player")
    if move:
        dropped = (move.get("drop") or {}).get("player")
        safe_drop = (f"Verified by Priority Move #{move.get('priority')}, which releases {dropped}." if dropped
                     else f"No release needed: Priority Move #{move.get('priority')} uses an open roster spot.")
    elif releasable:
        safe_drop = "Bench release possible: " + ", ".join(f"{entry['player']} ({entry['position']})" for entry in releasable[:3]) + "."
    elif current:
        safe_drop = (f"{NO_SAFE_DROP}: {name} is protected until a defense ranks ahead of it this week and is clearly ahead for the rest of the "
                     "season, and no bench player is releasable.")
    else:
        safe_drop = "No rostered defense was found."
    return {"current": current_view, "week": week_call, "playoffs": playoff_call, "stash": stash_call, "keep": keep, "board": board,
            "board_note": ROS_ORDER_NOTE, "market": ctx.market_line("DEF"), "options": options, "alternative": alternative, "matchup": matchup,
            "safe_drop": safe_drop, "next_action": _defense_next_action(ctx, current, options, move, matchup, alternative, bool(clearly)),
            # The shared Priority Move's defense add, so the card names it as the move and any other defense only as "also watch".
            "move_add": ({"priority": move.get("priority"), "player": (move.get("add") or {}).get("player"),
                          "player_id": str((move.get("add") or {}).get("player_id") or "")} if move else None)}


def _defense_matchup(ctx, current, view, alternative, clear, playoff_call, playoffs, schedule_rows, catalog, evidence) -> dict[str, Any]:
    """The observed matchup comparison for the Defense Options section, with the expert evidence kept on its own line (never mixed in)."""
    week, name = ctx.week, current.get("player")
    basis = (f"every published expert ranks them ahead of {name} for the rest of the season" if clear
             else "the highest-ranked available defense for the rest of the season, not clearly ahead of yours" if alternative else None)

    def ranks(item):
        return f"{item['player']} {_ecr(item.get('week_ecr'))}" if _ecr(item.get("week_ecr")) is not None else f"{item['player']} unranked"

    if ctx.week_ranks:
        week_expert = f"Week {week} expert ranks (ECR, lower is better): " + "; ".join(ranks(item) for item in (view, alternative) if item) + "."
    elif (ctx.decision.get("evidence") or {}).get("this_week_blocker") == CURRENT_WEEK_NOT_YET_PUBLISHED:
        week_expert = f"Week {week} expert ranks are not published yet."
    else:
        week_expert = f"Week {week} expert ranks are unavailable."
    if alternative and alternative.get("ros_ecr") is not None and view.get("ros_ecr") is not None:
        span = (lambda item: f" (experts {item['ros_range']})" if item.get("ros_range") else "")
        playoff_expert = (f"Expert consensus for the rest of the season: {alternative['player']} ROS ECR {alternative['ros_ecr']:.1f}{span(alternative)} vs "
                          f"{name} {view['ros_ecr']:.1f}{span(view)}" + (f" — {alternative['edge_label']}." if alternative.get("edge_label") else "."))
    else:
        playoff_expert = playoff_call.get("text")
    return defense_matchup_view(evidence, current=view, alternative=alternative, alternative_basis=basis, week=week, playoffs=playoffs,
                                schedule_rows=schedule_rows, catalog=catalog, week_expert=week_expert, playoff_expert=playoff_expert)


def _observed_sentence(matchup: Mapping[str, Any] | None) -> str:
    """What the observed statistics say across this week, your playoff weeks, and the championship week, in one sentence."""
    if not matchup or matchup.get("state") != "AVAILABLE":
        return "Observed team statistics are not " + ("current" if (matchup or {}).get("state") == "NOT_CURRENT" else "available") + ", so they are not compared."
    scopes = {"BEST PLAYOFF DEFENSE": "your playoff weeks", "BEST CHAMPIONSHIP DEFENSE": "the championship week"}
    phrases: dict[str, list[str]] = {}
    for call in matchup.get("calls") or []:
        team = (matchup["current"] if call["state"] == "FAVORS_CURRENT" else matchup.get("alternative") or {}).get("player") if call.get("team") else None
        phrase = f"favor {team}" if team else "are incomplete" if call["state"] in ("INSUFFICIENT", "WITHHELD") else "name no winner"
        scope = scopes.get(call["label"]) or call["label"].removeprefix("BEST ").removesuffix(" DEFENSE").title()
        phrases.setdefault(phrase, []).append(scope)
    parts = [f"{phrase} for {' and '.join(names) if len(names) < 3 else ', '.join(names[:-1]) + ', and ' + names[-1]}" for phrase, names in phrases.items()]
    return "Observed statistics " + " and ".join(parts) + "."


def _defense_next_action(ctx, current, options, move, matchup, alternative, clear) -> dict[str, Any]:
    """RECOMMENDED NEXT ACTION for the defense, restated from the decision's own options: the observed statistics are context, never a trigger."""
    if not current:
        return {"action": NO_RECOMMENDATION, "text": "No rostered defense was found."}
    week, name = ctx.week, current.get("player")
    if move:
        add, drop = (move.get("add") or {}).get("player"), (move.get("drop") or {}).get("player")
        return {"action": _move_action(move), "text": f"Priority Move #{move.get('priority')}: ADD {add}" + (f" · DROP {drop}" if drop else "") + "."}
    add = next((option for option in options if option["option"] == PLAYOFF_DEFENSE_OPTION), None)
    observed = _observed_sentence(matchup)
    if add and add["action"] == PRELIMINARY:
        expert = f" Expert rest-of-season consensus favors {add['player']}." if clear else ""
        return {"action": PRELIMINARY,
                "text": (f"Decide on {add['player']} before waivers process. The app does not authorize this claim ({add['blocker']}), so claiming means "
                         f"releasing {name} on your own judgment. {observed}{expert} If you keep {name}, recheck here when Week {week} ranks publish.")}
    keep = next((option for option in options if option["option"].startswith("KEEP ")), None)
    if add and add["action"] == WATCHLIST:
        return {"action": WATCHLIST, "text": f"Keep {name} this week; {add['player']} stays on the watchlist. {observed}"}
    return {"action": (keep or {}).get("action", NO_RECOMMENDATION), "text": f"{(keep or {}).get('summary') or f'Keep {name}.'} {observed}".strip()}


def _defense_options(ctx, current, view, week_call, playoff_call, clearly, releasable, move, stats=None, others=()) -> list[dict[str, Any]]:
    """KEEP, REPLACE FOR THIS WEEK, PLAYOFF DEFENSE TO WATCH, and the extra-defense watchlist, each restated from the decision with its evidence, gaps,
    roster cost, and drop safety. Only the decision's own moves are RECOMMENDATIONs; a clear rest-of-season edge is at most PRELIMINARY
    while this week's ranks are missing, and nothing here releases a protected player. `stats` only adds the observed team statistics' evidence
    line and gaps; it never changes an action."""
    week, name = ctx.week, current.get("player")
    stats = stats or {"missing": [DEFENSE_STATS_MISSING], "evidence": []}
    ranks_ready, waiting = ctx.week_ranks, week_call["state"] == "WAITING"
    ros = ctx.decision.get("rest_of_season") or {}
    engine = bool(move and (move.get("drop") or {}).get("player_id") == str(current.get("player_id")))
    best = clearly[0] if clearly else None

    def games(item):
        return ", ".join(f"W{game['week']} {game['text']}" for game in item.get("playoff_games") or []) or "playoff schedule unavailable"

    def this_week(item):
        rank = (f"Week {week} ECR {_ecr(item.get('week_ecr'))}" if _ecr(item.get("week_ecr")) is not None
                else f"unranked in Week {week}" if ranks_ready else f"no Week {week} rank yet")
        return f"{item['player']} {item.get('week_game') or '(game unavailable)'} · {rank}"

    def rest(item):
        value = (f"ROS ECR {_ecr(item.get('ros_ecr'))}" + (f" (experts {item['ros_range']})" if item.get("ros_range") else "")
                 if _ecr(item.get("ros_ecr")) is not None else "no fresh ROS rank")
        return f"{item['player']}: {value} · playoff weeks {games(item)}"

    week_missing = [] if ranks_ready else [f"Week {week} defense consensus ranks" + (" (not published yet)" if waiting else "")]
    bench = ", ".join(f"{entry['player']} ({entry['position']})" for entry in releasable[:3])
    protected = f"{name} is protected: released only for a defense that ranks ahead this week and is clearly ahead for the rest of the season."
    no_bench = f"{NO_SAFE_DROP}: no bench player is releasable."
    keep_action = NO_RECOMMENDATION if engine else RECOMMENDATION if week_call["state"] == "HOLD" else MONITOR
    keep_summary = (f"Priority Move #{move.get('priority')} replaces {name}." if engine
                    else f"Keep {name}: it ranks ahead of every ranked available defense this week." if week_call["state"] == "HOLD"
                    else f"Keep {name} for now and watch for Week {week} ranks: no replacement is verified yet.")
    covers_best = bool(move and best and str((move.get("add") or {}).get("player_id")) == str(best.get("player_id")))
    # The extra-defense card pairs only a clearly-ahead defense that is neither held after the Priority Move nor the move's own add.
    held_after = _defenses_after_move(name, others, move)
    extra = next((row for row in clearly if row.get("player") not in held_after
                  and str(row.get("player_id")) != str(((move or {}).get("add") or {}).get("player_id"))), None)
    if engine and covers_best:
        add_action, add_summary, add_blocker = NO_RECOMMENDATION, f"Covered by Priority Move #{move.get('priority')} (the REPLACE option).", None
    elif engine and best:
        add_action, add_blocker = WATCHLIST, None
        add_summary = (f"{playoff_call['text']} Priority Move #{move.get('priority')} adds {(move.get('add') or {}).get('player')} instead this week; "
                       f"adding {best['player']} as well needs another roster spot.")
    elif ros.get("state") != "AVAILABLE" or not best:
        add_action, add_summary, add_blocker = NO_RECOMMENDATION, playoff_call["text"], None
    elif not ranks_ready:
        add_action = PRELIMINARY
        add_blocker = (f"{NO_SAFE_DROP} — releasing {name} waits for the Week {week} check, and no bench player is releasable" if not releasable
                       else f"releasing {name} waits for the Week {week} check; a bench release ({bench}) is the extra-defense option")
        add_summary = f"{playoff_call['text']} Not executable yet: {add_blocker}."
    else:
        add_action, add_blocker = WATCHLIST, None
        add_summary = f"{playoff_call['text']} This week's ranks do not support releasing {name}, so it stays on the watchlist."
    if engine and not covers_best:
        add_cost = (f"Needs a roster spot: Priority Move #{move.get('priority')} already releases {name} for {(move.get('add') or {}).get('player')}, "
                    f"so {(best or {}).get('player') or 'another defense'} would need a bench release ({bench or 'none releasable'}).")
    elif engine:
        add_cost = f"Releases {name} (Priority Move #{move.get('priority')})."
    elif not ranks_ready:
        add_cost = f"Needs a roster spot: {name} (protected until the Week {week} check) or a bench player ({bench or 'none releasable'})."
    else:
        add_cost = (f"Needs a roster spot: this week's ranks do not verify releasing {name}, so a bench player ({bench or 'none releasable'}) "
                    "would have to go.")
    options = [
        {"option": f"KEEP {str(name).upper()}", "action": keep_action, "summary": keep_summary, "immediate": this_week(view), "playoff": rest(view),
         "evidence": ["The shared waiver decision's protection rule for your starting defense", f"Stored NFL schedule: {name} {view.get('week_game') or '(game unavailable)'}",
                      *stats["evidence"]],
         "missing": week_missing + stats["missing"], "roster_cost": "None.", "safe_drop": "Not needed."},
        {"option": f"REPLACE {str(name).upper()} FOR WEEK {week}", "action": _action(week_call), "summary": week_call["text"],
         "immediate": (f"Priority Move #{move.get('priority')} adds {(move.get('add') or {}).get('player')} this week." if engine else this_week(view)),
         "playoff": "Week-only option; the playoff view is the PLAYOFF DEFENSE TO WATCH option.",
         "evidence": ([f"Week {week} defense consensus ranks"] if ranks_ready else [f"Stored NFL schedule for Week {week}"]) + stats["evidence"],
         "missing": week_missing + stats["missing"], "roster_cost": f"Releases {name}.",
         "safe_drop": f"Verified by Priority Move #{move.get('priority')}." if engine else f"{NO_SAFE_DROP}: {protected}"},
        {"option": PLAYOFF_DEFENSE_OPTION, "action": add_action, "summary": add_summary, "blocker": add_blocker, "player": (best or {}).get("player"),
         "immediate": this_week(best) if best else "No candidate is clearly ahead.", "playoff": f"{rest(best)}. Compared with your {rest(view)}" if best else rest(view),
         "evidence": ([f"Fresh rest-of-season consensus (published {ros.get('source_date')}): every published expert ranks {best['player']} ahead of {name}"]
                      if best and ros.get("state") == "AVAILABLE" else ["Rest-of-season consensus"]) + stats["evidence"],
         "missing": week_missing + stats["missing"],
         "roster_cost": add_cost,
         "safe_drop": (f"Verified by Priority Move #{move.get('priority')}." if engine and covers_best
                       else ("Bench release possible (alternatives — choose one, not cumulative): " if len(releasable) > 1 else "Bench release possible: ")
                       + f"{bench}." if releasable else no_bench)},
        {"option": HOLD_EXTRA_DEFENSE + (" — WATCHLIST" if releasable and extra else ""), "action": WATCHLIST if releasable and extra else NO_RECOMMENDATION,
         "summary": (_hold_outcomes(extra, releasable, held_after, (move or {}).get("drop")) if releasable and extra
                     else f"Covered by Priority Move #{move.get('priority')}, which adds {best['player']}; no other defense is clearly ahead to pair with it."
                     if best and not extra and move
                     else f"Possible only by releasing a bench player ({bench}); an extra defense scores only in weeks you start it." if releasable
                     else f"Not supported: holding a second defense needs a bench release. {no_bench}"),
         "immediate": "No change to this week's starter.",
         "playoff": f"Adds {extra['player']} beside {_joined(held_after)}." if extra and held_after else "No other defense is clearly ahead to pair with yours.",
         "evidence": ["The shared waiver decision's drop candidates"], "missing": [] if releasable else ["A verified bench release"],
         "roster_cost": (f"Releases ONE bench player ({bench}) — alternatives, choose one, not cumulative"
                         + ("; the same releases are offered for QB insurance." if _insurance_items(ctx.decision) else ".")
                         if releasable else "Would weaken your bench: no bench player is releasable."),
         "safe_drop": f"Bench release possible (alternatives — choose one, not cumulative): {bench}." if releasable else no_bench},
    ]
    if engine:
        # The decision releases the current defense: its card states that release (never KEEP), and keeping it means skipping the move.
        number, added = move.get("priority"), (move.get("add") or {}).get("player")
        reason = (move.get("drop") or {}).get("reason")
        options[0].update(option=f"{str(name).upper()} — RELEASED BY PRIORITY MOVE #{number}", action=NO_RECOMMENDATION,
                          summary=f"Not kept: Priority Move #{number} releases {name} to add {added}. Keeping {name} means skipping that move.",
                          evidence=[f"Priority Move #{number}: {reason}" if reason else f"Priority Move #{number} releases {name}",
                                    f"Stored NFL schedule: {name} {view.get('week_game') or '(game unavailable)'}", *stats["evidence"]],
                          roster_cost=f"Keeping {name} means skipping Priority Move #{number} (ADD {added}).",
                          safe_drop=f"{name} is the verified release in Priority Move #{number}.")
    if move and not engine:
        # The decision's defense move keeps the current defense (it releases another player or uses an open roster spot), so every option
        # restates that move; none may describe releasing the current defense.
        number, added, dropped = move.get("priority"), (move.get("add") or {}).get("player"), (move.get("drop") or {}).get("player")
        via, cost = (f"by releasing {dropped}", f"Releases {dropped}.") if dropped else ("into an open roster spot", "Uses an open roster spot.")
        covered = f"Priority Move #{number} adds {added} {via} and keeps {name}."
        verified = f"Verified by Priority Move #{number}." if dropped else "Not needed: open roster spot."
        if move.get("kind") in ("MUST_FILL", "CURRENT_WEEK_UPGRADE"):
            # A this-week move puts the added defense in the lineup slot: that is the Week N replacement, while the current defense stays rostered.
            slot, why = move.get("slot") or "DEF", f" {move['why']}" if move.get("why") else ""
            options[0].update(action=NO_RECOMMENDATION, summary=f"{name} stays on your roster: Priority Move #{number} adds {added} {via} to take your {slot} slot in Week {week}.")
            options[1].update(action=_move_action(move), summary=f"Week {week}: Priority Move #{number} adds {added} {via} to take your {slot} slot; {name} stays on your roster.{why}",
                              immediate=f"Priority Move #{number} adds {added} this week.", roster_cost=cost, safe_drop=verified)
        else:
            options[0].update(action=NO_RECOMMENDATION, summary=f"{covered} No separate action is needed for {name}.")
            options[1].update(action=NO_RECOMMENDATION, summary=f"Not needed: {covered}", immediate=f"Priority Move #{number} adds {added} this week.",
                              roster_cost=f"None: {name} is not released.", safe_drop="Not needed.")
        if best and str((move.get("add") or {}).get("player_id")) == str(best.get("player_id")):
            options[2].update(action=NO_RECOMMENDATION, summary=f"Covered: {covered}", blocker=None, roster_cost=cost, safe_drop=verified)
        # Every defense still rostered after the move is listed (a third rostered defense is not hidden).
        held = [added, name, *(other for other in others if other != dropped)]
        held_text = ", ".join(held[:-1]) + f" and {held[-1]}"
        options[3].update(option=HOLD_EXTRA_DEFENSE, action=NO_RECOMMENDATION, summary=f"Covered: {covered} You would hold {held_text}.",
                          immediate=f"Priority Move #{number} adds {added} this week.", playoff=f"Holds {held_text}.", missing=[],
                          roster_cost=cost, safe_drop=verified)
    return options


def _defenses_after_move(name, others, move) -> list[str]:
    """The defenses rostered after the shared Priority Move: its released player removed, its added defense included."""
    move = move or {}
    dropped, add = (move.get("drop") or {}).get("player"), move.get("add") or {}
    held = [player for player in [name, *others] if player and player != dropped]
    if add.get("player") and normalize_position(add.get("position") or move.get("position")) == "DEF" and add["player"] not in held:
        held.insert(0, add["player"])
    return held


def _joined(names) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"


def _releasable(decision) -> list[dict[str, Any]]:
    """The engine's drop candidates that are verified or releasable (one drop judgement)."""
    return [entry for entry in (decision.get("drop_candidates") or {}).get("players") or [] if entry.get("state") in ("VERIFIED_DROP", "RELEASABLE")]


def _move_drop_ids(decision) -> set[str]:
    """Players an executable Priority Move already releases."""
    return {str((move.get("drop") or {}).get("player_id")) for move in decision.get("moves") or []
            if move.get("decision") in ("ADD", "ADD_DROP") and move.get("drop")}


def _spare_releases(decision) -> list[dict[str, Any]]:
    """Releasable bench players still free after the Priority Moves; a move's own drop is never offered for another add."""
    used = _move_drop_ids(decision)
    return [entry for entry in _releasable(decision) if str(entry.get("player_id")) not in used]


def _hold_outcomes(best, releasable, held_after_move, move_drop=None) -> str:
    """One stated outcome per bench release the engine lists (on the roster after the Priority Move); no option is chosen or recommended.
    A defense is never paired with itself or with one already held or being added."""
    joined = _joined
    if not best or best["player"] in held_after_move:
        return "No other defense is clearly ahead to pair with the defenses you hold. Not checked by the waiver engine — not a recommendation."
    lines = []
    for entry in releasable[:3]:
        player = entry.get("player")
        if not player or str(entry.get("player_id")) == str((move_drop or {}).get("player_id") or "-"):
            continue  # the Priority Move's own release is already reflected in held_after_move
        held = [*(name for name in held_after_move if name != player), best["player"]]
        lines.append(f"release {player} ({entry.get('position')}) → you hold {joined(held)} ({len(held)} defense{'s' if len(held) != 1 else ''})")
    if not lines:
        return (f"No bench release left after the Priority Moves, so {best['player']} cannot be added beside the defenses you hold. "
                "Not checked by the waiver engine — not a recommendation.")
    outcomes = "; ".join(lines)
    return (outcomes[0].upper() + outcomes[1:] + ". ") + (
        f"Adding {best['player']} needs one of these bench releases; an extra defense scores only in weeks you start it. "
        "Not checked by the waiver engine — not a recommendation.")


def _roster_plan(decision, roster, schedule, playoff_weeks) -> dict[str, Any]:
    weaknesses = []
    for watch in decision.get("health_watch") or []:
        backups = ", ".join(f"{item['player']} ({item['position']})" for item in watch.get("backups") or [])
        weaknesses.append(f"{watch['player']} ({watch['position']}, starter) is {str(watch['health_state']).title()}"
                          + (f"; verified bench cover: {backups}." if backups else "; no healthy bench cover is verified."))
    for player in roster:
        if player.get("is_starter") is False and player.get("health_state") in ("DOUBTFUL", "OUT", "IR"):
            weaknesses.append(f"{player.get('player')} ({normalize_position(player.get('position'))}, bench) is {str(player.get('health_state')).title()}.")
    for position, need in ((decision.get("team_needs") or {}).get("positions") or {}).items():
        if need.get("state") == "AVAILABLE" and need.get("depth_status") == "BELOW_TARGET":
            weaknesses.append(f"{position} depth is below its target ({need.get('rostered_or_eligible')} rostered vs a target of {need.get('depth_target')}).")
    statuses = (decision.get("ros_value") or {}).get("drop_status") or {}
    bench = [player for player in roster if player.get("is_starter") is False]
    releasable = _spare_releases(decision)
    # One drop judgement: a player the engine lists as releasable, or a move releases, is never also listed as a player to protect.
    released = {str(entry.get("player_id")) for entry in _releasable(decision)} | {str((move.get("drop") or {}).get("player_id"))
                                                                                    for move in decision.get("moves") or [] if move.get("drop")}
    protect = [{"player": player.get("player"), "position": normalize_position(player.get("position")), "reason": statuses[str(player.get("player_id"))].get("reason")}
               for player in bench if (statuses.get(str(player.get("player_id"))) or {}).get("state") == "PROTECTED"
               and str(player.get("player_id")) not in released]
    if isinstance(decision.get("watchlist"), Mapping):
        # One protect source: the decision's watchlist, shared with the Waiver Plan "Who to protect" row and the playoff view.
        protect = [{"player": item.get("player"), "position": item.get("position"), "reason": item.get("reason")}
                   for item in decision["watchlist"].get("protect") or []]
    used = _move_drop_ids(decision)
    flexibility = (f"{len(releasable)} bench player(s) are releasable by the engine's rules{' after the Priority Moves' if used else ''}: "
                   + ", ".join(f"{entry['player']} ({entry['position']})" for entry in releasable) + "."
                   if releasable else "No bench release left after the Priority Moves." if used
                   else "No bench player is verified as releasable, so an add needs a same-position upgrade the engine verifies.")
    stored = [week for week in playoff_weeks if week in schedule["weeks"]]
    byes = {week: sorted(schedule["teams"] - {team for (team, game_week) in schedule["games"] if game_week == week}) for week in stored}
    if not playoff_weeks:
        bye_text = "Playoff weeks are not verified, so playoff byes are not checked."
    elif len(stored) < len(playoff_weeks):
        bye_text = "The stored NFL schedule does not cover every playoff week, so playoff byes are not fully checked."
    elif not any(byes.values()):
        bye_text = f"No NFL team has a bye in Weeks {playoff_weeks[0]}–{playoff_weeks[-1]}."
    else:
        bye_text = "; ".join(f"Week {week} byes: {', '.join(teams)}" for week, teams in byes.items() if teams) + "."
    return {"weaknesses": weaknesses, "protect": protect, "flexibility": flexibility, "playoff_byes": bye_text}


CHAMPIONSHIP_VIEW_CONTRACT_ID = "waiver.championship_view.v1"
CHAMPIONSHIP_VIEW_POSITIONS = ("QB", "RB", "WR", "TE", "FLEX", "K", "DEF")
INSURANCE_READY_STATES = ("AVAILABLE_WITH_RELEASE", "AVAILABLE_OPEN_SPOT", "CANDIDATE_NO_RELEASE")


def _insurance_items(decision) -> list[dict[str, Any]]:
    return [item for item in (decision.get("insurance") or {}).get("items") or [] if item.get("state") in INSURANCE_READY_STATES]


def _insurance_text(item) -> str:
    """Trigger first, then the candidates, then the release alternatives (never reads as a standing drop)."""
    names = "; ".join(f"{cand.get('player')} ({cand.get('team')}, {cand.get('kickoff_text')})" for cand in item.get("candidates") or [])
    if item.get("state") == "AVAILABLE_OPEN_SPOT":
        release = "No release needed (open roster spot)."
    elif item.get("state") == "CANDIDATE_NO_RELEASE":
        release = "Release: no verified release available."
    else:
        safe = [f"{option['player']} ({option['position']})" for option in item.get("options") or [] if (option.get("safety") or {}).get("state") == "SAFE"]
        # Guardian N1: never render "ONE of  —"; with no SAFE option the no-release wording is used.
        release = ("Release (only then): ONE of " + " or ".join(safe) + f" — {item.get('options_label')}.") if safe else "Release: no verified release available."
    return f"{item.get('trigger') or ''} Candidates: {names}. {release} {item.get('label')} — optional, PRELIMINARY.".strip()


def _insurance_short_text(item) -> str:
    trigger = str(item.get("trigger") or "")
    condition = trigger.split(": add ")[0] if ": add " in trigger else f"ONLY IF your {item.get('position')} starter is ruled out"
    return f"{condition}: {INSURANCE_SHORT_TEXT.format(position=item.get('position'))}"


INSURANCE_SHORT_TEXT = "{position} insurance (conditional; optional, PRELIMINARY) — see Backup option in the Waiver Plan."


def _view_title(championship_week, game):
    if not championship_week:
        return "SEMIFINAL VIEW"
    if game == "CHAMPIONSHIP":
        return "CHAMPIONSHIP VIEW"
    if game == "3RD_PLACE":
        return "3RD-PLACE GAME VIEW"
    return "FINAL-WEEK VIEW"


def _watch_columns(decision, position) -> tuple[list[str], list[str]]:
    """The protect and monitor entries for one position, read from the decision's single watchlist (shared with the Waiver Plan rows)."""
    watch = decision.get("watchlist") or {}
    protect = [f"{item.get('player')} — {_sentence(item.get('reason'))}" for item in watch.get("protect") or []
               if item.get("position") == position and item.get("kind") != "LOCKED"]
    locked = [item.get("player") for item in watch.get("locked") or [] if item.get("position") == position]
    if locked:
        protect.append("Locked (can't be dropped): " + ", ".join(locked))
    monitor = [item.get("text") for item in watch.get("monitor") or [] if item.get("position") == position]
    return protect, monitor


def _sentence(text) -> str:
    return str(text or "").strip().rstrip(".")


def _championship_view(decision, *, kicker, defense, plan, playoffs, week, phase, roster, bracket_game=None) -> dict[str, Any] | None:
    """waiver.championship_view.v1: the Priority Moves, kicker, defense and insurance outputs restated per lineup position. No new decision:
    every row reads the shared decision (FLEX lists facts only, because ranks are positional). Protect and Monitor come from the decision's
    watchlist, the same source as the Waiver Plan rows."""
    if phase != "PLAYOFFS":
        return None
    final = decision.get("final_week")
    final_round = (isinstance(final, int) and final == week) or (playoffs.get("championship_week") is not None and playoffs.get("championship_week") == week)
    title = _view_title(final_round, bracket_game)
    moves = decision.get("moves") or []
    positions = decision.get("positions") or {}
    kickoffs = decision.get("kickoffs") or {}
    insurance = {item["position"]: item for item in _insurance_items(decision)}
    rows = []
    for position in CHAMPIONSHIP_VIEW_POSITIONS:
        if position == "FLEX":
            flex = [player for player in roster or [] if player.get("is_starter") is True and "FLEX" in str(player.get("lineup_slot") or "").upper()]
            facts = [f"{player.get('player')} ({normalize_position(player.get('position'))}) starts at FLEX, kickoff "
                     f"{(kickoffs.get(str(player.get('player_id'))) or {}).get('kickoff_display') or 'NOT VERIFIED — CHECK SLEEPER'}" for player in flex]
            rows.append({"position": "FLEX", "best": "Facts only: " + ("; ".join(facts) if facts else "no FLEX starter is listed") + ".",
                         "backup": "See the RB, WR and TE rows.", "protect": "—", "monitor": "Ranks are positional; the FLEX choice is yours.",
                         "facts_only": True})
            continue
        at = [move for move in moves if move.get("position") == position]
        executable = next((move for move in at if move.get("decision") in ("ADD", "ADD_DROP")), None)
        monitored = [move for move in at if move.get("decision") == "MONITOR"]
        summary = positions.get(position) or {}
        if executable:
            add, drop = (executable.get("add") or {}).get("player"), (executable.get("drop") or {}).get("player")
            best = (f"#{executable.get('priority')} {executable.get('state_label')}: ADD {add}" + (f" · DROP {drop}" if drop else "")
                    + (f" ({executable['confidence']})" if executable.get("confidence") else "") + (f" · {executable.get('urgency')}" if executable.get("urgency") else ""))
        elif monitored:
            move = monitored[0]
            best = f"#{move.get('priority')} {move.get('state_label')}" + (f": {(move.get('add') or {}).get('player')}" if move.get("add") else "")
        elif summary.get("status") == "HOLD":
            best = "None — " + (_sentence(summary.get("reason")) or "no supported upgrade") + "."
        elif summary.get("status") == "NOT_APPLICABLE":
            best = "Not applicable — no starting slot."
        else:
            best = summary.get("reason") or "No supported comparison."
        backup = "None"
        if position in insurance:
            backup = INSURANCE_SHORT_TEXT.format(position=position)
        elif executable and executable.get("fallbacks"):
            first = executable["fallbacks"][0]
            backup = f"Backup claim: {first.get('player')} ({((first.get('claim') or {}).get('state') or 'NOT_EVALUATED').replace('_', ' ')})"
        elif position == "K" and (kicker or {}).get("alternatives"):
            backup = f"Watch: {kicker['alternatives'][0].get('player')} (kicker card; not a move)"
        elif position == "DEF":
            option = next((item for item in (defense or {}).get("options") or [] if item.get("option") == PLAYOFF_DEFENSE_OPTION and item.get("player")), None)
            if option:
                backup = f"{option['player']} — {option.get('action')} (defense card)"
        if position == "DEF":
            held = _defenses_after_moves(decision, roster)
            if held:
                backup = f"{backup}. DEFs on your roster after the Priority Moves: {held}" if backup != "None" else f"DEFs on your roster after the Priority Moves: {held}"
        protect, monitor = _watch_columns(decision, position)
        rows.append({"position": position, "best": best, "backup": backup, "protect": "; ".join(protect) or "—", "monitor": "; ".join(monitor) or "—",
                     "protect_items": protect, "monitor_items": monitor, "facts_only": False})
    note = "Restates the Priority Moves, kicker, defense and insurance outputs; it adds no decision. Ranks are positional, so FLEX lists facts only."
    if final_round and title == "FINAL-WEEK VIEW":
        note += " Your bracket game (championship or 3rd place) is not verified from Sleeper's bracket yet."
    return {"contract_id": CHAMPIONSHIP_VIEW_CONTRACT_ID, "title": title, "week": week, "championship": title == "CHAMPIONSHIP VIEW",
            "final_round": final_round, "bracket_game": bracket_game, "rows": rows, "note": note}


def _defenses_after_moves(decision, roster) -> str:
    """Facts only: the defenses held after the executable Priority Moves (added ones marked), never a ranking."""
    moves = [move for move in decision.get("moves") or [] if move.get("decision") in ("ADD", "ADD_DROP")]
    dropped = {str((move.get("drop") or {}).get("player_id")) for move in moves if move.get("drop")}
    held = [str(player.get("player")) for player in roster or [] if normalize_position(player.get("position")) == "DEF"
            and str(player.get("player_id")) not in dropped]
    held += [f"{(move.get('add') or {}).get('player')} (ADD #{move.get('priority')})" for move in moves if move.get("position") == "DEF"]
    return ", ".join(held)


BRACKET_GAMES = {None: "ALIVE", 1: "CHAMPIONSHIP", 3: "3RD_PLACE"}
BRACKET_FAAB_UNRESOLVED = ("Bracket FAAB not shown: Sleeper's bracket does not yet resolve every team in this round, or a team's remaining "
                           "budget is not reported.")


def _bracket_team(match, key, by_match):
    """A bracket slot's roster: the stored team, else the winner/loser of the match it comes from (only once Sleeper records it)."""
    if match.get(key) is not None:
        return match.get(key)
    source = match.get(f"{key}_from") or {}
    for outcome in ("w", "l"):
        if isinstance(source, Mapping) and source.get(outcome) is not None:
            return (by_match.get(_int(source.get(outcome))) or {}).get(outcome)
    return None


def _bracket_game(bracket, settings, week, owner_id) -> str | None:
    """The owner's game this round from Sleeper's bracket (CHAMPIONSHIP for p=1, 3RD_PLACE for p=3, ALIVE for a title-path game), or None
    when the bracket does not resolve it (never guessed)."""
    start = _int(settings.get("playoff_week_start"))
    if not bracket or not start or settings.get("playoff_round_type") != 0 or _int(week) is None or owner_id is None:
        return None
    current = int(week) - start + 1
    by_match = {_int(match.get("m")): match for match in bracket if isinstance(match, Mapping)}
    for match in bracket:
        if isinstance(match, Mapping) and _int(match.get("r")) == current and match.get("p") in BRACKET_GAMES:
            if owner_id in (_bracket_team(match, "t1", by_match), _bracket_team(match, "t2", by_match)):
                return BRACKET_GAMES[match.get("p")]
    return None


def _bracket_faab(bracket, rosters, standings, settings, week, owner_id=None) -> dict[str, Any] | None:
    """FAAB remaining for the teams in this week's bracket round (title path games, plus the championship and 3rd-place games of the final
    round), only when every value is verified by Sleeper; else an UNRESOLVED disclosure. None when the bracket format is not supported."""
    start, budget = _int(settings.get("playoff_week_start")), _int(settings.get("waiver_budget"))
    if not bracket or not start or settings.get("playoff_round_type") != 0 or budget is None or _int(week) is None:
        return None
    unresolved = {"state": "UNRESOLVED", "rows": [], "game": None, "opponent": None, "text": BRACKET_FAAB_UNRESOLVED}
    current = int(week) - start + 1
    by_match = {_int(match.get("m")): match for match in bracket if isinstance(match, Mapping)}
    matches = [match for match in bracket if isinstance(match, Mapping) and _int(match.get("r")) == current and match.get("p") in BRACKET_GAMES]
    if not matches:
        return unresolved
    names = {row["roster_id"]: row["team"] for row in standings or []}
    by_id = {row.get("roster_id"): row for row in rosters or [] if isinstance(row, Mapping)}
    games, rows = [], []
    for match in matches:
        pair = [_bracket_team(match, key, by_match) for key in ("t1", "t2")]
        if any(team is None for team in pair):
            return unresolved
        game = []
        for team in pair:
            used = _int(((by_id.get(team) or {}).get("settings") or {}).get("waiver_budget_used"))
            if used is None or team not in names:
                return unresolved
            row = {"roster_id": team, "team": names[team], "remaining": budget - used, "game": BRACKET_GAMES[match.get("p")]}
            game.append(row)
            rows.append(row)
        games.append((match.get("p"), game))
    mine = next(((p, game) for p, game in games if any(row["roster_id"] == owner_id for row in game)), None) if owner_id is not None else None
    opponent = next((row for row in mine[1] if row["roster_id"] != owner_id), None) if mine else None
    if all(p is None for p, _ in games):
        text = "FAAB remaining for teams alive in the bracket (Sleeper): " + ", ".join(f"{row['team']} ${row['remaining']}" for row in rows) + "."
    else:
        labels = {1: "Championship", 3: "3rd place", None: "Playoff game"}
        text = "FAAB remaining (Sleeper): " + "; ".join(f"{labels[p]} — " + " vs ".join(f"{row['team']} ${row['remaining']}" for row in game)
                                                         for p, game in games) + "."
    game = BRACKET_GAMES[mine[0]] if mine else None
    return {"state": "VERIFIED", "rows": rows, "text": text, "game": game, "opponent": opponent,
            "opponent_text": (f"Your {'championship' if game == 'CHAMPIONSHIP' else '3rd-place game' if game == '3RD_PLACE' else 'playoff'} opponent "
                              f"{opponent['team']} has ${opponent['remaining']} FAAB remaining (Sleeper).") if opponent else None}


def build_playoff_push(*, decision: Mapping[str, Any] | None, league: Mapping[str, Any] | None, users: Sequence[Mapping[str, Any]] | None,
                       rosters: Sequence[Mapping[str, Any]] | None, matchups: Sequence[Mapping[str, Any]] | None, bracket: Sequence[Mapping[str, Any]] | None,
                       season: Any, week: Any, schedule_rows: Sequence[Mapping[str, Any]] | None, roster: Sequence[Mapping[str, Any]] | None,
                       candidates: Sequence[Mapping[str, Any]] | None, roles: Mapping[str, Any] | None, catalog: Mapping[str, Any] | None,
                       market: Mapping[str, Any] | None, rankings: Mapping[str, Any] | None,
                       transaction_history: Mapping[str, Any] | None = None, defense_evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return waiver.playoff_push.v1. roster is the decision engine's normalized roster; candidates are push_candidate_facts rows, and only those
    the decision itself verified as available (its rest-of-season candidate set) are shown. transaction_history is the stored league history the
    market evidence reads; it only describes past waiver runs. defense_evidence is the stored observed team-statistics read
    (waiver.defense_matchup_evidence.v1); it is informational and never changes an option, a protection, or an order."""
    decision = dict(decision or {})
    base = {"contract_id": CONTRACT_ID, "decision_effect": "INFORMATIONAL_RESTATEMENT", "submits_transactions": False, "season": season, "week": week}
    if decision.get("verdict", {}).get("state") == "BLOCKED":
        # Contradictory or unverified ownership, identity, or roster evidence: nothing below may suggest an action.
        return {**base, "state": "BLOCKED", "action": BLOCKED, "blockers": list(decision.get("blockers") or []),
                "reason": "Withheld: the waiver decision is blocked by a hard safety check (" + (", ".join(decision.get("blockers") or []) or "unverified evidence") + ")."}
    if not decision or _int(week) is None:
        return {**base, "state": "UNAVAILABLE", "action": NO_RECOMMENDATION, "reason": "The current NFL week or waiver decision is unavailable."}
    settings = dict((league or {}).get("settings") or {})
    owner_id = owner_roster_id(users, rosters)
    standings = _standings(users, rosters)
    me = next((row for row in standings or [] if row["roster_id"] == owner_id), None) if owner_id is not None else None
    playoffs = _bracket(bracket, owner_id, settings, week)
    start = playoffs["playoff_week_start"]
    # Only the fantasy weeks still ahead: past rounds and weeks after the league's final (championship) week are excluded.
    last = playoffs.get("championship_week")
    playoff_weeks = sorted(int(value) for value in playoffs["round_weeks"].values() if int(value) >= int(week) and (last is None or int(value) <= int(last)))
    if start and week == start - 1:
        phase, title = "FINAL_REGULAR_SEASON_WEEK", f"PLAYOFF PUSH: WEEK {week}"
    elif start and week >= start:
        phase, title = "PLAYOFFS", f"PLAYOFFS: WEEK {week}"
    else:
        phase, title = "REGULAR_SEASON", f"WEEK {week}"
    race = []
    if me and standings:
        race = [dict(row, you=row["roster_id"] == owner_id) for row in standings if row["wins"] >= me["wins"] - 1]
    evidence = decision.get("evidence") or {}
    ros = decision.get("rest_of_season") or {}
    readiness = [
        {"label": f"Week {week} consensus ranks", "state": "AVAILABLE" if evidence.get("this_week_state") == "AVAILABLE" else
         ("NOT YET PUBLISHED" if evidence.get("this_week_blocker") == CURRENT_WEEK_NOT_YET_PUBLISHED else "UNAVAILABLE"),
         "text": evidence.get("this_week_reason")},
        {"label": "Rest-of-season consensus", "state": ros.get("state") or "UNAVAILABLE", "text": ros.get("reason")},
        {"label": "League ownership", "state": "VERIFIED" if not decision.get("blockers") else "BLOCKED",
         "text": (f"All {len(rosters or [])} league rosters were checked; rostered players are never shown as available."
                  if not decision.get("blockers") else "Ownership could not be verified: " + ", ".join(decision.get("blockers") or []) + ".")},
    ]
    owner_ids = {str(pid) for row in rosters or [] if isinstance(row, Mapping) and row.get("roster_id") == owner_id for pid in row.get("players") or []}
    verified = (decision.get("ros_value") or {}).get("candidates") or {}
    facts = [dict(item) for item in candidates or [] if isinstance(item, Mapping) and str(item.get("player_id") or "") in verified]
    schedule = _schedule(schedule_rows)
    ctx = _Context(decision=decision, rankings=rankings, roles=roles, schedule=schedule, season=season, week=week, playoff_weeks=playoff_weeks, market=market,
                   facts=facts)
    roster = [dict(player) for player in roster or [] if isinstance(player, Mapping)]
    risks = [f"{item['player']} ({item['position']}, {item['team']}) is {str(item['health_state']).title()}"
             + (f"; {', '.join(backup['player'] for backup in item['backups'])} is your verified bench cover." if item.get("backups") else "; no healthy bench cover is verified.")
             for item in decision.get("health_watch") or []]
    risks += [note.get("note") for note in decision.get("lineup_notes") or [] if note.get("note")]
    risks += [f"Priority Move #{move.get('priority')}: {move.get('state_label')} at {move.get('slot') or move.get('position')} — {move.get('why') or move.get('monitor_detail') or ''}".rstrip(" —")
              for move in decision.get("moves") or [] if move.get("kind") == "MUST_FILL"]
    verdict = decision.get("verdict") or {}
    executable = [move for move in decision.get("moves") or [] if move.get("decision") in ("ADD", "ADD_DROP")]
    if executable:
        move = executable[0]
        now = f"Priority Move #{move.get('priority')}: ADD {(move.get('add') or {}).get('player')}" + (
            f" · DROP {(move.get('drop') or {}).get('player')}" if move.get("drop") else " (open roster spot)") + "."
    elif evidence.get("this_week_blocker") == CURRENT_WEEK_NOT_YET_PUBLISHED and verdict.get("state") == "INSUFFICIENT_EVIDENCE":
        now = (f"No waiver claim is supported yet: Week {week} consensus ranks are not published, and rest-of-season evidence supports no move "
               "on its own. The ranks are picked up automatically every six hours, or press Refresh Waiver Intelligence to check now.")
    else:
        now = f"{verdict.get('headline') or 'No supported move'}: {verdict.get('detail') or ''}".rstrip(": ")
    faab = decision.get("faab") or {}
    running_backs = _running_backs(ctx, roster, facts, catalog, owner_ids)
    best_additional_player = _best_additional_player(ctx)
    kicker = _kicker(ctx, roster, (league or {}).get("scoring_settings"))
    defense = _defense(ctx, roster, playoffs=playoffs, schedule_rows=schedule_rows, catalog=catalog, evidence=defense_evidence)
    defense["scoring"] = _scoring_rows((league or {}).get("scoring_settings"), DEFENSE_SCORING_FIELDS, "DEF")
    plan = _roster_plan(decision, roster, schedule, playoff_weeks)
    opponent = _opponent(matchups, owner_id, standings)
    faab_view = {"state": faab.get("state"), "remaining": faab.get("remaining"), "budget": faab.get("budget"), "value_bid": VALUE_BID_UNAVAILABLE,
                 "text": "Bids are your call: league history is descriptive and no value-based or winning-bid estimate exists.",
                 "league_median_remaining": (((market or {}).get("budget_context") or {}).get("distribution") or {}).get("median_remaining"),
                 "lines": [line for line in (running_backs["market"], defense["market"]) if line]}
    bracket_faab = _bracket_faab(bracket, rosters, standings, settings, week, owner_id) if phase == "PLAYOFFS" else None
    if bracket_faab and bracket_faab["state"] == "VERIFIED":
        faab_view["bracket"] = bracket_faab
    elif bracket_faab:
        faab_view["bracket_disclosure"] = bracket_faab["text"]
    insurance_items = _insurance_items(decision)
    if insurance_items and any(item.get("options") for item in insurance_items) and _spare_releases(decision):
        plan["alternatives_note"] = ("Insurance and the extra-defense card draw on the same releasable players: alternatives, not cumulative.")
    center = _action_center(decision=decision, week=week, phase=phase, playoffs=playoffs, opponent=opponent, me=me, running_backs=running_backs,
                            defense=defense, plan=plan, faab=faab_view, deadline=waiver_deadline(transaction_history), now=now)
    championship_view = _championship_view(decision, kicker=kicker, defense=defense, plan=plan, playoffs=playoffs, week=week, phase=phase, roster=roster,
                                           bracket_game=_bracket_game(bracket, settings, week, owner_id) if phase == "PLAYOFFS" else None)
    return {
        **base, "state": "AVAILABLE", "phase": phase, "title": title,
        "subtitle": "Final regular-season week" if phase == "FINAL_REGULAR_SEASON_WEEK" else None,
        "record": me, "opponent": opponent, "playoffs": playoffs, "race": race,
        "race_rule": "Sorted by record, then points for.",
        "now": now, "risks": risks or ["No starter is on a bye or carries an injury designation this week."], "readiness": readiness,
        "running_backs": running_backs, "best_additional_player": best_additional_player, "kicker": kicker,
        "defense": defense, "plan": plan, "faab": faab_view, "playoff_weeks": playoff_weeks,
        "action_center": center, "championship_view": championship_view,
    }


def _action_center(*, decision, week, phase, playoffs, opponent, me, running_backs, defense, plan, faab, deadline, now) -> dict[str, Any]:
    """PRE-WAIVER ACTION CENTER: one ordered answer to "what should I do before waivers process?", restated from the decision and the push.

    Fresh current-week ranks switch it to the authoritative Priority Moves on the next page view: preliminary items are dropped, never promoted.
    """
    evidence = decision.get("evidence") or {}
    ranks_ready = evidence.get("this_week_state") == "AVAILABLE"
    waiting = evidence.get("this_week_blocker") == CURRENT_WEEK_NOT_YET_PUBLISHED
    moves = decision.get("moves") or []
    executable = [move for move in moves if move.get("decision") in ("ADD", "ADD_DROP")]
    monitored = [move for move in moves if move.get("decision") == "MONITOR"]
    add_playoff = next((option for option in defense.get("options") or [] if option["option"] == PLAYOFF_DEFENSE_OPTION), None)
    watch = decision.get("health_watch") or []
    if executable:
        top = {"action": _move_action(executable[0]), "text": now}
    elif add_playoff and add_playoff["action"] == PRELIMINARY:
        current = (defense.get("current") or {}).get("player")
        top = {"action": PRELIMINARY,
               "text": (f"Decide on {add_playoff['player']} before waivers process — the strongest supported playoff defense. Not executable yet: "
                        f"{add_playoff['blocker']}. Claiming it now means releasing {current} without the Week {week} check; waiting risks another "
                        "team's claim. No other roster move is supported.")}
    elif monitored:
        move = monitored[0]
        top = {"action": MONITOR, "text": f"Priority Move #{move.get('priority')} is monitored: {move.get('monitor_detail') or move.get('why') or move.get('state_label')}"}
    elif watch:
        item = watch[0]
        cover = (f"{item['backups'][0]['player']} is your verified cover" if item.get("backups") else "no healthy bench cover is verified")
        top = {"action": MONITOR, "text": f"Watch {item['player']} ({str(item['health_state']).title()}) before kickoff; {cover}. No waiver move is supported yet."}
    else:
        top = {"action": NO_RECOMMENDATION, "text": now}
    # waiver.depth_insurance.provisional.v1: optional insurance tops the center only when nothing else does; otherwise it is a secondary item.
    # UX B1: the full trigger-first text only when insurance is the top item; as a secondary item it is a short conditional pointer.
    items = _insurance_items(decision)
    insurance = [{"action": OPTIONAL_MOVE, "text": _insurance_short_text(item)} for item in items]
    if insurance and top["action"] == NO_RECOMMENDATION:
        top = {"action": OPTIONAL_MOVE, "text": _insurance_text(items[0])}
        insurance = insurance[1:]
    current = (defense.get("current") or {}).get("player")
    if ranks_ready:
        changes = [f"Week {week} consensus ranks are published: the Priority Moves are authoritative, and no preliminary item is shown.",
                   "Rest-of-season conclusions (playoff depth, protections, safe drops) are unchanged by this week's ranks."]
    else:
        changes = [f"Week {week} comparisons: whether any available RB or defense ranks ahead of your starters this week. Until then every Week {week} option "
                   "reads NO RECOMMENDATION.",
                   *([f"{current} can be released only when Week {week} ranks show a replacement ahead this week (and clearly ahead for the rest of the "
                      "season); the Priority Moves then show the ADD + DROP on their own."] if current else []),
                   "Preliminary items are removed and replaced by the authoritative Priority Moves; nothing is promoted or submitted automatically.",
                   "Rest-of-season conclusions (playoff depth, protections, safe drops) stay as they are.",
                   "The ranking refresh runs every six hours; press Refresh Waiver Intelligence to check sooner."]
    limits = [f"Waiver deadline: {deadline['label']}."]
    if not ranks_ready:
        limits.append(f"Week {week} consensus ranks are not published yet." if waiting else f"Week {week} consensus ranks are unavailable.")
    stats_limit = (defense.get("matchup") or {}).get("limitation") if (defense.get("matchup") or {}).get("state") not in (None, "UNAVAILABLE") else DEFENSE_STATS_MISSING
    limits += [stats_limit, "Role duration is unverified; depth charts and observed roles are screening evidence only.",
               "Sleeper's public API does not say whether a player is on waivers or a free agent.",
               "No value-based or winning FAAB bid exists; league history is descriptive."]
    if playoffs.get("state") != "AVAILABLE":
        limits.append("Sleeper's playoff bracket is unavailable, so the first-round bye is not shown.")
    if playoffs.get("position") == "BYE" and phase == "FINAL_REGULAR_SEASON_WEEK":
        objective = f"Win Week {week} to protect your first-round bye (Sleeper's provisional bracket)."
    elif phase == "FINAL_REGULAR_SEASON_WEEK":
        objective = f"Win Week {week}, the final regular-season week."
    else:
        objective = f"Win Week {week}."
    facts = [text for text in ((f"Record {me['record']}" if me else None), (f"vs {opponent['text']}" if opponent.get("state") == "AVAILABLE" else None)) if text]
    # A drop an executable Priority Move already takes is listed as that move's release, never as a further spare release.
    move_drops = {str((move.get("drop") or {}).get("player_id")): move.get("priority") for move in decision.get("moves") or []
                  if move.get("decision") in ("ADD", "ADD_DROP") and move.get("drop")}
    releasable = [{**entry, "label": f"Released by Priority Move #{move_drops[str(entry.get('player_id'))]}"}
                  if str(entry.get("player_id")) in move_drops else entry for entry in _releasable(decision)]
    return {
        "title": "PRE-WAIVER ACTION CENTER", "transition": "RANKINGS_AVAILABLE" if ranks_ready else "WAITING_FOR_RANKINGS" if waiting else "RANKINGS_UNAVAILABLE",
        "objective": {"text": objective, "facts": facts}, "deadline": deadline, "top": top,
        "safe_drop": {"label": "SAFE DROP VERIFIED" if releasable else NO_SAFE_DROP, "players": [{"player": entry.get("player"), "position": entry.get("position"),
                                                                                                    "label": entry.get("label")} for entry in releasable],
                      "protect": plan.get("protect") or [], "text": plan.get("flexibility")},
        "faab": faab, "changes": changes, "limitations": limits, "states": list(ACTION_STATES), "secondary": insurance,
    }
