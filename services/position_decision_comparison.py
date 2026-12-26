"""my_team.position_recommendation.v1: the PRELIMINARY, experimental same-position START/SIT rule for dedicated QB/RB/WR/TE slots.

``recommend_position_group`` compares every current starter of one position (dedicated slots only; FLEX/SUPER_FLEX slots and their occupants
are never touched) with every rostered bench player of that position. It reuses the DEF rule (``services.defense_decision_comparison``): the
same FORECAST family (league-scored projection + expert consensus counted once, same provisional freshness), the same equal-vote decision,
the same CLOSE_CALL/LIMITED/BLOCKED states and neutral wording. The two observed families are position-specific:

* OPPORTUNITY - each player's own role level: averages over his last 4 games actually played (rows present) through the last completed
  week. RB: touch share + snap share; WR/TE: target share + snap share; QB: snap share (carries shown as context).
* MATCHUP - this week's opponent's raw Full PPR points allowed per game to the position, derived read-only from stored nflverse player
  rows (not league-scored, derived for this rule only; informational everywhere else).

Nothing is weighted, scored, or converted to a probability; every margin is a named provisional constant under one threshold id.
``read_position_evidence`` is the read-only reader (SELECT only); it never fetches or writes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import median
from typing import Any, Mapping, Sequence

from services.defense_decision_comparison import (
    EXPERIMENTAL_LIMITATION,
    FAMILY_TITLES as DEF_FAMILY_TITLES,
    PAST_RESULTS,
    PROJECTION_MAX_AGE_HOURS,
    PROJECTION_THRESHOLD_ID,
    SIDES,
    _decide,
    _defense as _player_summary,
    _expert_input,
    _family,
    _forecast_family,
    _gate,
    _join,
    _margin,
    _projection_input,
    _view_team,
)
from services.defense_matchup_calculation import TEAM_ALIASES
from services.game_lock import utc_datetime
from services.lineup_projection import compare_projections
from services.team_codes import canonical_team

RECOMMENDATION_CONTRACT_ID = "my_team.position_recommendation.v1"
THRESHOLD_ID = "my_team.position_recommendation.provisional.v1"
POSITIONS = ("QB", "RB", "WR", "TE")
# Provisional margins (user-approved for this rule only; not validated).
SHARE_MARGIN = 0.03          # target share / touch share lead
SNAP_MARGIN = 0.05           # snap share lead
MATCHUP_RANK_GAP = 8         # opponent rank gap among 32 defenses
RECENT_GAMES = 4             # window: last 4 games actually played
MIN_RECENT_GAMES = 3         # minimum games in that window per player
MIN_DEFENSE_GAMES = 6        # minimum games per defense for the matchup table
DEFENSE_COUNT = 32           # every NFL defense must be present
LOW_SNAP_FRACTION = 0.5      # context note only: a window game below half the player's median snap share
MAX_MISSED_TEAM_GAMES = 1    # opportunity sits out when the player missed more of his team's games since his latest game
MATCHUP_RECENT_SPLIT_GAP = 0.0  # matchup is SPLIT when the opponents' last-4 allowance differs the opposite way by more than this
THRESHOLDS = {"id": THRESHOLD_ID, "share_margin": SHARE_MARGIN, "snap_margin": SNAP_MARGIN, "matchup_rank_gap": MATCHUP_RANK_GAP,
              "max_missed_team_games": MAX_MISSED_TEAM_GAMES, "matchup_recent_split_gap": MATCHUP_RECENT_SPLIT_GAP,
              "recent_games": RECENT_GAMES, "min_recent_games": MIN_RECENT_GAMES, "min_defense_games": MIN_DEFENSE_GAMES,
              "defense_count": DEFENSE_COUNT, "projection_threshold_id": PROJECTION_THRESHOLD_ID, "projection_max_age_hours": PROJECTION_MAX_AGE_HOURS}
THRESHOLD_TEXT = (f"Provisional thresholds {THRESHOLD_ID} (this rule only, not validated): share lead ≥ {SHARE_MARGIN:.2f}, snap-share lead ≥ "
                  f"{SNAP_MARGIN:.2f}, opponent rank gap ≥ {MATCHUP_RANK_GAP} of {DEFENSE_COUNT}, ≥ {MIN_RECENT_GAMES} games in each player's last "
                  f"{RECENT_GAMES} games played and at most {MAX_MISSED_TEAM_GAMES} team game missed since his latest game, all {DEFENSE_COUNT} defenses with ≥ {MIN_DEFENSE_GAMES} games. The weekly projection uses the DEF "
                  f"rule's freshness threshold {PROJECTION_THRESHOLD_ID} (≤ {PROJECTION_MAX_AGE_HOURS} h, same season/week/run, before kickoff).")
METRICS = {"QB": (("snap_share", "Snap share", SNAP_MARGIN),),
           "RB": (("touch_share", "Touch share", SHARE_MARGIN), ("snap_share", "Snap share", SNAP_MARGIN)),
           "WR": (("target_share", "Target share", SHARE_MARGIN), ("snap_share", "Snap share", SNAP_MARGIN)),
           "TE": (("target_share", "Target share", SHARE_MARGIN), ("snap_share", "Snap share", SNAP_MARGIN))}
FAMILY_TITLES = {"FORECAST": DEF_FAMILY_TITLES["FORECAST"],
                 "OPPORTUNITY": f"Opportunity (each player's role over his last {RECENT_GAMES} games played)",
                 "MATCHUP": "Opponent matchup (this week's opponent: raw Full PPR points allowed to the position)"}
FAMILY_NAMES = {"FORECAST": "forecast", "OPPORTUNITY": "opportunity", "MATCHUP": "opponent matchup"}
MATCHUP_LABEL = ("Raw Full PPR points allowed, derived for this rule from stored nflverse player rows; not league-scored and not opponent-adjusted. "
                 "Informational everywhere else.")
VOTE_RULE = ("PRELIMINARY experimental rule (same as the DEF rule): three evidence families each cast at most one equal vote — the forecast "
             "(weekly projection and expert consensus together), each player's recent opportunity (role level), and this week's opponent "
             "matchup. A change needs at least two families compared (voting, split, or even), at least two families actually voting, and "
             "strictly more votes for the bench player; otherwise the starter is kept. Every bench player of the position is compared with every "
             "starter of that position in a dedicated slot; at most one swap per position group, chosen by the largest vote margin; any tie at "
             "the top keeps the starters (close call). FLEX/SUPER FLEX slots and their players are never changed.")
NOT_A_PROJECTION = "Observed past usage and allowances, not a projection."


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _team(value: Any) -> str | None:
    code = str(value or "").strip().upper()
    return canonical_team(TEAM_ALIASES.get(code, code))


def _share(value: float | None) -> str:
    return "unavailable" if value is None else f"{value:.3f}"


def _recommendation_base(state: str, reason: str, *, position: str | None = None, current=None, alternative=None, blocker: str | None = None) -> dict[str, Any]:
    return {
        "contract_id": RECOMMENDATION_CONTRACT_ID, "position": position, "state": state, "evidence_level": "PRELIMINARY",
        "label": "PRELIMINARY, experimental rule", "action": "NONE", "headline": None, "why": reason, "reason": reason, "blocker": blocker,
        "current": _player_summary(current), "alternative": _player_summary(alternative), "recommended": None, "other": None,
        "votes": {"CURRENT": 0, "ALTERNATIVE": 0}, "families_compared": 0, "families_voting": 0, "families": [], "supporting": [], "against": [],
        "uncertainty": [], "alternatives_evaluated": [], "alternatives_gated": [], "selection": None, "rule": VOTE_RULE,
        "thresholds": dict(THRESHOLDS), "threshold_text": THRESHOLD_TEXT,
        "limitations": [EXPERIMENTAL_LIMITATION, PAST_RESULTS, MATCHUP_LABEL], "sources": {},
    }


def unavailable_recommendation(reason: str = "the position recommendation could not be evaluated.", *, position: str | None = None) -> dict[str, Any]:
    """Fail-closed result when the rule could not run: no recommendation, the engine's own slot decision stands."""
    return _recommendation_base("UNAVAILABLE", f"No experimental {position or 'position'} recommendation: {reason}", position=position)


