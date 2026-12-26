"""my_team.def_recommendation.v1: the PRELIMINARY, experimental START/SIT rule for the My Team DEF slot.

``recommend_defense`` compares the current DEF starter with every other defense on the user's own roster. Evidence is grouped into three
equal-vote families so correlated evidence is counted once: FORECAST (league-scored weekly projection + this week's expert consensus rank,
counted together), RECENT_TREND (each defense's own last games, nflverse team statistics) and MATCHUP (this week's opponent offense; each
statistic's season and recent windows collapse to one lean). Nothing is weighted, scored, or converted to a probability.

``services.lineup_decision_intelligence.build_lineup_decision(..., defense_evidence=...)`` applies the result as the slot's actual decision only
for the single DEF-only slot that the engine kept without a supported basis, so this rule CAN change the recommended lineup. Hard gates fail
closed to no recommendation; missing, stale, or unreadable evidence makes a family sit out (fewer than 2 families compared = LIMITED, keep).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from services.game_lock import utc_datetime
from services.lineup_projection import compare_projections
from services.team_codes import canonical_team
from services.team_defense_evidence import (
    ATTRIBUTION,
    NOT_A_PROJECTION,
    POINTS_ALLOWED_MISSING,
    RECENT_GAMES,
    SOURCE_LABEL,
    compare_week,
    schedule_games,
    team_profile,
)

PAST_RESULTS = "Past results do not guarantee future results."
PROJECTION_NOT_OBSERVED = "Projection, not an observed result."
EXPERT_NOT_POINTS = "Expert ordering, not points."

def _position(value: Any) -> str:
    return str(value or "").upper().replace("DST", "DEF")


def _value(measure: Mapping[str, Any]) -> str:
    return measure.get("text") or "unavailable"


def _indicator_text(item: Mapping[str, Any], names: Mapping[str, str]) -> str:
    current, alternative = item["current"], item["alternative"]
    if item["side"] == "opponent":
        body = (f"{names['CURRENT']} faces {current['team']} {_value(current)} vs {names['ALTERNATIVE']} faces {alternative['team']} {_value(alternative)}")
    else:
        body = f"{names['CURRENT']} {_value(current)} vs {names['ALTERNATIVE']} {_value(alternative)}"
    favored = {"CURRENT": f"favors {names['CURRENT']}", "ALTERNATIVE": f"favors {names['ALTERNATIVE']}", "EVEN": "even",
               "UNAVAILABLE": "not compared (unavailable)"}[item["favors"]]
    return f"{item['label']}: {body} — {favored}"


def _join(words: Sequence[str]) -> str:
    words = list(words)
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


RECOMMENDATION_CONTRACT_ID = "my_team.def_recommendation.v1"
PROJECTION_THRESHOLD_ID = "jerrygm.def_recommendation.provisional.v1"
PROJECTION_MAX_AGE_HOURS = 72
FAMILY_ORDER = ("FORECAST", "RECENT_TREND", "MATCHUP")
FAMILY_TITLES = {"FORECAST": "Forecast (weekly projection + expert consensus, counted once)",
                 "RECENT_TREND": f"Recent trend (each defense's own last {RECENT_GAMES} games)",
                 "MATCHUP": "Opponent matchup (this week's opponent offense)"}
FAMILY_NAMES = {"FORECAST": "forecast", "RECENT_TREND": "recent trend", "MATCHUP": "opponent matchup"}
VOTE_RULE = ("PRELIMINARY experimental rule: three evidence families each cast at most one equal vote — the forecast (weekly projection and expert "
             "consensus together, because both are forecasts built from overlapping information), each defense's recent trend, and this week's "
             "opponent matchup. Observed families count per statistic (a statistic's season and recent windows count once). A change needs at least "
             "two families compared (voting, split, or even), at least two families actually voting, and strictly more votes for the alternative; "
             "otherwise the current starter is kept. With several rostered alternatives, each is evaluated against the starter; the largest vote "
             "margin among qualifying alternatives wins, two tied finalists go head-to-head under the same rule, and any other tie keeps the starter.")
EXPERIMENTAL_LIMITATION = ("Experimental equal-vote rule, not a validated prediction model; no confidence percentage, score, probability, or weight "
                           "is produced.")
PROJECTION_THRESHOLD_TEXT = (f"Provisional projection freshness threshold {PROJECTION_THRESHOLD_ID}: the provider's generated_at must be at most "
                             f"{PROJECTION_MAX_AGE_HOURS} hours old, not in the future, from this season and week, shared by both defenses, and "
                             "before kickoff; otherwise the projection sits out. It applies only to this DEF recommendation.")
SIDES = ("CURRENT", "ALTERNATIVE")


def _other(side: str) -> str:
    return "ALTERNATIVE" if side == "CURRENT" else "CURRENT"


def _view_team(view: Mapping[str, Any]) -> str | None:
    return canonical_team(view.get("nfl_team")) or canonical_team((view.get("lock") or {}).get("team")) or canonical_team(view.get("player_id"))


def _defense(view: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if view is None:
        return None
    lock = view.get("lock") or {}
    return {"player": view.get("player"), "player_id": view.get("player_id"), "team": _view_team(view), "position": _position(view.get("position")),
            "opponent": lock.get("opponent") or view.get("opponent"), "kickoff_utc": lock.get("kickoff_utc"), "lock_state": lock.get("state"),
            "availability": view.get("availability"), "health": (view.get("health") or {}).get("label")}


def _same(left: Any, right: Any) -> bool:
    try:
        return int(left) == int(right)
    except (TypeError, ValueError):
        return False


def _projection_input(comparison: Mapping[str, Any], views: Mapping[str, Mapping[str, Any]], names: Mapping[str, str], *,
                      season: Any, week: Any, now: datetime, noun: str = "defenses") -> dict[str, Any]:
    """The weekly projection's lean, or why it sits out; it never blocks the recommendation by itself."""
    projections = {side: (views[side].get("projection") or {}) for side in SIDES}
    texts = {side: (comparison.get(side.lower()) or {}).get("projection_text") or "Unavailable" for side in SIDES}
    shown = f"{names['CURRENT']} {texts['CURRENT']} vs {names['ALTERNATIVE']} {texts['ALTERNATIVE']} league points"
    generated = utc_datetime(projections["CURRENT"].get("generated_at"))
    base = {"key": "WEEKLY_PROJECTION", "kind": "PROJECTION", "note": PROJECTION_NOT_OBSERVED, "threshold_id": PROJECTION_THRESHOLD_ID,
            "max_age_hours": PROJECTION_MAX_AGE_HOURS, "current": texts["CURRENT"], "alternative": texts["ALTERNATIVE"],
            "projection_delta": comparison.get("projection_delta"), "delta_range": comparison.get("delta_range"),
            "generated_at": generated.isoformat() if generated else projections["CURRENT"].get("generated_at"),
            "age_hours": round((now - generated).total_seconds() / 3600, 1) if generated else None,
            "age_seconds": int((now - generated).total_seconds()) if generated else None, "comparison_state": comparison.get("state")}

    def sit_out(state: str, code: str, reason: str) -> dict[str, Any]:
        return {**base, "state": state, "usable": False, "leans": "NONE", "blocker": code, "reason": f"{reason} The projection sits out; a missing projection is never zero."}

    blockers = list(comparison.get("blockers") or [])
    if comparison.get("state") == "INSUFFICIENT_EVIDENCE" and "LEAGUE_SCORING_PARTIAL" not in blockers:
        return sit_out("UNAVAILABLE", blockers[0] if blockers else "PROJECTION_UNAVAILABLE", " ".join(comparison.get("reasons") or []) or "No usable projection.")
    for side in SIDES:
        if not (_same(projections[side].get("season"), season) and _same(projections[side].get("week"), week)):
            return sit_out("STALE", "PROJECTION_WRONG_WEEK", f"{names[side]}'s projection is not for season {season} week {week}.")
    if generated is None:
        return sit_out("STALE", "PROJECTION_TIMESTAMP_INVALID", "The provider's generated_at timestamp is missing or invalid.")
    if generated > now:
        return sit_out("STALE", "PROJECTION_TIMESTAMP_FUTURE", "The provider's generated_at timestamp is in the future.")
    if now - generated > timedelta(hours=PROJECTION_MAX_AGE_HOURS):
        seconds = int((now - generated).total_seconds())
        age = f"{seconds // 3600} h {seconds % 3600 // 60:02d} min {seconds % 60:02d} s"
        return sit_out("STALE", "PROJECTION_STALE", f"The projection is {age} old, more than the provisional {PROJECTION_MAX_AGE_HOURS}-hour limit "
                                                    f"({PROJECTION_THRESHOLD_ID}).")
    for side in SIDES:
        kickoff = utc_datetime((views[side].get("lock") or {}).get("kickoff_utc"))
        if kickoff is None:
            return sit_out("STALE", "KICKOFF_UNVERIFIED", f"{names[side]}'s kickoff is unverified, so the projection's timing cannot be checked.")
        if generated >= kickoff:
            return sit_out("STALE", "PROJECTION_GENERATED_AFTER_KICKOFF", f"The projection was generated at or after {names[side]}'s kickoff.")
    if "LEAGUE_SCORING_PARTIAL" in blockers:
        range_text = ""
        if base["delta_range"]:
            range_text = f" (difference range {base['delta_range']['low']:+.2f} to {base['delta_range']['high']:+.2f})"
        return {**base, "state": "OVERLAPPING", "usable": True, "leans": "NONE", "blocker": None,
                "reason": f"{shown}: ranges overlap{range_text}, so the projection does not order these {noun}. {PROJECTION_NOT_OBSERVED}"}
    preferred = comparison.get("preferred")
    if preferred in SIDES:
        delta = comparison.get("projection_delta")
        if isinstance(delta, (int, float)):
            edge = f"by {abs(delta):.2f} points"
        else:
            low, high = (base["delta_range"] or {}).get("low"), (base["delta_range"] or {}).get("high")
            edge = (f"in every reproducible scoring case (difference range {low:+.2f} to {high:+.2f})" if low is not None else "in every reproducible scoring case")
        return {**base, "state": "ORDERED", "usable": True, "leans": preferred, "blocker": None,
                "reason": f"{names[preferred]} projects more league points {edge}: {shown}. {PROJECTION_NOT_OBSERVED}"}
    if preferred == "TIE":
        return {**base, "state": "TIE", "usable": True, "leans": "NONE", "blocker": None, "reason": f"{shown}: the projections tie. {PROJECTION_NOT_OBSERVED}"}
    return sit_out("UNAVAILABLE", "PROJECTION_UNAVAILABLE", " ".join(comparison.get("reasons") or []) or "No usable projection.")


def _expert_input(views: Mapping[str, Mapping[str, Any]], names: Mapping[str, str], *, label_prefix: str = "DEF") -> dict[str, Any]:
    ranks = {side: ((views[side].get("consensus_rank") or {})) for side in SIDES}
    base = {"key": "EXPERT_CONSENSUS", "kind": "EXPERT_RANK", "note": EXPERT_NOT_POINTS,
            "current": ranks["CURRENT"].get("label"), "alternative": ranks["ALTERNATIVE"].get("label"), "rank_gap": None}
    missing = [side for side in SIDES if ranks[side].get("state") != "AVAILABLE" or not isinstance(ranks[side].get("ecr"), (int, float))]
    if missing:
        detail = "; ".join(f"{names[side]}: {ranks[side].get('reason') or 'no current-week consensus rank'}" for side in missing)
        return {**base, "state": "UNAVAILABLE", "usable": False, "leans": "NONE", "reason": f"This week's consensus rank is unavailable ({detail}); expert consensus sits out."}
    values = {side: ranks[side]["ecr"] for side in SIDES}
    labels = {side: ranks[side].get("label") or f"{label_prefix} {values[side]:g}" for side in SIDES}
    shown = f"{names['CURRENT']} {labels['CURRENT']} vs {names['ALTERNATIVE']} {labels['ALTERNATIVE']} this week"
    gap = round(abs(values["CURRENT"] - values["ALTERNATIVE"]), 2)
    base.update(current=labels["CURRENT"], alternative=labels["ALTERNATIVE"], rank_gap=gap)
    if gap < 1e-9:
        return {**base, "state": "EVEN", "usable": True, "leans": "NONE", "reason": f"{shown}: same consensus rank. {EXPERT_NOT_POINTS}"}
    leans = "CURRENT" if values["CURRENT"] < values["ALTERNATIVE"] else "ALTERNATIVE"
    return {**base, "state": "ORDERED", "usable": True, "leans": leans,
            "reason": f"Experts rank {names[leans]} higher: {shown} ({gap:g} spots apart; lower is better). {EXPERT_NOT_POINTS}"}