def _withheld(code: str, reason: str, *, position: str, current, alternative=None) -> dict[str, Any]:
    """BLOCKED is neutral: no START or KEEP wording."""
    return _recommendation_base("BLOCKED", f"No experimental {position} recommendation: {reason}", position=position, current=current,
                                alternative=alternative, blocker=code)


def _position_gate(view: Mapping[str, Any], side: str, position: str) -> tuple[str, str] | None:
    """The DEF rule's per-player gates (identity, provider conflict, lock, bye, kickoff, non-playing, provider availability conflict), then
    slot eligibility and Doubtful for a bench player. A Doubtful or Questionable starter is still evaluated (listed as evidence against)."""
    name = view.get("player") or ("Starter" if side == "CURRENT" else "Bench player")
    if str(view.get("position") or "").upper() != position:
        return "SLOT_INELIGIBLE", f"{name} is not eligible for this {position} slot."
    gate = _gate(view, side)
    if gate is not None:
        return gate
    if side == "ALTERNATIVE" and (view.get("health") or {}).get("state") == "DOUBTFUL":
        return "ALTERNATIVE_DOUBTFUL", f"{name} is Doubtful, so he is not recommended into the lineup."
    return None


# --- OPPORTUNITY -------------------------------------------------------------------------------------------------------------------------

def _player_evidence(evidence: Mapping[str, Any] | None, view: Mapping[str, Any]) -> Mapping[str, Any]:
    return ((evidence or {}).get("players") or {}).get(str(view.get("player_id"))) or {}


def _missed_team_weeks(last_week: int, through_week: int | None, team_weeks: Any) -> list[int]:
    """Weeks after the player's latest game through the last completed week in which his team played (a known bye is not a missed game).
    Without the team's game weeks every week counts (fail closed: the bye cannot be excused)."""
    if through_week is None:
        return []
    played = set(team_weeks) if team_weeks else None
    return [week for week in range(last_week + 1, through_week + 1) if played is None or week in played]