def _family(key: str, *, state: str, vote: str | None, reason: str, titles: Mapping[str, str] | None = None, **extra) -> dict[str, Any]:
    return {"key": key, "title": (titles or FAMILY_TITLES)[key], "state": state, "vote": vote, "available": state != "SAT_OUT", "reason": reason,
            "favoring": {"CURRENT": [], "ALTERNATIVE": []}, **extra}


def _forecast_family(projection: Mapping[str, Any], expert: Mapping[str, Any], names: Mapping[str, str], *, noun: str = "defenses") -> dict[str, Any]:
    p, e = projection["leans"], expert["leans"]
    inputs = {"projection": projection, "expert_consensus": expert}
    if p in SIDES and e in SIDES and p != e:
        family = _family("FORECAST", state="SPLIT", vote=None, inputs=inputs,
                         reason=f"The projection favors {names[p]} but experts rank {names[e]} higher, so the forecast family does not vote.")
    elif p in SIDES:
        tail = " and expert consensus agrees" if e == p else f"; expert consensus {'is even' if expert['state'] == 'EVEN' else 'sits out'}"
        family = _family("FORECAST", state="VOTE", vote=p, inputs=inputs, reason=f"The projection favors {names[p]}{tail}.")
    elif e in SIDES:
        why = {"OVERLAPPING": "the projection ranges overlap", "TIE": "the projections tie"}.get(projection["state"], "the projection sits out")
        family = _family("FORECAST", state="VOTE", vote=e, inputs=inputs, reason=f"Experts rank {names[e]} higher; {why}.")
    elif projection["usable"] or expert["usable"]:
        family = _family("FORECAST", state="NO_ORDER", vote=None, inputs=inputs,
                         reason=f"Compared and even: neither the projection nor expert consensus orders these {noun}, so the forecast family does not vote.")
    else:
        family = _family("FORECAST", state="SAT_OUT", vote=None, inputs=inputs,
                         reason="Neither a usable projection nor a consensus rank is available, so the forecast family sits out.")
    for item in (projection, expert):
        if item["leans"] in SIDES:
            family["favoring"][item["leans"]].append(item["reason"])
    return family


def _measure_view(measure: Mapping[str, Any]) -> dict[str, Any]:
    return {key: measure.get(key) for key in ("team", "value", "games", "unavailable", "weeks", "text")}


def _small_sample(item: Mapping[str, Any], names: Mapping[str, str]) -> list[str]:
    notes = []
    for side in SIDES:
        measure = item[side.lower()]
        subject = measure.get("team") if item["side"] == "opponent" else names[side]
        if item["window"] == "recent" and (measure.get("games") or 0) < RECENT_GAMES:
            notes.append(f"{subject}: {item['label']} uses {measure.get('games') or 0} game(s), fewer than {RECENT_GAMES}.")
        if measure.get("unavailable"):
            notes.append(f"{subject}: {item['label']} is missing {measure['unavailable']} game(s).")
    return notes