def _profile(player: Mapping[str, Any], position: str, through_week: int | None, team_weeks: Any = None) -> dict[str, Any]:
    """Role level over the last games actually played (rows present) through the last completed week; no game is dropped. A window whose
    latest game is older than the team's previous game (more than MAX_MISSED_TEAM_GAMES missed) is stale: the old role is not his current role."""
    identity = player.get("identity") or {}
    if identity.get("state") != "RESOLVED" or not identity.get("gsis_id"):
        return {"state": "SAT_OUT", "reason": f"GSIS identity {str(identity.get('state') or 'UNRESOLVED').lower()} "
                                              f"({', '.join(identity.get('blockers') or ['GSIS_IDENTITY_MISSING'])})"}
    if player.get("state") != "AVAILABLE":
        return {"state": "SAT_OUT", "reason": f"usage rows unavailable ({', '.join(player.get('blockers') or ['OPPORTUNITY_UNAVAILABLE'])})"}
    games = sorted((game for game in player.get("games") or [] if through_week is None or (game.get("week") or 0) <= through_week),
                   key=lambda game: game["week"])
    window, earlier = games[-RECENT_GAMES:], games[:-RECENT_GAMES]
    if len(window) < MIN_RECENT_GAMES:
        return {"state": "SAT_OUT", "reason": f"only {len(window)} game(s) played in the window, fewer than {MIN_RECENT_GAMES}",
                "games": len(window), "weeks": [game["week"] for game in window]}
    missed = _missed_team_weeks(window[-1]["week"], through_week, team_weeks)
    if len(missed) > MAX_MISSED_TEAM_GAMES:
        return {"state": "SAT_OUT", "reason": (f"latest game played was week {window[-1]['week']}; his team played week(s) "
                                               f"{', '.join(str(week) for week in missed)} without him, so the window is stale"),
                "games": len(window), "weeks": [game["week"] for game in window], "missed_weeks": missed}
    metrics = {}
    for key, label, _ in METRICS[position]:
        values = [(game["week"], _number(game.get(key))) for game in window]
        present = [value for _, value in values if value is not None]
        season = [_number(game.get(key)) for game in games if _number(game.get(key)) is not None]
        prior = [_number(game.get(key)) for game in earlier if _number(game.get(key)) is not None]
        average = round(sum(present) / len(present), 3) if len(present) >= MIN_RECENT_GAMES else None
        season_average = round(sum(season) / len(season), 3) if season else None
        prior_average = round(sum(prior) / len(prior), 3) if prior else None
        direction = (None if average is None or prior_average is None else "up" if average > prior_average else "down" if average < prior_average else "flat")
        metrics[key] = {"label": label, "value": average, "games": len(present), "missing": len(window) - len(present),
                        "weeks": [week for week, _ in values], "season_average": season_average, "season_games": len(season),
                        "earlier_average": prior_average, "direction": direction}
    notes = []
    snaps = [_number(game.get("snap_share")) for game in games if _number(game.get("snap_share")) is not None]
    if snaps:
        typical = median(snaps)
        low = [game["week"] for game in window if _number(game.get("snap_share")) is not None and _number(game["snap_share"]) < LOW_SNAP_FRACTION * typical]
        if low:
            notes.append(f"week(s) {', '.join(str(week) for week in low)} below half his median snap share ({typical:.3f}); kept in the average "
                         "(possible injury-shortened game)")
    carries = [_number(game.get("carries")) for game in window if _number(game.get("carries")) is not None]
    return {"state": "AVAILABLE", "games": len(window), "weeks": [game["week"] for game in window], "metrics": metrics, "notes": notes,
            "carries_per_game": round(sum(carries) / len(carries), 2) if carries else None, "season_games": len(games)}