def _stat_family(key: str, indicators: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> dict[str, Any]:
    """One vote at most: windows of the same statistic collapse to one stat lean, then stats are counted (never weighted)."""
    stats = []
    for stat in dict.fromkeys(item["key"] for item in indicators):
        items = [item for item in indicators if item["key"] == stat]
        sides = {item["favors"] for item in items} - {"UNAVAILABLE", "EVEN"}
        compared = any(item["favors"] != "UNAVAILABLE" for item in items)
        lean = next(iter(sides)) if len(sides) == 1 else "SPLIT" if len(sides) == 2 else "EVEN" if compared else "UNAVAILABLE"
        rows = [{"label": item["label"], "window": item["window"], "side": item["side"], "favors": item["favors"],
                 "current": _measure_view(item["current"]), "alternative": _measure_view(item["alternative"])} for item in items]
        texts = [_indicator_text(item, names) for item in items]
        stats.append({"stat": stat, "lean": lean, "indicators": rows, "text": "; ".join(texts),
                      "small_sample": [note for item in items for note in _small_sample(item, names)]})
    tally = {state: sum(1 for stat in stats if stat["lean"] == state) for state in ("CURRENT", "ALTERNATIVE", "SPLIT", "EVEN", "UNAVAILABLE")}
    tally_text = (f"statistics favoring {names['CURRENT']}: {tally['CURRENT']}, favoring {names['ALTERNATIVE']}: {tally['ALTERNATIVE']}, "
                  f"split between windows: {tally['SPLIT']}, even: {tally['EVEN']}, unavailable: {tally['UNAVAILABLE']}")
    extra = {"stats": stats, "stat_tally": tally, "method": "Each statistic counts once (its season and recent windows collapse to one lean); nothing is weighted."}
    if not stats or tally["CURRENT"] + tally["ALTERNATIVE"] + tally["SPLIT"] + tally["EVEN"] == 0:
        family = _family(key, state="SAT_OUT", vote=None, reason="No statistic has observations for both sides, so this family sits out.", **extra)
    elif tally["CURRENT"] != tally["ALTERNATIVE"]:
        vote = "CURRENT" if tally["CURRENT"] > tally["ALTERNATIVE"] else "ALTERNATIVE"
        family = _family(key, state="VOTE", vote=vote, reason=f"Favors {names[vote]} ({tally_text}).", **extra)
    elif tally["CURRENT"] or tally["SPLIT"]:
        family = _family(key, state="SPLIT", vote=None, reason=f"Split, no vote ({tally_text}).", **extra)
    else:
        family = _family(key, state="NO_ORDER", vote=None, reason=f"Compared and even: every compared statistic is even, so this family does not vote ({tally_text}).", **extra)
    for stat in stats:
        if stat["lean"] in SIDES:
            family["favoring"][stat["lean"]].append(stat["text"])
        elif stat["lean"] == "SPLIT":
            for side in SIDES:
                family["favoring"][side].extend(_indicator_text(item, names) for item in indicators if item["key"] == stat["stat"] and item["favors"] == side)
    family["small_sample"] = [note for stat in stats for note in stat["small_sample"]]
    return family


def _observed_families(defense_evidence: Mapping[str, Any] | None, schedule_rows, *, week: Any, teams: Mapping[str, str | None],
                       names: Mapping[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    evidence = defense_evidence if isinstance(defense_evidence, Mapping) else None
    currency = (evidence or {}).get("currency") or "UNAVAILABLE"
    context = {"currency": currency, "opponents": {"current": None, "alternative": None}}
    if evidence is None or currency != "CURRENT":
        reason = (evidence or {}).get("reason") or "Observed team statistics were not read."
        return [_family(key, state="SAT_OUT", vote=None, reason=f"{reason} Observed evidence is not current, so this family sits out.",
                        evidence_state=currency, blocker=(evidence or {}).get("blocker")) for key in ("RECENT_TREND", "MATCHUP")], context
    if not all(teams.values()):
        return [_family(key, state="SAT_OUT", vote=None, reason="A defense's NFL team code is unresolved, so observed results sit out.")
                for key in ("RECENT_TREND", "MATCHUP")], context
    games = schedule_games(schedule_rows)
    try:
        week_number = int(week)
    except (TypeError, ValueError):
        week_number = None
    current_game = games.get((week_number, teams["CURRENT"])) if week_number else None
    alternative_game = games.get((week_number, teams["ALTERNATIVE"])) if week_number else None
    context["opponents"] = {"current": (current_game or {}).get("opponent"), "alternative": (alternative_game or {}).get("opponent")}
    rows = evidence.get("rows") or []
    involved = {teams["CURRENT"], teams["ALTERNATIVE"], *((game or {}).get("opponent") for game in (current_game, alternative_game))} - {None}
    profiles = {team: team_profile(rows, team) for team in involved}
    comparison = compare_week(profiles, current=teams["CURRENT"], alternative=teams["ALTERNATIVE"], current_game=current_game, alternative_game=alternative_game)
    indicators = comparison.get("indicators") or []
    if not indicators:
        reason = comparison.get("reason") or "No observed indicators."
        return [_family(key, state="SAT_OUT", vote=None, reason=f"{reason} This family sits out.") for key in ("RECENT_TREND", "MATCHUP")], context
    recent = [item for item in indicators if item["side"] == "defense" and item["window"] == "recent"]
    opponent = [item for item in indicators if item["side"] == "opponent"]
    return [_stat_family("RECENT_TREND", recent, names), _stat_family("MATCHUP", opponent, names)], context



def _recommendation_base(state: str, reason: str, *, current=None, alternative=None, blocker: str | None = None) -> dict[str, Any]:
    return {
        "contract_id": RECOMMENDATION_CONTRACT_ID, "state": state, "evidence_level": "PRELIMINARY", "label": "PRELIMINARY, experimental rule",
        "action": "NONE", "headline": None, "why": reason, "reason": reason, "blocker": blocker,
        "current": _defense(current), "alternative": _defense(alternative), "recommended": None, "other": None,
        "votes": {"CURRENT": 0, "ALTERNATIVE": 0}, "families_compared": 0, "families_voting": 0, "families": [], "supporting": [], "against": [],
        "uncertainty": [], "alternatives_evaluated": [], "alternatives_gated": [], "selection": None,
        "rule": VOTE_RULE, "projection_threshold": {"id": PROJECTION_THRESHOLD_ID, "max_age_hours": PROJECTION_MAX_AGE_HOURS, "text": PROJECTION_THRESHOLD_TEXT},
        "limitations": [EXPERIMENTAL_LIMITATION, PAST_RESULTS, POINTS_ALLOWED_MISSING], "sources": {},
    }


def unavailable_recommendation(reason: str = "DEF recommendation could not be evaluated.") -> dict[str, Any]:
    """Fail-closed result when the rule itself could not run: no recommendation, the engine's own slot decision stands."""
    return _recommendation_base("UNAVAILABLE", f"No experimental DEF recommendation: {reason}")


def _withheld(code: str, reason: str, *, current, alternative=None) -> dict[str, Any]:
    """BLOCKED is neutral: no START or KEEP wording, because the starter or every alternative cannot be compared safely."""
    return _recommendation_base("BLOCKED", f"No experimental DEF recommendation: {reason}", current=current, alternative=alternative, blocker=code)


def _gate(view: Mapping[str, Any], side: str) -> tuple[str, str] | None:
    """Per-defense hard gates (same order and codes as ``compare_projections``) plus the schedule-owned kickoff requirement."""
    name = view.get("player") or ("Starting defense" if side == "CURRENT" else "Alternative defense")
    projection = view.get("projection") or {}
    lock = view.get("lock") or {}
    if view.get("player_id") is None or view.get("identity_state") not in {"RESOLVED", "SANDBOX_NAME"}:
        return "IDENTITY_UNRESOLVED", f"{name}'s player identity is unresolved."
    if projection.get("blocker") in {"PROJECTION_IDENTITY_CONFLICT", "PROJECTION_TEAM_CONFLICT"}:
        return "IDENTITY_CONFLICT", f"The provider's identity for {name} conflicts with Sleeper."
    if side == "ALTERNATIVE" and view.get("availability_reason") == "NOT_ACTIVE_ROSTER":
        return "ALTERNATIVE_NOT_ACTIVE_ROSTER", f"{name} is in a taxi or IR slot (not an active roster spot) and is not compared."
    if lock.get("state") == "LOCKED":
        return "GAME_LOCKED", f"{name}'s game has started; Sleeper locks players at kickoff."
    if lock.get("state") == "BYE" or lock.get("no_game"):
        return "PLAYER_ON_BYE", f"{name} is on bye and cannot score this week."
    if lock.get("state") not in {"OPEN", "NOT_APPLICABLE"}:
        return "LOCK_UNVERIFIED", f"{name}'s kickoff lock is unverified: {lock.get('reason') or 'no schedule evidence'}"
    if lock.get("state") != "OPEN" or utc_datetime(lock.get("kickoff_utc")) is None:
        return "KICKOFF_UNVERIFIED", f"{name}'s kickoff is not verified by the schedule."
    if view.get("availability") == "UNAVAILABLE":
        code = "CURRENT_STARTER_UNAVAILABLE" if side == "CURRENT" else "ALTERNATIVE_UNAVAILABLE"
        return code, f"{name} cannot play ({(view.get('health') or {}).get('label') or 'unavailable'})."
    if projection.get("blocker") == "PROVIDER_AVAILABILITY_CONFLICT":
        return "CONTRADICTORY_EVIDENCE", f"The provider's availability for {name} contradicts Sleeper."
    return None


def _decide(families: Sequence[Mapping[str, Any]], names: Mapping[str, str], views: Mapping[str, Mapping[str, Any]], *,
            family_names: Mapping[str, str] = FAMILY_NAMES, noun: str = "defenses") -> dict[str, Any]:
    """The shared equal-vote rule: votes, state, wording, supporting/against evidence and the family-level uncertainty notes."""
    votes = {side: sum(1 for family in families if family["vote"] == side) for side in SIDES}
    cast = votes["CURRENT"] + votes["ALTERNATIVE"]
    compared = sum(1 for family in families if family["available"])
    if compared < 2:
        state, chosen = "LIMITED", "CURRENT"
    elif votes["ALTERNATIVE"] > votes["CURRENT"] and cast >= 2:
        state, chosen = "CHANGE", "ALTERNATIVE"
    elif votes["ALTERNATIVE"] >= votes["CURRENT"]:
        state, chosen = "CLOSE_CALL", "CURRENT"
    else:
        state, chosen = "KEEP", "CURRENT"
    other = _other(chosen)
    for_names = {side: _join([family_names[family["key"]] for family in families if family["vote"] == side]) for side in SIDES}
    label = "(PRELIMINARY, experimental rule)"
    if state == "CHANGE":
        why = (f"Start {names['ALTERNATIVE']} over {names['CURRENT']} {label}: {votes['ALTERNATIVE']} of {compared} compared "
               f"evidence families favor it ({for_names['ALTERNATIVE']})" + (f"; {for_names['CURRENT']} favors {names['CURRENT']}." if votes["CURRENT"] else "."))
    elif state == "KEEP":
        why = (f"Keep {names['CURRENT']} {label}: {votes['CURRENT']} of {compared} compared evidence families favor it "
               f"({for_names['CURRENT']})" + (f"; {for_names['ALTERNATIVE']} favors {names['ALTERNATIVE']}." if votes["ALTERNATIVE"] else "."))
    elif state == "CLOSE_CALL" and votes["ALTERNATIVE"] > votes["CURRENT"]:
        why = (f"Close call, {names['CURRENT']} stays {label}: only one evidence family voted, for {names['ALTERNATIVE']} ({for_names['ALTERNATIVE']}); "
               "a change needs at least 2 families voting with a strict majority.")
    elif state == "CLOSE_CALL" and cast:
        why = f"Close call, {names['CURRENT']} stays {label}: the compared evidence families tie {votes['CURRENT']}–{votes['ALTERNATIVE']}, and a tie never changes the lineup."
    elif state == "CLOSE_CALL":
        why = (f"Close call, {names['CURRENT']} stays {label}: {compared} evidence families were compared and none separated the two {noun} "
               "(each was even or split), so nothing favors a change.")
    elif compared == 0:
        why = f"Limited evidence, {names['CURRENT']} stays {label}: no evidence family had usable data; at least 2 are required before recommending a change."
    else:
        why = (f"Limited evidence, {names['CURRENT']} stays {label}: only 1 evidence family had usable data; at least 2 are required before "
               "recommending a change.")
    supporting, against = [], []
    for family in families:
        supporting.extend(f"{family_names[family['key']].capitalize()}: {text}" for text in family["favoring"][chosen])
        against.extend(f"{family_names[family['key']].capitalize()}: {text}" for text in family["favoring"][other])
    for side in SIDES:
        if views[side].get("availability") == "UNCERTAIN":
            against.append(f"{names[side]} availability is uncertain ({(views[side].get('health') or {}).get('label') or 'unverified'}).")
    opposing = [family for family in families if family["vote"] == other]
    split = [family for family in families if family["state"] == "SPLIT"]
    silent = [family for family in families if family["state"] in {"SAT_OUT", "NO_ORDER"}]
    uncertainty = []
    if opposing:
        uncertainty.append(f"{len(opposing)} evidence {'family favors' if len(opposing) == 1 else 'families favor'} {names[other]} "
                           f"({_join([family_names[family['key']] for family in opposing])}).")
    if split:
        uncertainty.append(f"{len(split)} evidence {'family is' if len(split) == 1 else 'families are'} split ({_join([family_names[family['key']] for family in split])}).")
    for family in silent:
        uncertainty.append(f"{family_names[family['key']].capitalize()} did not vote: {family['reason']}")
    return {"votes": votes, "cast": cast, "compared": compared, "state": state, "chosen": chosen, "other": other, "why": why,
            "supporting": supporting, "against": against, "uncertainty": uncertainty}


def _evaluate_pair(current: Mapping[str, Any], alternative: Mapping[str, Any], *, defense_evidence, schedule_rows, season: Any, week: Any,
                   now: datetime) -> dict[str, Any]:
    """The equal-vote rule for one starter/alternative pair whose hard gates already passed."""
    names = {"CURRENT": current.get("player") or "Starting defense", "ALTERNATIVE": alternative.get("player") or "Alternative defense"}
    comparison = compare_projections(current, alternative)
    if comparison.get("state") == "BLOCKED":  # safety net; the per-defense gates should already have caught this
        return _withheld((comparison.get("blockers") or ["BLOCKED"])[0], " ".join(comparison.get("reasons") or []), current=current, alternative=alternative)
    views = {"CURRENT": current, "ALTERNATIVE": alternative}
    teams = {side: _view_team(views[side]) for side in SIDES}
    projection = _projection_input(comparison, views, names, season=season, week=week, now=now)
    expert = _expert_input(views, names)
    observed, context = _observed_families(defense_evidence, schedule_rows, week=week, teams=teams, names=names)
    families = [_forecast_family(projection, expert, names), *observed]
    decision = _decide(families, names, views)
    votes, cast, compared, state, chosen, other, why = (decision[key] for key in ("votes", "cast", "compared", "state", "chosen", "other", "why"))
    supporting, against, uncertainty = decision["supporting"], decision["against"], decision["uncertainty"]
    for item in (projection, expert):
        if not item["usable"] and families[0]["state"] != "SAT_OUT":
            uncertainty.append(f"{'Weekly projection' if item is projection else 'Expert consensus'} sat out: {item['reason']}")
    uncertainty.extend(note for family in families for note in family.get("small_sample") or [])
    uncertainty.extend([EXPERIMENTAL_LIMITATION, PAST_RESULTS, POINTS_ALLOWED_MISSING])
    evidence = defense_evidence if isinstance(defense_evidence, Mapping) else {}
    result = _recommendation_base(state, why, current=current, alternative=alternative)
    result.update(
        action="START_ALTERNATIVE" if state == "CHANGE" else "KEEP_CURRENT",
        headline=f"Start {names['ALTERNATIVE']}" if state == "CHANGE" else f"Keep {names['CURRENT']}",
        recommended=_defense(views[chosen]), other=_defense(views[other]), votes=votes, families_compared=compared, families_voting=cast,
        families=families, supporting=supporting, against=against, uncertainty=uncertainty, projection_usable=projection["usable"],
        opponents=context["opponents"],
        limitations=[EXPERIMENTAL_LIMITATION, PAST_RESULTS, POINTS_ALLOWED_MISSING, f"Observed families: {NOT_A_PROJECTION}", PROJECTION_THRESHOLD_TEXT,
                     "Expert consensus is an ordering, never converted to points."],
        sources={"observed": {"label": SOURCE_LABEL, "attribution": evidence.get("attribution") or ATTRIBUTION, "currency": context["currency"],
                              "retrieved_at": evidence.get("retrieved_at"), "verified_through_week": evidence.get("verified_through_week")},
                 "projection": {"label": "Weekly projection (league-scored provider projection)", "generated_at": projection["generated_at"],
                                "threshold_id": PROJECTION_THRESHOLD_ID}},
    )
    return result


def _margin(result: Mapping[str, Any]) -> int:
    return result["votes"]["ALTERNATIVE"] - result["votes"]["CURRENT"]


def _evaluated_row(alternative: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any]:
    votes = result["votes"]
    text = {"CHANGE": "qualifies for a change", "KEEP": "starter favored", "CLOSE_CALL": "close call", "LIMITED": "limited evidence"}.get(result["state"], result["state"])
    return {"player": alternative.get("player"), "player_id": alternative.get("player_id"), "team": _view_team(alternative), "state": result["state"],
            "votes": dict(votes), "vote_margin": _margin(result), "families_compared": result["families_compared"],
            "families_voting": result["families_voting"], "projection_usable": result.get("projection_usable"),
            "result": f"{alternative.get('player') or 'Alternative'}: {text} (votes {votes['ALTERNATIVE']}–{votes['CURRENT']} vs the starter, "
                      f"{result['families_compared']} of 3 families compared)"}


def recommend_defense(current: Mapping[str, Any] | None, alternatives: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None, *,
                      defense_evidence: Mapping[str, Any] | None, schedule_rows: Sequence[Mapping[str, Any]] | None, season: Any, week: Any,
                      now: datetime, roster_player_ids: Sequence[Any] | None = None) -> dict[str, Any]:
    """PRELIMINARY experimental DEF START/SIT recommendation: the current starter vs every rostered alternative DEF (pure, read-only).

    ``alternatives`` is one view or an ordered sequence (projection-best first). Hard gates fail closed to a neutral BLOCKED result with no
    START/KEEP wording when the starter cannot be compared (unresolved/conflicting identity, locked, bye, unverified kickoff, Out/unavailable,
    provider availability conflict); alternatives that fail a gate or are not on this roster are listed with the reason and never recommended.
    """
    now = utc_datetime(now) or datetime.now(timezone.utc)
    if isinstance(alternatives, Mapping):
        alternatives = [alternatives]
    candidates = [view for view in alternatives or [] if isinstance(view, Mapping) and _position(view.get("position")) == "DEF"]
    if current is None:
        return _recommendation_base("NOT_APPLICABLE", "No defense is currently starting in this slot, so the experimental DEF rule has nothing to evaluate.",
                                    alternative=candidates[0] if candidates else None)
    if not candidates:
        return _recommendation_base("NOT_APPLICABLE", "No other rostered defense is on the bench to compare; Waivers compares free-agent defenses.",
                                    current=current)
    gate = _gate(current, "CURRENT")
    if gate is not None:
        return _withheld(*gate, current=current, alternative=candidates[0])
    roster = set(roster_player_ids) if roster_player_ids is not None else None
    evaluated, gated = [], []
    for alternative in candidates:
        name = alternative.get("player") or "Alternative defense"
        gate = (("ALTERNATIVE_NOT_ROSTERED", f"{name} is not on this roster; free-agent defenses are compared on Waivers.")
                if roster is not None and alternative.get("player_id") not in roster else _gate(alternative, "ALTERNATIVE"))
        result = None
        if gate is None:
            result = _evaluate_pair(current, alternative, defense_evidence=defense_evidence, schedule_rows=schedule_rows, season=season, week=week, now=now)
            if result["state"] == "BLOCKED":
                gate, result = (result["blocker"], result["reason"]), None
        if gate is not None:
            gated.append({"player": name, "player_id": alternative.get("player_id"), "team": _view_team(alternative), "blocker": gate[0], "reason": gate[1]})
        else:
            evaluated.append((alternative, result))
    if not evaluated:
        reason = " ".join(item["reason"] for item in gated)
        result = _withheld(gated[0]["blocker"], reason, current=current, alternative=candidates[0])
        result["alternatives_gated"] = gated
        return result
    rows = [_evaluated_row(alternative, result) for alternative, result in evaluated]
    qualifying = [(alternative, result) for alternative, result in evaluated if result["state"] == "CHANGE"]
    selection = {"state": "SINGLE" if len(evaluated) == 1 else "NO_QUALIFYING_CHANGE", "finalists": [], "head_to_head": None,
                 "method": ("Each rostered alternative is evaluated against the starter; among alternatives that qualify for a change, the largest vote "
                            "margin wins; exactly two tied finalists go head-to-head under the same rule; any other tie keeps the starter.")}
    tied = None
    if len(qualifying) == 1:
        primary = qualifying[0][1]
        selection["state"] = "SINGLE" if len(evaluated) == 1 else "ONLY_QUALIFYING"
    elif qualifying:
        top = max(_margin(result) for _, result in qualifying)
        finalists = [(alternative, result) for alternative, result in qualifying if _margin(result) == top]
        selection["finalists"] = [alternative.get("player") for alternative, _ in finalists]
        primary = finalists[0][1]
        if len(finalists) == 1:
            selection["state"] = "LARGEST_MARGIN"
        elif len(finalists) == 2:
            (first, first_result), (second, second_result) = finalists
            duel = _evaluate_pair(first, second, defense_evidence=defense_evidence, schedule_rows=schedule_rows, season=season, week=week, now=now)
            votes = duel.get("votes") or {"CURRENT": 0, "ALTERNATIVE": 0}
            decisive = (duel["state"] != "BLOCKED" and duel["families_compared"] >= 2 and duel["families_voting"] >= 2
                        and votes["CURRENT"] != votes["ALTERNATIVE"])
            winner = (first_result if votes["CURRENT"] > votes["ALTERNATIVE"] else second_result) if decisive else None
            first_name, second_name = first.get("player") or "First finalist", second.get("player") or "Second finalist"
            starter = current.get("player") or "Starting defense"
            if decisive:
                won, lost = max(votes.values()), min(votes.values())
                duel_text = (f"Head-to-head between {first_name} and {second_name}: {(winner['alternative'] or {}).get('player') or 'the winner'} by "
                             f"{won}–{lost} evidence families ({duel['families_compared']} of 3 compared).")
            else:
                detail = ("the pairing could not be compared safely" if duel["state"] == "BLOCKED" else
                          f"votes {votes['CURRENT']}–{votes['ALTERNATIVE']}, {duel['families_voting']} of 3 families voting, "
                          f"{duel['families_compared']} of 3 compared")
                duel_text = (f"Head-to-head between {first_name} and {second_name} did not separate them ({detail}); "
                             f"{starter} (your starter) stays as a close call.")
            # Neutral text: the duel's own pair result treats the first finalist as "current" and must never be shown as a keep/stay.
            # Neutral state: the duel's pair state is relative to whichever finalist was listed first, so it is not exposed.
            selection["head_to_head"] = {"players": [first_name, second_name], "state": "WINNER" if decisive else "UNDECIDED",
                                         "winner_player_id": (winner["alternative"] or {}).get("player_id") if winner is not None else None,
                                         "winner": (winner["alternative"] or {}).get("player") if winner is not None else None,
                                         "votes": {first_name: votes["CURRENT"], second_name: votes["ALTERNATIVE"]},
                                         "families_compared": duel["families_compared"], "families_voting": duel["families_voting"],
                                         "decisive": decisive, "reason": duel_text}
            if winner is not None:
                primary, selection["state"] = winner, "HEAD_TO_HEAD"
            else:
                tied = finalists
        else:
            tied = finalists
    else:
        primary = max((result for _, result in evaluated), key=_margin)  # max keeps the first (projection-best) on equal margins
    if tied is not None:
        selection["state"] = "TIED"
        names = [alternative.get("player") or "Alternative defense" for alternative, _ in tied]
        starter = current.get("player") or "Starting defense"
        tied_text = (selection["head_to_head"]["reason"] if len(tied) == 2
                     else "A head-to-head is run only between exactly two finalists, so the starter is kept.")
        why = (f"Close call, {starter} stays (PRELIMINARY, experimental rule): {_join(names)} each qualify for a change with the same vote margin. "
               + tied_text)
        # The top level describes the actual decision (keep the starter); per-alternative votes live only in alternatives_evaluated/selection.
        primary = _recommendation_base("CLOSE_CALL", why, current=current)
        primary.update(action="KEEP_CURRENT", headline=f"Keep {starter}", recommended=_defense(current), other=None, alternative=None,
                       votes=None, families_compared=None, families_voting=None, families=[], projection_usable=None,
                       supporting=[tied_text], against=[row["result"] for row in rows if row["state"] == "CHANGE"],
                       uncertainty=[f"Tied alternatives: {_join(names)}.", EXPERIMENTAL_LIMITATION, PAST_RESULTS, POINTS_ALLOWED_MISSING],
                       limitations=[EXPERIMENTAL_LIMITATION, PAST_RESULTS, POINTS_ALLOWED_MISSING, PROJECTION_THRESHOLD_TEXT])
    result = dict(primary)
    result.update(alternatives_evaluated=rows, alternatives_gated=gated, selection=selection)
    return result


def recommendation_summary(recommendation: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Compact, snapshot-safe summary: recommended team, votes per family, and whether the projection was usable."""
    if not isinstance(recommendation, Mapping):
        return None
    return {
        "contract_id": recommendation.get("contract_id"), "state": recommendation.get("state"), "action": recommendation.get("action"),
        "evidence_level": recommendation.get("evidence_level"), "applied": recommendation.get("applied"),
        "recommended_team": (recommendation.get("recommended") or {}).get("team"), "recommended_player_id": (recommendation.get("recommended") or {}).get("player_id"),
        "other_team": (recommendation.get("other") or {}).get("team"), "other_player_id": (recommendation.get("other") or {}).get("player_id"),
        "votes": dict(recommendation.get("votes") or {}), "families_compared": recommendation.get("families_compared"),
        "families_voting": recommendation.get("families_voting"),
        "family_votes": {family["key"]: {"state": family["state"], "vote": family["vote"]} for family in recommendation.get("families") or []},
        "alternatives": [{"player_id": row["player_id"], "state": row["state"], "votes": row["votes"], "projection_usable": row.get("projection_usable")}
                         for row in recommendation.get("alternatives_evaluated") or []],
        "selection_state": (recommendation.get("selection") or {}).get("state"),
        "projection_usable": recommendation.get("projection_usable"), "blocker": recommendation.get("blocker"),
        "projection_threshold_id": PROJECTION_THRESHOLD_ID,
    }


# Public names for reuse by other decision surfaces (waiver.candidate_comparison.provisional.v1); thin aliases, behavior unchanged.
expert_input = _expert_input
forecast_family = _forecast_family
decide_families = _decide