def _opportunity_family(views, names, evidence, position) -> dict[str, Any]:
    state = (evidence or {}).get("state")
    through = (evidence or {}).get("through_week")
    if state != "AVAILABLE":
        reason = (evidence or {}).get("reason") or "Stored usage evidence was not read."
        return _family("OPPORTUNITY", state="SAT_OUT", vote=None, titles=FAMILY_TITLES, reason=f"{reason} The opportunity family sits out.")
    team_weeks = ((evidence or {}).get("allowed") or {}).get("team_weeks")
    profiles = {}
    for side in SIDES:
        player = _player_evidence(evidence, views[side])
        team = _team(views[side].get("nfl_team")) or next((_team(game.get("team")) for game in reversed(player.get("games") or []) if game.get("team")), None)
        profiles[side] = _profile(player, position, through, (team_weeks or {}).get(team) if team_weeks is not None else None)
    missing = [side for side in SIDES if profiles[side]["state"] != "AVAILABLE"]
    if missing:
        detail = "; ".join(f"{names[side]}: {profiles[side]['reason']}" for side in missing)
        return _family("OPPORTUNITY", state="SAT_OUT", vote=None, titles=FAMILY_TITLES, profiles=profiles,
                       reason=f"Opportunity sits out ({detail}).")
    leads, rows, details = [], [], []
    for key, label, margin in METRICS[position]:
        values = {side: profiles[side]["metrics"][key]["value"] for side in SIDES}
        if values["CURRENT"] is None or values["ALTERNATIVE"] is None:
            short = [names[side] for side in SIDES if values[side] is None]
            return _family("OPPORTUNITY", state="SAT_OUT", vote=None, titles=FAMILY_TITLES, profiles=profiles,
                           reason=f"Opportunity sits out: {label.lower()} has fewer than {MIN_RECENT_GAMES} observed games for {_join(short)}.")
        gap = round(values["ALTERNATIVE"] - values["CURRENT"], 3)
        lead = "ALTERNATIVE" if gap >= margin else "CURRENT" if -gap >= margin else "EVEN"
        leads.append(lead)
        text = (f"{label} (last {RECENT_GAMES} games played): {names['CURRENT']} {_share(values['CURRENT'])} vs {names['ALTERNATIVE']} "
                f"{_share(values['ALTERNATIVE'])}, gap {abs(gap):.3f} (margin {margin:.2f})")
        rows.append({"metric": key, "label": label, "current": values["CURRENT"], "alternative": values["ALTERNATIVE"], "gap": abs(gap),
                     "margin": margin, "favors": lead, "text": text})
        for side in SIDES:
            metric = profiles[side]["metrics"][key]
            trend = (f", earlier {metric['earlier_average']:.3f} ({metric['direction']})" if metric["earlier_average"] is not None else "")
            details.append(f"{names[side]} {label.lower()}: last {metric['games']} game(s) {_share(metric['value'])} (weeks "
                           f"{', '.join(str(week) for week in metric['weeks'])}{'; ' + str(metric['missing']) + ' without a value' if metric['missing'] else ''}), "
                           f"season {_share(metric['season_average'])} over {metric['season_games']} game(s){trend}.")
    for side in SIDES:
        if profiles[side].get("carries_per_game") is not None and position in {"QB", "RB"}:
            details.append(f"{names[side]} carries: {profiles[side]['carries_per_game']:.2f} per game over his last {profiles[side]['games']} games (context only).")
        details.extend(f"{names[side]}: {note}." for note in profiles[side]["notes"])
    sides = {lead for lead in leads if lead in SIDES}
    summary = "; ".join(row["text"] for row in rows)
    extra = {"metrics": rows, "details": details, "profiles": profiles}
    if len(sides) == 2:
        family = _family("OPPORTUNITY", state="SPLIT", vote=None, titles=FAMILY_TITLES, reason=f"Split, no vote: {summary}.", **extra)
        for row in rows:
            if row["favors"] in SIDES:
                family["favoring"][row["favors"]].append(row["text"])
    elif len(sides) == 1 and all(lead in sides for lead in leads):
        vote = next(iter(sides))
        family = _family("OPPORTUNITY", state="VOTE", vote=vote, titles=FAMILY_TITLES, reason=f"Favors {names[vote]}: {summary}.", **extra)
        family["favoring"][vote].append(summary)
    else:
        why = (f"Compared and even: {'not every metric' if sides else 'no metric'} leads by its margin, so the opportunity family does not vote "
               f"({summary}).")
        family = _family("OPPORTUNITY", state="NO_ORDER", vote=None, titles=FAMILY_TITLES, reason=why, **extra)
    family["small_sample"] = [f"{names[side]}: opportunity uses {profiles[side]['games']} game(s), fewer than {RECENT_GAMES}."
                              for side in SIDES if profiles[side]["games"] < RECENT_GAMES]
    return family


# --- MATCHUP -----------------------------------------------------------------------------------------------------------------------------

def _allowance_table(evidence: Mapping[str, Any] | None, position: str) -> tuple[dict[str, Any] | None, str | None]:
    allowed = (evidence or {}).get("allowed") or {}
    if allowed.get("state") != "AVAILABLE":
        return None, allowed.get("reason") or "The points-allowed table was not read."
    table = (allowed.get("positions") or {}).get(position) or {}
    teams = {team: row for team, row in table.items() if _team(team)}
    if len(teams) != DEFENSE_COUNT:
        return None, f"only {len(teams)} of {DEFENSE_COUNT} defenses have {position} rows"
    thin = sorted(team for team, row in teams.items() if (row.get("games") or 0) < MIN_DEFENSE_GAMES)
    if thin:
        return None, f"{len(thin)} defense(s) have fewer than {MIN_DEFENSE_GAMES} games ({', '.join(thin[:5])})"
    ordered = sorted(teams.items(), key=lambda item: -float(item[1]["per_game"]))
    ranks = {}
    for team, row in ordered:  # competition ranking: 1 = most points allowed (best matchup); equal allowances share a rank
        ranks[team] = 1 + sum(1 for _, other in ordered if float(other["per_game"]) > float(row["per_game"]))
    return {_team(team): {**row, "rank": ranks[team], "team": _team(team)} for team, row in teams.items()}, None


def _matchup_family(views, names, evidence, position) -> dict[str, Any]:
    table, reason = _allowance_table(evidence, position)
    if table is None:
        return _family("MATCHUP", state="SAT_OUT", vote=None, titles=FAMILY_TITLES, evidence_state="UNAVAILABLE",
                       reason=f"Opponent matchup unavailable: {reason}. This family sits out.")
    opponents = {side: _team((views[side].get("lock") or {}).get("opponent") or views[side].get("opponent")) for side in SIDES}
    missing = [names[side] for side in SIDES if opponents[side] is None or opponents[side] not in table]
    if missing:
        return _family("MATCHUP", state="SAT_OUT", vote=None, titles=FAMILY_TITLES,
                       reason=f"This week's opponent is not verified for {_join(missing)}, so the opponent matchup sits out.")
    rows = {side: table[opponents[side]] for side in SIDES}
    through = ((evidence or {}).get("allowed") or {}).get("through_week")

    def line(side):
        row = rows[side]
        recent = (f"; last {row['recent_games']} games {row['recent_per_game']:.2f} (weeks {', '.join(str(week) for week in row.get('recent_weeks') or [])})"
                  if row.get("recent_per_game") is not None else "")
        return (f"{names[side]} faces {row['team']}: {row['per_game']:.2f} Full PPR points per game allowed to {position}s over {row['games']} games "
                f"(rank {row['rank']} of {DEFENSE_COUNT}, 1 = most allowed){recent}")

    details = [line(side) + "." for side in SIDES]
    gap = rows["CURRENT"]["rank"] - rows["ALTERNATIVE"]["rank"]  # positive: the bench player's opponent allows more
    summary = f"{line('CURRENT')}; {line('ALTERNATIVE')}; rank gap {abs(gap)} (provisional minimum {MATCHUP_RANK_GAP})"
    extra = {"details": details, "opponents": {side.lower(): rows[side] for side in SIDES}, "rank_gap": abs(gap), "through_week": through,
             "label": MATCHUP_LABEL}
    if abs(gap) < MATCHUP_RANK_GAP:
        return _family("MATCHUP", state="NO_ORDER", vote=None, titles=FAMILY_TITLES,
                       reason=f"Compared and even: the opponents' ranks differ by fewer than {MATCHUP_RANK_GAP} ({summary}).", **extra)
    favored = "ALTERNATIVE" if gap > 0 else "CURRENT"
    other = "CURRENT" if favored == "ALTERNATIVE" else "ALTERNATIVE"
    recent = {side: rows[side].get("recent_per_game") for side in SIDES}
    if recent[favored] is not None and recent[other] is not None and recent[other] - recent[favored] > MATCHUP_RECENT_SPLIT_GAP:
        family = _family("MATCHUP", state="SPLIT", vote=None, titles=FAMILY_TITLES, **extra,
                         reason=(f"Split, no vote: the season allowance favors {names[favored]} but the opponents' last-{RECENT_GAMES} allowance points "
                                 f"the other way ({summary})."))
        family["favoring"][favored].append(f"Season allowance: {summary}")
        family["favoring"][other].append(f"Last {RECENT_GAMES} games: {rows[other]['team']} {recent[other]:.2f} vs {rows[favored]['team']} {recent[favored]:.2f} per game")
        return family
    family = _family("MATCHUP", state="VOTE", vote=favored, titles=FAMILY_TITLES, reason=f"Favors {names[favored]} ({summary}).", **extra)
    family["favoring"][favored].append(summary)
    return family


# --- pair and group ----------------------------------------------------------------------------------------------------------------------

def _identity_notes(views, names, evidence) -> list[str]:
    """Display-only identity provenance (e.g. a cached DynastyProcess copy); it never changes a vote, gate or threshold."""
    notes = []
    for side in ("CURRENT", "ALTERNATIVE"):
        note = (_player_evidence(evidence, views[side]).get("identity") or {}).get("note")
        if note:
            notes.append(f"{names[side]} identity: {note}")
    return notes


def _evaluate_pair(current, alternative, *, evidence, position, season, week, now) -> dict[str, Any]:
    names = {"CURRENT": current.get("player") or "Starter", "ALTERNATIVE": alternative.get("player") or "Bench player"}
    comparison = compare_projections(current, alternative)
    if comparison.get("state") == "BLOCKED":  # safety net; the per-player gates should already have caught this
        return _withheld((comparison.get("blockers") or ["BLOCKED"])[0], " ".join(comparison.get("reasons") or []), position=position,
                         current=current, alternative=alternative)
    views = {"CURRENT": current, "ALTERNATIVE": alternative}
    projection = _projection_input(comparison, views, names, season=season, week=week, now=now, noun="players")
    expert = _expert_input(views, names, label_prefix=position)
    families = [_forecast_family(projection, expert, names, noun="players"), _opportunity_family(views, names, evidence, position),
                _matchup_family(views, names, evidence, position)]
    decision = _decide(families, names, views, family_names=FAMILY_NAMES, noun="players")
    state, chosen, other = decision["state"], decision["chosen"], decision["other"]
    uncertainty = list(decision["uncertainty"])
    for item in (projection, expert):
        if not item["usable"] and families[0]["state"] != "SAT_OUT":
            uncertainty.append(f"{'Weekly projection' if item is projection else 'Expert consensus'} sat out: {item['reason']}")
    uncertainty.extend(note for family in families for note in family.get("small_sample") or [])
    uncertainty.extend([EXPERIMENTAL_LIMITATION, PAST_RESULTS, MATCHUP_LABEL])
    result = _recommendation_base(state, decision["why"], position=position, current=current, alternative=alternative)
    result.update(
        action="START_ALTERNATIVE" if state == "CHANGE" else "KEEP_CURRENT",
        headline=f"Start {names['ALTERNATIVE']}" if state == "CHANGE" else f"Keep {names['CURRENT']}",
        recommended=_player_summary(views[chosen]), other=_player_summary(views[other]), votes=decision["votes"],
        families_compared=decision["compared"], families_voting=decision["cast"], families=families, supporting=decision["supporting"],
        against=decision["against"], uncertainty=uncertainty, projection_usable=projection["usable"],
        limitations=[EXPERIMENTAL_LIMITATION, PAST_RESULTS, MATCHUP_LABEL, f"Observed families: {NOT_A_PROJECTION}", THRESHOLD_TEXT,
                     "Expert consensus is an ordering, never converted to points.", *_identity_notes(views, names, evidence)],
        sources={"observed": dict((evidence or {}).get("sources") or {}),
                 "projection": {"label": "Weekly projection (league-scored provider projection)", "generated_at": projection["generated_at"],
                                "threshold_id": PROJECTION_THRESHOLD_ID}},
    )
    return result


def _evaluated_row(alternative, result) -> dict[str, Any]:
    votes = result["votes"]
    text = {"CHANGE": "qualifies for a change", "KEEP": "starter favored", "CLOSE_CALL": "close call", "LIMITED": "limited evidence"}.get(result["state"], result["state"])
    return {"player": alternative.get("player"), "player_id": alternative.get("player_id"), "team": _view_team(alternative), "state": result["state"],
            "votes": dict(votes), "vote_margin": _margin(result), "families_compared": result["families_compared"],
            "families_voting": result["families_voting"], "projection_usable": result.get("projection_usable"),
            "result": f"{alternative.get('player') or 'Bench player'}: {text} (votes {votes['ALTERNATIVE']}–{votes['CURRENT']} vs the starter, "
                      f"{result['families_compared']} of 3 families compared)"}


def _capped(recommendation: Mapping[str, Any], why: str) -> dict[str, Any]:
    """A qualifying pair that is not the group's single swap: keep the starter (close call); the pair's evidence stays visible."""
    result = dict(recommendation)
    starter = (recommendation.get("current") or {}).get("player") or "the starter"
    result.update(state="CLOSE_CALL", action="KEEP_CURRENT", headline=f"Keep {starter}", why=why, reason=why,
                  recommended=recommendation.get("current"), other=recommendation.get("alternative"), supporting=[why],
                  against=list(recommendation.get("supporting") or []))
    return result


def recommend_position_group(position: str, starters: Sequence[Mapping[str, Any]], alternatives: Sequence[Mapping[str, Any]], *,
                             evidence: Mapping[str, Any] | None, season: Any, week: Any, now: datetime,
                             roster_player_ids: Sequence[Any] | None = None) -> dict[int, dict[str, Any]]:
    """PRELIMINARY experimental START/SIT for one position group (pure, read-only).

    ``starters`` are ``{"index", "slot", "view"}`` for the dedicated slots the engine kept without a supported basis; ``alternatives`` are
    rostered bench views of the same position. Returns one recommendation per starter slot index. At most one CHANGE per group: the
    qualifying bench/starter pair with the strictly largest vote margin; a tie at the top keeps every starter (CLOSE_CALL).
    """
    now = utc_datetime(now) or datetime.now(timezone.utc)
    position = str(position).upper()
    roster = set(roster_player_ids) if roster_player_ids is not None else None
    candidates = [view for view in alternatives or [] if isinstance(view, Mapping)]
    output, pairs = {}, []
    for starter in starters:
        index, current = starter["index"], starter["view"]
        if not candidates:
            output[index] = _recommendation_base("NOT_APPLICABLE", f"No other rostered {position} is on the bench to compare.", position=position,
                                                 current=current)
            continue
        gate = _position_gate(current, "CURRENT", position)
        if gate is not None:
            output[index] = _withheld(*gate, position=position, current=current, alternative=candidates[0])
            continue
        evaluated, gated = [], []
        for alternative in candidates:
            name = alternative.get("player") or "Bench player"
            gate = (("ALTERNATIVE_NOT_ROSTERED", f"{name} is not on this roster; free agents are compared on Waivers.")
                    if roster is not None and alternative.get("player_id") not in roster else _position_gate(alternative, "ALTERNATIVE", position))
            result = None
            if gate is None:
                result = _evaluate_pair(current, alternative, evidence=evidence, position=position, season=season, week=week, now=now)
                if result["state"] == "BLOCKED":
                    gate, result = (result["blocker"], result["reason"]), None
            if gate is not None:
                gated.append({"player": name, "player_id": alternative.get("player_id"), "team": _view_team(alternative), "blocker": gate[0], "reason": gate[1]})
            else:
                evaluated.append((alternative, result))
        if not evaluated:
            result = _withheld(gated[0]["blocker"], " ".join(item["reason"] for item in gated), position=position, current=current,
                               alternative=candidates[0])
            result["alternatives_gated"] = gated
            output[index] = result
            continue
        rows = [_evaluated_row(alternative, result) for alternative, result in evaluated]
        # A qualifying change outranks any non-change; max keeps the first listed on equal keys.
        best = max((result for _, result in evaluated), key=lambda result: (result["state"] == "CHANGE", _margin(result)))
        output[index] = {**best, "alternatives_evaluated": rows, "alternatives_gated": gated}
        pairs.extend((index, starter.get("slot"), alternative, result) for alternative, result in evaluated if result["state"] == "CHANGE")
    method = ("Every bench player is compared with every starter of the position in a dedicated slot; at most one swap per position group: the "
              "qualifying pair with the strictly largest vote margin; any tie at the top keeps the starters as a close call.")
    top = max((_margin(result) for *_, result in pairs), default=None)
    finalists = [pair for pair in pairs if _margin(pair[3]) == top] if pairs else []
    winner = finalists[0] if len(finalists) == 1 else None
    selection = {"state": "NO_QUALIFYING_CHANGE" if not pairs else "LARGEST_MARGIN" if winner else "TIED", "method": method,
                 "qualifying": [{"slot": slot, "player": alternative.get("player"), "player_id": alternative.get("player_id"),
                                 "starter": (result.get("current") or {}).get("player"), "vote_margin": _margin(result)} for _, slot, alternative, result in pairs],
                 "chosen": ({"slot": winner[1], "player": winner[2].get("player"), "player_id": winner[2].get("player_id")} if winner else None)}
    for index, recommendation in list(output.items()):
        chosen = winner is not None and winner[0] == index and (recommendation.get("alternative") or {}).get("player_id") == winner[2].get("player_id")
        if recommendation.get("state") != "CHANGE" or chosen:
            output[index] = {**recommendation, "selection": selection}
            continue
        starter_name = (recommendation.get("current") or {}).get("player") or "The starter"
        if winner is not None:
            why = (f"Close call, {starter_name} stays (PRELIMINARY, experimental rule): {(recommendation.get('alternative') or {}).get('player')} also "
                   f"qualified (votes {recommendation['votes']['ALTERNATIVE']}–{recommendation['votes']['CURRENT']}), but at most one experimental "
                   f"swap is made per position group and {winner[2].get('player')} at {winner[1]} has the larger vote margin.")
        else:
            tied = _join([f"{alternative.get('player')} over {(result.get('current') or {}).get('player')}" for _, _, alternative, result in finalists])
            why = (f"Close call, {starter_name} stays (PRELIMINARY, experimental rule): qualifying {position} swaps tie on vote margin ({tied}), "
                   "and a tie never changes the lineup.")
        output[index] = {**_capped(recommendation, why), "selection": selection}
    return output


def recommendation_summary(recommendation: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Compact, snapshot-safe summary (additive snapshot field)."""
    if not isinstance(recommendation, Mapping):
        return None
    return {
        "contract_id": recommendation.get("contract_id"), "position": recommendation.get("position"), "state": recommendation.get("state"),
        "action": recommendation.get("action"), "evidence_level": recommendation.get("evidence_level"), "applied": recommendation.get("applied"),
        "recommended_player_id": (recommendation.get("recommended") or {}).get("player_id"),
        "other_player_id": (recommendation.get("other") or {}).get("player_id"),
        "votes": dict(recommendation.get("votes") or {}), "families_compared": recommendation.get("families_compared"),
        "families_voting": recommendation.get("families_voting"),
        "family_votes": {family["key"]: {"state": family["state"], "vote": family["vote"]} for family in recommendation.get("families") or []},
        "alternatives": [{"player_id": row["player_id"], "state": row["state"], "votes": row["votes"], "projection_usable": row.get("projection_usable")}
                         for row in recommendation.get("alternatives_evaluated") or []],
        "selection_state": (recommendation.get("selection") or {}).get("state"),
        "projection_usable": recommendation.get("projection_usable"), "blocker": recommendation.get("blocker"), "threshold_id": THRESHOLD_ID,
    }


# --- read-only reader --------------------------------------------------------------------------------------------------------------------

ALLOWANCE_QUERY = (
    "SELECT position, opponent_team, week, SUM(fantasy_points_ppr), COUNT(*), MIN(retrieved_at), MAX(retrieved_at) "
    "FROM player_opportunity_evidence WHERE season=%s AND week BETWEEN 1 AND %s AND publication_state='PUBLISHED' "
    "AND completeness_state='COMPLETE' AND scoring_format='FULL_PPR' AND position = ANY(%s) GROUP BY position, opponent_team, week"
)


def _allowances(cursor, season: int, through_week: int) -> dict[str, Any]:
    cursor.execute(ALLOWANCE_QUERY, (season, through_week, list(POSITIONS)))
    by_defense: dict[str, dict[str, list[tuple[int, float]]]] = {}
    retrieved = []
    for position, opponent, week, points, _count, first, last in cursor.fetchall():
        team = _team(opponent)
        if team is None or points is None:
            continue
        weeks = by_defense.setdefault(str(position).upper(), {}).setdefault(team, {})
        weeks[int(week)] = weeks.get(int(week), 0.0) + float(points)  # alias codes (LA/LAR) for one defense merge into one game
        retrieved.extend(value for value in (first, last) if value is not None)
    positions = {}
    for position, teams in by_defense.items():
        positions[position] = {}
        for team, by_week in teams.items():
            games = sorted(by_week.items())
            recent = games[-RECENT_GAMES:]
            positions[position][team] = {"games": len(games), "points": round(sum(points for _, points in games), 2),
                                         "per_game": round(sum(points for _, points in games) / len(games), 2),
                                         "recent_games": len(recent), "recent_weeks": [week for week, _ in recent],
                                         "recent_per_game": round(sum(points for _, points in recent) / len(recent), 2) if recent else None}
    weeks = sorted({week for teams in by_defense.values() for by_week in teams.values() for week in by_week})
    team_weeks: dict[str, set[int]] = {}
    for teams in by_defense.values():
        for team, by_week in teams.items():
            team_weeks.setdefault(team, set()).update(by_week)  # a defense that allowed rows in a week played that week
    return {"state": "AVAILABLE" if positions else "UNAVAILABLE", "reason": None if positions else "No published Full PPR rows were found.",
            "positions": positions, "through_week": weeks[-1] if weeks else None,
            "defenses": {position: len(teams) for position, teams in positions.items()},
            "team_weeks": {team: sorted(played) for team, played in team_weeks.items()},
            "retrieved_at": {"min": str(min(retrieved)) if retrieved else None, "max": str(max(retrieved)) if retrieved else None},
            "scoring": "FULL_PPR (raw, not league-scored)"}


def read_position_evidence(connection: Any, *, season: Any, week: Any, subjects: Mapping[str, Mapping[str, Any]], now: Any = None,
                           read_usage=None, read_snaps=None) -> dict[str, Any]:
    """Read-only evidence for the rule: per-player usage rows (validated reader) merged with snap shares, and the points-allowed table.

    ``subjects`` maps Sleeper player IDs to ``{"gsis_id", "identity_state", "method", "blockers"}``. A player without a RESOLVED GSIS identity
    gets no rows (the opportunity family then sits out for him). Data must reach the last completed week (``week - 1``); otherwise the
    observed families are UNAVAILABLE. Only SELECT statements run here.
    """
    from services.player_opportunity_reader import read_player_opportunity
    from services.snap_share_reader import read_snap_share_observations
    read_usage = read_usage or read_player_opportunity
    read_snaps = read_snaps or read_snap_share_observations
    base = {"state": "UNAVAILABLE", "reason": None, "season": season, "week": week, "through_week": None, "players": {}, "allowed": {"state": "UNAVAILABLE"},
            "sources": {"label": "Stored nflverse player usage (player_opportunity_evidence) and snap counts (snap_share_evidence)",
                        "matchup": MATCHUP_LABEL}, "decision_effect": "PRELIMINARY_EXPERIMENTAL_RULE"}
    if not isinstance(season, int) or isinstance(season, bool) or not isinstance(week, int) or isinstance(week, bool) or week < 2:
        base["reason"] = "Season or week is unverified, or no week has been completed."
        return base
    last_completed = week - 1
    cursor = connection.cursor()
    try:
        allowed = _allowances(cursor, season, last_completed)
    finally:
        cursor.close()
    base["allowed"] = allowed
    if allowed.get("through_week") != last_completed:
        reason = f"Stored usage rows end at week {allowed.get('through_week')}, not the last completed week {last_completed}."
        base.update(reason=reason, allowed={**allowed, "state": "UNAVAILABLE", "reason": reason})
        return base
    base["through_week"] = last_completed
    resolved = {str(player_id): str(item.get("gsis_id")).strip() for player_id, item in (subjects or {}).items()
                if item.get("identity_state") == "RESOLVED" and str(item.get("gsis_id") or "").strip()}
    snaps = read_snaps(connection, player_ids=sorted(set(resolved.values())), season=season, now=now)
    snap_by = {}
    for row in snaps.get("rows") or []:
        usable = row.get("freshness_state") in {"FRESH", "AGING"} and not row.get("provenance_blockers") and row.get("publication_state") == "PUBLISHED"
        snap_by[(str(row.get("player_id")), int(row.get("week") or 0))] = _number(row.get("snap_share")) if usable else None
    for player_id, item in (subjects or {}).items():
        identity = {"state": item.get("identity_state") or "UNRESOLVED", "gsis_id": item.get("gsis_id") if str(player_id) in resolved else None,
                    "method": item.get("method"), "blockers": list(item.get("blockers") or [])}
        if item.get("note"):
            identity["note"] = item["note"]  # display only, e.g. a cached DynastyProcess identity copy
        entry = {"identity": identity, "state": "UNAVAILABLE", "blockers": [], "games": []}
        gsis = resolved.get(str(player_id))
        if gsis is not None:
            usage = read_usage(connection, player_id=gsis, season=season, week_start=1, week_end=last_completed, now=now)
            entry["blockers"] = list(usage.get("blockers") or [])
            if usage.get("state") == "AVAILABLE":
                entry["state"] = "AVAILABLE"
                entry["games"] = [{"week": row["week"], "team": row.get("team"), "opponent": row.get("opponent_team"),
                                   "targets": _number(row.get("targets")), "carries": _number(row.get("carries")),
                                   "target_share": _number(row.get("target_share")), "touch_share": _number(row.get("touch_share")),
                                   "snap_share": snap_by.get((gsis, int(row["week"]))), "fantasy_points_ppr": _number(row.get("fantasy_points_ppr"))}
                                  for row in usage.get("rows") or []]
        base["players"][str(player_id)] = entry
    base.update(state="AVAILABLE", snap_threshold=snaps.get("threshold"), snap_blockers=list(snaps.get("blockers") or []))
    return base


# Public names for reuse by other decision surfaces (waiver.candidate_comparison.provisional.v1); thin aliases, behavior unchanged.
opportunity_family = _opportunity_family
matchup_family = _matchup_family
