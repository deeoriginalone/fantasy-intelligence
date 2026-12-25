"""my_team.def_recommendation.v1 (PRELIMINARY experimental DEF rule): fixture-only tests (no network, no database).

Browns DEF (CLE) starts and is the higher-projected option; Chargers DEF (LAC) is the lower-projected rostered alternative on the bench.
"""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from services.team_defense_evidence import POINTS_ALLOWED_MISSING  # noqa: E402

WEEK = 15
GENERATED = "2026-12-20T12:00:00+00:00"
OPEN = {"state": "OPEN", "label": "Open", "kickoff_utc": "2026-12-27T18:00:00+00:00", "kickoff_display": "Sun Dec 27 10:00 AM PST"}
SCHEDULE = [{"week": WEEK, "home_team": "LAC", "away_team": "DEN"}, {"week": WEEK, "home_team": "PIT", "away_team": "CLE"}]
FORBIDDEN_KEY_PARTS = ("score", "probability", "weight", "confidence", "percent")


def def_view(team, name, *, value=None, value_range=None, rank=None, lock=None, availability="AVAILABLE", identity="RESOLVED", eligible=True, blocker=None,
             generated=GENERATED):
    if value_range is None and value is not None:
        value_range = {"low": value, "high": value}
    projection = {"value": value, "value_range": value_range, "decision_eligible": eligible, "evidence_state": "PRELIMINARY" if value is not None else "DEGRADED",
                  "generated_at": generated, "blocker": blocker, "blockers": [blocker] if blocker else [],
                  "scoring_completeness": "COMPLETE" if value is not None else "PARTIAL" if value_range else "UNAVAILABLE"}
    consensus = ({"state": "AVAILABLE", "ecr": rank, "label": f"DEF {rank}"} if rank is not None
                 else {"state": "UNAVAILABLE", "ecr": None, "label": None, "reason": "not in this week's published consensus"})
    return {"player": name, "player_id": team, "identity_state": identity, "position": "DEF", "nfl_team": team, "availability": availability,
            "lock": dict(lock or OPEN), "projection": projection, "consensus_rank": consensus, "health": {"label": "Active"}, "opportunity": {}}


def stat_row(week, team, *, sacks=0, ints=0, frec=0, sacks_suffered=0, pass_ints=0, fum_lost=0):
    return {"week": week, "team": team, "opponent": None, "def_sacks": sacks, "def_interceptions": ints, "fumble_recovery_opp": frec, "def_tds": 0,
            "sacks_suffered": sacks_suffered, "passing_interceptions": pass_ints, "fumbles_lost_total": fum_lost}


def evidence(team_stats, *, currency="CURRENT", weeks=range(1, 7), reason="Completed games through Week 14.", blocker=None):
    """team_stats: team -> callable(week) -> stat kwargs (or a dict used for every week)."""
    rows = [stat_row(week, team, **(stats(week) if callable(stats) else stats)) for team, stats in team_stats.items() for week in weeks]
    return {"currency": currency, "reason": reason, "blocker": blocker, "rows": rows, "verified_through_week": max(weeks), "retrieved_at": "2026-12-25T10:00:00+00:00",
            "attribution": "nflverse data (CC BY 4.0)"}


# LAC's own defense and its opponent (DEN) favor LAC on every indicator.
LAC_FAVORED = {"LAC": {"sacks": 3, "ints": 1, "frec": 1}, "CLE": {"sacks": 2, "ints": 1, "frec": 0},
               "DEN": {"sacks_suffered": 4, "pass_ints": 1, "fum_lost": 1}, "PIT": {"sacks_suffered": 2, "pass_ints": 1, "fum_lost": 0}}


def keys_of(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from keys_of(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_of(item)


# ---------------------------------------------------------------------------------------------------------------------------------------
# my_team.def_recommendation.v1 — PRELIMINARY experimental DEF rule. Browns DEF (CLE) starts; Chargers DEF (LAC) is on the bench.
# ---------------------------------------------------------------------------------------------------------------------------------------
from datetime import datetime, timezone  # noqa: E402

from services.defense_decision_comparison import PROJECTION_THRESHOLD_ID, RECOMMENDATION_CONTRACT_ID, recommend_defense, recommendation_summary  # noqa: E402

SEASON = 2026
REC_NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)  # 24 hours after GENERATED, before the Dec 27 kickoffs


def rview(team, name, *, season=SEASON, week=WEEK, **kwargs):
    view = def_view(team, name, **kwargs)
    view["projection"].update(season=season, week=week)
    return view


def cle(**kwargs):
    if "value" not in kwargs:
        kwargs.setdefault("value_range", {"low": 7.1, "high": 9.4})
    kwargs.setdefault("rank", 6)
    return rview("CLE", "Browns DEF", **kwargs)


def lac(**kwargs):
    if "value" not in kwargs:
        kwargs.setdefault("value_range", {"low": 6.8, "high": 8.9})
    kwargs.setdefault("rank", 9)
    return rview("LAC", "Chargers DEF", **kwargs)


def recommend(current, alternative, observed="default", *, schedule=SCHEDULE, now=REC_NOW, roster=None):
    return recommend_defense(current, alternative, defense_evidence=evidence(LAC_FAVORED) if observed == "default" else observed, schedule_rows=schedule,
                             season=SEASON, week=WEEK, now=now, roster_player_ids=roster)


def fams(result):
    return {family["key"]: family for family in result["families"]}


def assert_no_numeric_authority(result):
    assert not [key for key in keys_of(result) if any(part in key.lower() for part in FORBIDDEN_KEY_PARTS)]
    assert result["contract_id"] == RECOMMENDATION_CONTRACT_ID and result["evidence_level"] == "PRELIMINARY"
    assert "experimental" in result["label"]


def test_rec_overlap_with_cle_expert_edge_still_starts_lac_on_trend_and_matchup():
    current, alternative = cle(), lac()
    before = copy.deepcopy((current, alternative))
    result = recommend(current, alternative)
    families = fams(result)
    assert (current, alternative) == before
    assert (result["state"], result["action"], result["headline"]) == ("CHANGE", "START_ALTERNATIVE", "Start Chargers DEF")
    assert result["recommended"]["team"] == "LAC" and result["other"]["team"] == "CLE"
    assert result["votes"] == {"CURRENT": 1, "ALTERNATIVE": 2} and result["families_compared"] == 3
    assert families["FORECAST"]["inputs"]["projection"]["state"] == "OVERLAPPING" and families["FORECAST"]["vote"] == "CURRENT"
    assert (families["RECENT_TREND"]["vote"], families["MATCHUP"]["vote"]) == ("ALTERNATIVE", "ALTERNATIVE")
    assert any("Experts rank Browns DEF higher" in item and "DEF 6" in item for item in result["against"])
    assert any(item.startswith("Recent trend:") for item in result["supporting"]) and any(item.startswith("Opponent matchup:") for item in result["supporting"])
    assert any("1 evidence family favors Browns DEF" in item for item in result["uncertainty"])
    assert any("not a validated prediction model" in item for item in result["uncertainty"])
    assert POINTS_ALLOWED_MISSING in result["limitations"] and any("Past results" in item for item in result["limitations"])
    assert result["projection_usable"] is True and result["projection_threshold"]["id"] == PROJECTION_THRESHOLD_ID
    assert_no_numeric_authority(result)


def test_rec_forecast_counts_once_even_when_projection_and_rank_both_favor_cle():
    result = recommend(cle(value_range={"low": 9.5, "high": 11.0}), lac())
    families = fams(result)
    forecast = families["FORECAST"]
    assert forecast["state"] == "VOTE" and forecast["vote"] == "CURRENT" and "expert consensus agrees" in forecast["reason"]
    assert result["votes"] == {"CURRENT": 1, "ALTERNATIVE": 2} and result["state"] == "CHANGE" and result["recommended"]["team"] == "LAC"
    projection, expert = forecast["inputs"]["projection"], forecast["inputs"]["expert_consensus"]
    assert projection["state"] == "ORDERED" and projection["delta_range"] == {"low": -4.2, "high": -0.6} and projection["age_hours"] == 24.0
    assert (expert["current"], expert["alternative"], expert["rank_gap"]) == ("DEF 6", "DEF 9", 3)
    sacks = next(stat for stat in families["RECENT_TREND"]["stats"] if stat["stat"] == "sacks")
    measure = sacks["indicators"][0]
    assert measure["window"] == "recent" and measure["current"]["games"] == 4 and measure["current"]["weeks"] == [3, 4, 5, 6]
    assert (measure["current"]["value"], measure["alternative"]["value"]) == (2.0, 3.0)


def test_rec_forecast_cle_trend_lac_matchup_split_is_a_close_call_keeping_cle():
    split_matchup = {**LAC_FAVORED, "DEN": {"sacks_suffered": 4, "pass_ints": 0, "fum_lost": 0}, "PIT": {"sacks_suffered": 2, "pass_ints": 1, "fum_lost": 1}}
    result = recommend(cle(), lac(), evidence(split_matchup))
    families = fams(result)
    assert families["MATCHUP"]["state"] == "SPLIT" and families["MATCHUP"]["vote"] is None and families["MATCHUP"]["available"]
    assert result["votes"] == {"CURRENT": 1, "ALTERNATIVE": 1}
    assert (result["state"], result["action"], result["headline"]) == ("CLOSE_CALL", "KEEP_CURRENT", "Keep Browns DEF")
    assert result["recommended"]["team"] == "CLE" and "tie 1–1" in result["why"]


def test_rec_projection_and_expert_disagreeing_split_the_forecast_family():
    result = recommend(cle(value=7.0), lac(value=9.0))
    forecast = fams(result)["FORECAST"]
    assert forecast["state"] == "SPLIT" and forecast["vote"] is None and forecast["available"]
    assert forecast["favoring"]["ALTERNATIVE"] and forecast["favoring"]["CURRENT"]
    assert result["votes"] == {"CURRENT": 0, "ALTERNATIVE": 2} and result["state"] == "CHANGE"
    assert any("Forecast:" in item and "Experts rank Browns DEF" in item for item in result["against"])


@pytest.mark.parametrize("current_kwargs,alternative_kwargs,code", [
    ({"generated": "2026-12-17T12:00:00+00:00"}, {"generated": "2026-12-17T12:00:00+00:00"}, "PROJECTION_STALE"),
    ({"generated": "2026-12-21T11:00:00+00:00", "lock": {**OPEN, "kickoff_utc": "2026-12-21T10:00:00+00:00"}},
     {"generated": "2026-12-21T11:00:00+00:00"}, "PROJECTION_GENERATED_AFTER_KICKOFF"),
    ({"generated": "2026-12-22T12:00:00+00:00"}, {"generated": "2026-12-22T12:00:00+00:00"}, "PROJECTION_TIMESTAMP_FUTURE"),
    ({"generated": "not-a-time"}, {"generated": "not-a-time"}, "PROJECTION_TIMESTAMP_INVALID"),
    ({"week": WEEK - 1}, {"week": WEEK - 1}, "PROJECTION_WRONG_WEEK"),
    ({}, {"generated": "2026-12-20T13:00:00+00:00"}, "PROJECTION_BOARD_MISMATCH"),
])
def test_rec_unusable_projection_sits_out_and_the_rest_still_decides(current_kwargs, alternative_kwargs, code):
    result = recommend(cle(value_range={"low": 9.5, "high": 11.0}, **current_kwargs), lac(**alternative_kwargs))
    projection = fams(result)["FORECAST"]["inputs"]["projection"]
    assert projection["usable"] is False and projection["leans"] == "NONE" and projection["blocker"] == code
    assert result["projection_usable"] is False
    assert fams(result)["FORECAST"]["vote"] == "CURRENT"  # expert consensus alone
    assert result["state"] == "CHANGE" and result["recommended"]["team"] == "LAC"
    assert any("Weekly projection sat out" in item for item in result["uncertainty"])


@pytest.mark.parametrize("observed", [
    evidence(LAC_FAVORED, currency="NOT_CURRENT", blocker="TEAM_DEFENSE_STALE", reason="Stored statistics end before Week 14."),
    {"currency": "UNAVAILABLE", "reason": "No stored team-defense statistics."},
    None,
])
def test_rec_stale_or_missing_observed_evidence_sits_out_and_limits_the_call(observed):
    result = recommend(cle(), lac(), observed)
    families = fams(result)
    assert families["RECENT_TREND"]["state"] == families["MATCHUP"]["state"] == "SAT_OUT"
    assert result["families_compared"] == 1 and result["votes"] == {"CURRENT": 1, "ALTERNATIVE": 0}
    assert (result["state"], result["action"], result["recommended"]["team"]) == ("LIMITED", "KEEP_CURRENT", "CLE")


def test_rec_one_even_family_with_observed_families_sat_out_is_limited():
    # Overlapping projection and no ranks: the forecast family has data but is even (compared, no vote); observed families sit out.
    result = recommend(cle(rank=None), lac(rank=None), evidence(LAC_FAVORED, currency="NOT_CURRENT"))
    assert fams(result)["FORECAST"]["state"] == "NO_ORDER" and fams(result)["FORECAST"]["available"]
    assert result["families_compared"] == 1 and result["state"] == "LIMITED" and result["recommended"]["team"] == "CLE"
    assert "only 1 evidence family had usable data" in result["why"]


def test_rec_no_usable_family_is_limited():
    result = recommend(cle(rank=None, generated="2026-12-01T12:00:00+00:00"), lac(rank=None, generated="2026-12-01T12:00:00+00:00"), None)
    assert result["families_compared"] == 0 and result["state"] == "LIMITED" and "no evidence family had usable data" in result["why"]


@pytest.mark.parametrize("current_kwargs,alternative_kwargs,roster,code", [
    ({"lock": {"state": "LOCKED", "label": "Locked", "kickoff_utc": "2026-12-20T18:00:00+00:00"}}, {}, None, "GAME_LOCKED"),
    ({}, {"lock": {"state": "LOCKED", "label": "Locked", "kickoff_utc": "2026-12-20T18:00:00+00:00"}}, None, "GAME_LOCKED"),
    ({}, {"lock": {"state": "BYE", "label": "Bye", "no_game": True}}, None, "PLAYER_ON_BYE"),
    ({"lock": {"state": "LOCK_UNVERIFIED", "label": "Unverified", "reason": "no schedule"}}, {}, None, "LOCK_UNVERIFIED"),
    ({}, {"lock": {"state": "NOT_APPLICABLE", "label": "n/a"}}, None, "KICKOFF_UNVERIFIED"),
    ({"availability": "UNAVAILABLE"}, {}, None, "CURRENT_STARTER_UNAVAILABLE"),
    ({}, {"availability": "UNAVAILABLE"}, None, "ALTERNATIVE_UNAVAILABLE"),
    ({}, {"identity": "UNRESOLVED"}, None, "IDENTITY_UNRESOLVED"),
    ({}, {"blocker": "PROJECTION_IDENTITY_CONFLICT"}, None, "IDENTITY_CONFLICT"),
    ({}, {"blocker": "PROVIDER_AVAILABILITY_CONFLICT"}, None, "CONTRADICTORY_EVIDENCE"),
    ({}, {}, ["CLE"], "ALTERNATIVE_NOT_ROSTERED"),
])
def test_rec_hard_gates_fail_closed_with_neutral_wording(current_kwargs, alternative_kwargs, roster, code):
    current = cle(**current_kwargs)
    result = recommend(current, lac(**alternative_kwargs), roster=roster)
    assert (result["state"], result["blocker"], result["action"], result["headline"], result["recommended"]) == ("BLOCKED", code, "NONE", None, None)
    assert result["families"] == [] and result["votes"] == {"CURRENT": 0, "ALTERNATIVE": 0}
    assert result["why"].startswith("No experimental DEF recommendation:") and "stays" not in result["why"] and "Keep" not in result["why"]
    starter_gate = bool(current_kwargs)
    assert bool(result["alternatives_gated"]) is not starter_gate  # starter gates stop before alternatives; alternative gates list the reason
    assert_no_numeric_authority(result)


def test_rec_uncertain_availability_is_evidence_against_not_a_block():
    result = recommend(cle(), lac(availability="UNCERTAIN"))
    assert result["state"] == "CHANGE" and any("Chargers DEF availability is uncertain" in item for item in result["against"])


def test_rec_only_one_defense_is_not_applicable():
    result = recommend(cle(), None)
    assert result["state"] == "NOT_APPLICABLE" and result["action"] == "NONE" and result["families"] == []


def gives(early, late):
    return lambda week: {"sacks_suffered": 0, "pass_ints": early if week <= 2 else late, "fum_lost": 0}


@pytest.mark.parametrize("den,pit,giveaways_lean,family", [
    (gives(2, 0), gives(0, 1), "CURRENT", ("SPLIT", None)),          # season even (0.67 each), last 4 favors CLE → 1 stat each: split family
    (gives(3, 0), gives(0, 1), "SPLIT", ("VOTE", "ALTERNATIVE")),    # windows disagree → the stat is split and casts nothing; LAC leads 1–0
])
def test_rec_matchup_counts_each_statistic_once_across_windows(den, pit, giveaways_lean, family):
    def with_sacks(fn, sacks):
        return lambda week: {**fn(week), "sacks_suffered": sacks}
    stats = {**LAC_FAVORED, "DEN": with_sacks(den, 4), "PIT": with_sacks(pit, 2)}
    matchup = fams(recommend(cle(), lac(), evidence(stats)))["MATCHUP"]
    leans = {stat["stat"]: stat["lean"] for stat in matchup["stats"]}
    assert leans == {"sacks_allowed": "ALTERNATIVE", "giveaways": giveaways_lean}
    windows = [item["favors"] for stat in matchup["stats"] for item in stat["indicators"]]
    assert windows.count("ALTERNATIVE") >= 2  # by windows LAC would lead 2–1 or 3–1; per statistic each stat counts once
    assert (matchup["state"], matchup["vote"]) == family
    assert sum(matchup["stat_tally"].values()) == 2


# --- integration with build_lineup_decision -------------------------------------------------------------------------------------------
CLE_FAVORED = {"LAC": LAC_FAVORED["CLE"], "CLE": LAC_FAVORED["LAC"], "DEN": LAC_FAVORED["PIT"], "PIT": LAC_FAVORED["DEN"]}


def real_inputs(*, cle_locked=False, cle_bye=False, extra_def=False, observed=LAC_FAVORED, second_qb=False, two_def_slots=False):
    from datetime import timedelta
    from test_lineup_projection_foundation import (DEF_LINE, FRESH_HEALTH, LEAGUE_SCORING, NOW, QB_LINE, build_roster_game_locks,
                                                   evidence as provider_evidence, game, league_settings_contract, roster_row)
    rows = [roster_row("Q1", "QB", slot="QB", index=0, team="KC"), roster_row("CLE", "DEF", slot="DEF", index=1, team="CLE"),
            roster_row("LAC", "DEF", team="LAC")]
    rows[1]["player"], rows[2]["player"] = "Browns DEF", "Chargers DEF"
    positions = ["QB", "DEF", "BN"]
    schedule = [game("KC", "BUF"), game("LAC", "DEN")]
    if cle_bye:
        rows[1]["is_bye"] = True  # verified bye: CLE has no game in the week's schedule
    else:
        schedule.append(game("PIT", "CLE", kickoff=NOW - timedelta(hours=1)) if cle_locked else game("PIT", "CLE"))
    projections = {
        "Q1": provider_evidence(sleeper_id="Q1", provider_position="QB", provider_team="KC", gsis_id="00-0000009", stat_line=dict(QB_LINE), projected_ppg=20.0),
        "CLE": provider_evidence(sleeper_id="CLE", provider_position="DST", provider_team="CLE", gsis_id="DST-CLE", stat_line={**DEF_LINE, "defSacks": 3.0}, projected_ppg=9.0),
        "LAC": provider_evidence(sleeper_id="LAC", provider_position="DST", provider_team="LAC", gsis_id="DST-LAC", stat_line=dict(DEF_LINE), projected_ppg=7.0)}
    if extra_def:
        rows.append(roster_row("NYJ", "DEF", team="NYJ"))
        rows[-1]["player"] = "Jets DEF"
        schedule.append(game("NYJ", "MIA"))
        projections["NYJ"] = provider_evidence(sleeper_id="NYJ", provider_position="DST", provider_team="NYJ", gsis_id="DST-NYJ", stat_line=dict(DEF_LINE), projected_ppg=7.0)
    if second_qb:
        rows[0]["weekly_score"] = rows[0]["weekly_baseline"] = 10.0
        rows.append(roster_row("Q2", "QB", team="BUF"))
        rows[-1]["weekly_score"] = rows[-1]["weekly_baseline"] = 25.0
        projections["Q2"] = provider_evidence(sleeper_id="Q2", provider_position="QB", provider_team="BUF", gsis_id="00-0000010", stat_line=dict(QB_LINE), projected_ppg=20.0)
    if two_def_slots:
        positions = ["QB", "DEF", "DEF", "BN"]
        rows[2].update(sleeper_current_starter=True, sleeper_lineup_slot="DEF", sleeper_lineup_index=2)
        rows.append(roster_row("NYJ", "DEF", team="NYJ"))
        rows[-1]["player"] = "Jets DEF"
        schedule.append(game("NYJ", "MIA"))
    locks = build_roster_game_locks(rows, schedule_rows=schedule, season=2026, week=10, now=NOW, max_age_seconds=86400)
    kwargs = dict(league_settings=league_settings_contract({"roster_positions": positions, "scoring_settings": LEAGUE_SCORING}),
                  team_health=FRESH_HEALTH, season=2026, week=10, game_locks=locks, scoring_settings=LEAGUE_SCORING, now=NOW,
                  provider_projections={"state": "AVAILABLE", "blockers": [], "players": projections})
    stats = [stat_row(week, team, **values) for team, values in observed.items() for week in range(1, 7)]
    stats += [stat_row(week, team, sacks=1, sacks_suffered=1) for team in ("NYJ", "MIA") for week in range(1, 7)]
    defense = {"evidence": {"currency": "CURRENT", "reason": "Current.", "rows": stats, "verified_through_week": 9, "attribution": "nflverse data (CC BY 4.0)"},
               "schedule_rows": [{"week": 10, "home_team": "LAC", "away_team": "DEN"}, {"week": 10, "home_team": "PIT", "away_team": "CLE"},
                                 {"week": 10, "home_team": "NYJ", "away_team": "MIA"}]}
    return rows, kwargs, defense, schedule, NOW


def def_slot(lineup):
    return next(slot for slot in lineup["slots"] if slot["eligible_positions"] == ["DEF"])


def test_integration_none_is_identical_and_supplied_only_changes_the_def_slot():
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs()
    baseline = build_lineup_decision(copy.deepcopy(rows), **kwargs)
    assert build_lineup_decision(copy.deepcopy(rows), defense_evidence=None, **kwargs) == baseline
    assert "defense_recommendation" not in str(baseline) and "DEFENSE_EVIDENCE" not in str(baseline)
    assert def_slot(baseline)["basis"] == "CURRENT_KEPT" and def_slot(baseline)["recommended"]["player_id"] == "CLE"
    supplied = build_lineup_decision(copy.deepcopy(rows), defense_evidence=defense, **kwargs)
    qb = [slot for slot in supplied["slots"] if slot["slot"] == "QB"]
    assert qb == [slot for slot in baseline["slots"] if slot["slot"] == "QB"]
    assert supplied["players"] == baseline["players"]
    qb_snapshots = [item for item in supplied["forward_validation"]["snapshots"] if item["decision_subject"] == "sleeper:Q1"]
    qb_baseline = [item for item in baseline["forward_validation"]["snapshots"] if item["decision_subject"] == "sleeper:Q1"]
    # The QB's own decision evidence is identical; only the copied lineup-level context ("lineup": overall state) reflects the decided DEF slot.
    strip = lambda item: {key: value for key, value in item["decision_output"].items() if key != "lineup"}  # noqa: E731
    assert [strip(item) for item in qb_snapshots] == [strip(item) for item in qb_baseline] and "defense_recommendation" not in strip(qb_snapshots[0])


def test_integration_lac_recommendation_is_the_slot_decision_and_flows_to_changes_and_snapshots():
    from services.lineup_decision_intelligence import build_lineup_decision
    from services.lineup_forward_validation import review_lineup_snapshots, sleeper_actual_points
    rows, kwargs, defense, schedule, now = real_inputs()
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    recommendation = slot["defense_recommendation"]
    assert recommendation["state"] == "CHANGE" and recommendation["applied"] is True and recommendation["votes"] == {"CURRENT": 0, "ALTERNATIVE": 2}
    assert fams(recommendation)["FORECAST"]["state"] == "NO_ORDER"  # overlapping ranges, no consensus requested
    assert (slot["status"], slot["basis"], slot["recommended"]["player_id"], slot["outgoing"]["player_id"]) == ("CHANGE", "DEFENSE_EVIDENCE", "LAC", "CLE")
    assert slot["decision_confidence"]["state"] == "PRELIMINARY" and slot["drivers"] == ["DEFENSE_EVIDENCE_DRIVEN"]
    assert slot["why"].startswith("Start Chargers DEF over Browns DEF (PRELIMINARY, experimental rule)")
    assert any(item["domain"] == "DEFENSE_EVIDENCE" for item in slot["evidence_used"])
    assert [(change["start"]["player_id"], change["sit"]["player_id"]) for change in lineup["changes"]] == [("LAC", "CLE")]
    assert {item["slot"]: item["player_id"] for item in lineup["recommended_lineup"]}["DEF"] == "LAC"
    assert [item["player_id"] for item in lineup["bench"]] == ["CLE"]
    assert_no_numeric_authority(recommendation)
    snapshots = {item["decision_subject"]: item for item in lineup["forward_validation"]["snapshots"]}
    for subject in ("sleeper:LAC", "sleeper:CLE"):
        output = snapshots[subject]["decision_output"]
        assert output["defense_recommendation"]["recommended_team"] == "LAC" and output["defense_recommendation"]["projection_usable"] is True
        assert output["defense_recommendation"]["family_votes"]["RECENT_TREND"] == {"state": "VOTE", "vote": "ALTERNATIVE"}
    assert snapshots["sleeper:LAC"]["decision_output"]["slot_basis"] == "DEFENSE_EVIDENCE"
    stored = [{**item, "snapshot_id": f"s-{index}"} for index, item in enumerate(lineup["forward_validation"]["snapshots"])]
    final = [{**row, "result": 7, "source": row["source"]} for row in schedule]
    review = review_lineup_snapshots(stored, actual_points=sleeper_actual_points([{"roster_id": 1, "players_points": {"LAC": 12.0, "CLE": 3.0, "Q1": 20.0}}]),
                                     schedule_rows=final, season=2026, week=10)
    by_player = {row["player_id"]: row for row in review["players"]}
    assert (by_player["LAC"]["actual"]["points"], by_player["CLE"]["actual"]["points"]) == (12.0, 3.0)
    assert by_player["LAC"]["defense_recommendation"]["recommended_team"] == "LAC" and by_player["CLE"]["slot_basis"] is None
    assert "defense_recommendation" not in by_player["Q1"]


def test_integration_supported_or_pinned_slots_are_never_overridden():
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs()
    rows[1]["weekly_score"] = rows[1]["weekly_baseline"] = 8.0  # CLE now has a supported weekly value
    rows[2]["weekly_score"] = rows[2]["weekly_baseline"] = 6.0
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    assert slot["basis"] == "SUPPORTED_VALUE" and slot["recommended"]["player_id"] == "CLE"
    assert slot["defense_recommendation"]["state"] == "NOT_APPLIED" and slot["defense_recommendation"]["applied"] is False
    assert lineup["changes"] == []
    rows, kwargs, defense, _, _ = real_inputs(cle_locked=True)
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    assert slot["basis"] == "LOCKED" and slot["recommended"]["player_id"] == "CLE" and lineup["changes"] == []
    assert slot["defense_recommendation"]["state"] == "BLOCKED" and slot["defense_recommendation"]["blocker"] == "GAME_LOCKED"
    assert slot["defense_recommendation"]["applied"] is False


def test_integration_template_shows_the_preliminary_def_recommendation():
    from services.lineup_decision_intelligence import build_lineup_decision, lineup_reconciliation_view
    from test_ux5_lineup_route_contract import render_team_page
    rows, kwargs, defense, _, _ = real_inputs()
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    html = render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup))
    assert "Recommendation (PRELIMINARY, experimental rule):</strong> Start Chargers DEF" in html
    assert "Evidence families, magnitudes and sample sizes" in html and "Uncertainty:" in html and "Supporting evidence:" in html
    assert "experimental rule" not in render_team_page()


# --- review-round additions -------------------------------------------------------------------------------------------------------------
from datetime import timedelta  # noqa: E402

LAC_EVEN_TREND = {**LAC_FAVORED, "LAC": LAC_FAVORED["CLE"]}  # both defenses' own stats equal; matchup still favors LAC
ALL_EVEN = {**LAC_EVEN_TREND, "DEN": LAC_FAVORED["PIT"]}       # every observed statistic equal


def iso(moment):
    return moment.isoformat()


def test_rec_72_hour_boundary_is_used_and_one_second_more_sits_out():
    exact = iso(REC_NOW - timedelta(hours=72))
    used = fams(recommend(cle(generated=exact), lac(generated=exact)))["FORECAST"]["inputs"]["projection"]
    assert used["usable"] is True and used["blocker"] is None and used["age_hours"] == 72.0
    late = iso(REC_NOW - timedelta(hours=72, seconds=1))
    stale = fams(recommend(cle(generated=late), lac(generated=late)))["FORECAST"]["inputs"]["projection"]
    assert stale["usable"] is False and stale["blocker"] == "PROJECTION_STALE"
    assert "72 h 00 min 01 s old" in stale["reason"] and "72.0 hours" not in stale["reason"]


def test_rec_single_vote_is_a_close_call_not_a_change():
    # Forecast even (overlap, no ranks), recent trend even, matchup favors LAC: 1–0 with 3 families compared.
    result = recommend(cle(rank=None), lac(rank=None), evidence(LAC_EVEN_TREND))
    assert [family["state"] for family in result["families"]] == ["NO_ORDER", "NO_ORDER", "VOTE"]
    assert result["votes"] == {"CURRENT": 0, "ALTERNATIVE": 1} and result["families_compared"] == 3 and result["families_voting"] == 1
    assert (result["state"], result["action"], result["recommended"]["team"]) == ("CLOSE_CALL", "KEEP_CURRENT", "CLE")
    assert "only one evidence family voted, for Chargers DEF" in result["why"]


def test_rec_all_families_even_are_compared_and_even():
    result = recommend(cle(rank=None), lac(rank=None), evidence(ALL_EVEN))
    assert [family["state"] for family in result["families"]] == ["NO_ORDER"] * 3 and all(family["available"] for family in result["families"])
    assert result["families_compared"] == 3 and result["state"] == "CLOSE_CALL"
    assert "3 evidence families were compared and none separated the two defenses" in result["why"] and "only 0" not in result["why"]
    assert all(family["reason"].startswith("Compared and even") for family in result["families"])


NYJ_SCHEDULE = [*SCHEDULE, {"week": WEEK, "home_team": "NYJ", "away_team": "MIA"}, {"week": WEEK, "home_team": "LV", "away_team": "KC"}]


def nyj(**kwargs):
    kwargs.setdefault("value_range", {"low": 10.0, "high": 12.0})
    kwargs.setdefault("rank", 3)
    return rview("NYJ", "Jets DEF", **kwargs)


def lv(**kwargs):
    if "value" not in kwargs:
        kwargs.setdefault("value_range", {"low": 6.8, "high": 8.9})
    kwargs.setdefault("rank", 9)
    return rview("LV", "Raiders DEF", **kwargs)


def test_rec_three_defenses_picks_the_evidence_best_not_the_projection_best():
    # Jets DEF projects and ranks best but its trend and matchup favor the starter; Chargers DEF wins two families.
    stats = {**LAC_FAVORED, "NYJ": {"sacks": 1, "ints": 0, "frec": 0}, "MIA": {"sacks_suffered": 1, "pass_ints": 0, "fum_lost": 0}}
    result = recommend_defense(cle(), [nyj(), lac()], defense_evidence=evidence(stats), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK, now=REC_NOW)
    rows = {row["team"]: row for row in result["alternatives_evaluated"]}
    assert rows["NYJ"]["state"] == "KEEP" and rows["NYJ"]["votes"] == {"CURRENT": 2, "ALTERNATIVE": 1}
    assert rows["LAC"]["state"] == "CHANGE" and rows["LAC"]["votes"] == {"CURRENT": 1, "ALTERNATIVE": 2}
    assert (result["state"], result["headline"], result["recommended"]["team"]) == ("CHANGE", "Start Chargers DEF", "LAC")
    assert result["selection"]["state"] == "ONLY_QUALIFYING" and len(result["alternatives_evaluated"]) == 2
    assert_no_numeric_authority(result)


def test_rec_three_defenses_with_a_gated_alternative_lists_the_reason():
    result = recommend_defense(cle(), [nyj(availability="UNAVAILABLE"), lac()], defense_evidence=evidence(LAC_FAVORED), schedule_rows=NYJ_SCHEDULE,
                               season=SEASON, week=WEEK, now=REC_NOW)
    assert result["recommended"]["team"] == "LAC" and [row["team"] for row in result["alternatives_evaluated"]] == ["LAC"]
    assert result["alternatives_gated"][0]["team"] == "NYJ" and result["alternatives_gated"][0]["blocker"] == "ALTERNATIVE_UNAVAILABLE"


def test_rec_two_tied_qualifying_alternatives_without_a_decisive_head_to_head_keep_the_starter():
    stats = {**LAC_FAVORED, "LV": LAC_FAVORED["LAC"], "KC": LAC_FAVORED["DEN"]}
    result = recommend_defense(cle(), [lac(), lv()], defense_evidence=evidence(stats), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK, now=REC_NOW)
    assert [row["state"] for row in result["alternatives_evaluated"]] == ["CHANGE", "CHANGE"]
    assert result["selection"]["state"] == "TIED" and result["selection"]["head_to_head"]["decisive"] is False
    assert (result["state"], result["action"], result["recommended"]["team"]) == ("CLOSE_CALL", "KEEP_CURRENT", "CLE")
    assert "Chargers DEF and Raiders DEF each qualify" in result["why"]


def test_rec_two_tied_qualifying_alternatives_go_head_to_head():
    # Raiders DEF has more sacks than Chargers DEF and faces a more turnover-prone offense: both beat Browns 2–1, Raiders wins the duel 2–0.
    stats = {**LAC_FAVORED, "LV": {"sacks": 4, "ints": 1, "frec": 1}, "KC": {"sacks_suffered": 5, "pass_ints": 2, "fum_lost": 1}}
    result = recommend_defense(cle(), [lac(), lv()], defense_evidence=evidence(stats), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK, now=REC_NOW)
    assert [row["vote_margin"] for row in result["alternatives_evaluated"]] == [1, 1]
    duel = result["selection"]["head_to_head"]
    assert duel["decisive"] is True and duel["votes"] == {"Chargers DEF": 0, "Raiders DEF": 2}
    assert (result["selection"]["state"], result["state"], result["recommended"]["team"]) == ("HEAD_TO_HEAD", "CHANGE", "LV")


def test_integration_full_lineup_keep_is_the_slot_decision():
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs(observed=CLE_FAVORED)
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    assert slot["defense_recommendation"]["state"] == "KEEP" and slot["defense_recommendation"]["applied"] is True
    assert (slot["basis"], slot["status"], slot["recommended"]["player_id"]) == ("DEFENSE_EVIDENCE", "STABLE", "CLE")
    assert slot["why"].startswith("Keep Browns DEF (PRELIMINARY, experimental rule)") and slot["decision_confidence"]["state"] == "PRELIMINARY"
    assert lineup["changes"] == [] and "supported" not in lineup["summary"]["action"].lower()


def test_integration_summary_wording_for_one_def_change_and_def_plus_supported_change():
    from services.lineup_decision_intelligence import build_lineup_decision, lineup_reconciliation_view
    from test_ux5_lineup_route_contract import render_team_page
    rows, kwargs, defense, _, _ = real_inputs()
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot, summary = def_slot(lineup), lineup["summary"]
    assert slot["status_label"] == "Preliminary change (experimental DEF rule)" and slot["attention_reasons"][0] == "Preliminary change (experimental DEF rule)"
    assert summary["action"] == "START Chargers DEF over Browns DEF (PRELIMINARY, experimental)"
    assert "supported" not in summary["why"].lower() and lineup["changes"][0]["evidence_label"] == "(PRELIMINARY, experimental)"
    html = render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup))
    # Live hero surfaces (the legacy Proposed Changes cards sit in a disabled `{% if false %}` block and never render).
    assert "<h2>START Chargers DEF over Browns DEF (PRELIMINARY, experimental)" in html
    assert "<li><strong>START Chargers DEF (PRELIMINARY, experimental)" in html
    rows, kwargs, defense, _, _ = real_inputs(second_qb=True)
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    why = lineup["summary"]["why"]
    assert why.startswith("2 lineup changes (1 supported, 1 PRELIMINARY from the experimental DEF rule): ")
    assert "START Chargers DEF over Browns DEF (PRELIMINARY, experimental)" in why and "START PQ2 over PQ1;" in why
    labels = {change["start"]["player_id"]: change.get("evidence_label") for change in lineup["changes"]}
    assert labels == {"Q2": None, "LAC": "(PRELIMINARY, experimental)"}


def test_integration_starter_on_bye_never_says_keep_or_stays():
    from services.lineup_decision_intelligence import build_lineup_decision, lineup_reconciliation_view
    from test_ux5_lineup_route_contract import render_team_page
    rows, kwargs, defense, _, _ = real_inputs(cle_bye=True, extra_def=True)
    baseline = def_slot(build_lineup_decision(copy.deepcopy(rows), **kwargs))
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    recommendation = slot["defense_recommendation"]
    assert (recommendation["state"], recommendation["action"], recommendation["headline"], recommendation["blocker"]) == ("BLOCKED", "NONE", None, "PLAYER_ON_BYE")
    # The engine's own REPLACEMENT_REQUIRED decision is untouched; the neutral note is appended after the engine's text.
    assert (slot["status"], slot["basis"], slot["recommended"]) == (baseline["status"], baseline["basis"], baseline["recommended"]) == ("REPLACEMENT_REQUIRED", "UNRESOLVED", None)
    assert slot["why"] == baseline["why"] + " " + recommendation["why"]
    html = render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup))
    for text in (recommendation["why"], slot["why"], html):
        assert "Keep Browns DEF" not in text and "Browns DEF stays" not in text
    assert "stays" not in recommendation["why"] and "No experimental DEF recommendation" in html


def test_integration_two_def_slots_are_not_applied():
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs(two_def_slots=True)
    baseline = build_lineup_decision(copy.deepcopy(rows), **kwargs)
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    def_slots = [slot for slot in lineup["slots"] if slot["eligible_positions"] == ["DEF"]]
    assert len(def_slots) == 2 and all(slot["defense_recommendation"]["state"] == "NOT_APPLIED" for slot in def_slots)
    assert all("exactly one DEF-only slot" in slot["defense_recommendation"]["why"] for slot in def_slots)
    assert lineup["changes"] == baseline["changes"] and lineup["recommended_lineup"] == baseline["recommended_lineup"]


def test_integration_evaluation_error_is_logged_and_fails_closed(monkeypatch, caplog):
    import services.lineup_decision_intelligence as engine
    rows, kwargs, defense, _, _ = real_inputs()
    baseline = engine.build_lineup_decision(copy.deepcopy(rows), **kwargs)

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(engine, "recommend_defense", boom)
    lineup = engine.build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    assert slot["defense_recommendation"]["state"] == "UNAVAILABLE" and slot["defense_recommendation"]["action"] == "NONE"
    assert (slot["basis"], slot["recommended"]["player_id"]) == (def_slot(baseline)["basis"], "CLE") and lineup["changes"] == baseline["changes"]
    assert "could not be evaluated" in caplog.text


def test_team_route_with_injected_evidence_and_one_rostered_def_renders_no_card(monkeypatch):
    # The route harness rosters exactly one DEF (adding a bench DEF would need a harness rewrite), so the rule is NOT_APPLICABLE:
    # the injection path runs through team_lineup_state without breaking /team, and no DEF card is rendered.
    import test_ux2_team_route_matrix as route
    app = route.make_app(monkeypatch, route.health_payload())
    app.config["TEAM_DEFENSE_RECOMMENDATION_EVIDENCE"] = {"evidence": {"currency": "NOT_CURRENT", "reason": "Fixture: statistics not current."},
                                                          "schedule_rows": []}
    response = app.test_client().get("/team")
    assert response.status_code == 200
    assert "Recommendation (PRELIMINARY, experimental rule):" not in response.get_data(as_text=True)


def test_integration_every_rostered_bench_def_is_evaluated_and_listed():
    from services.lineup_decision_intelligence import build_lineup_decision, lineup_reconciliation_view
    from test_ux5_lineup_route_contract import render_team_page
    rows, kwargs, defense, _, _ = real_inputs(extra_def=True)
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    recommendation = def_slot(lineup)["defense_recommendation"]
    assert sorted(row["team"] for row in recommendation["alternatives_evaluated"]) == ["LAC", "NYJ"]
    assert recommendation["state"] == "CHANGE" and recommendation["recommended"]["team"] == "LAC"
    html = render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup))
    assert "Alternatives evaluated:" in html and all(row["result"] in html for row in recommendation["alternatives_evaluated"])


# --- multiple-defense wording/data cleanup ----------------------------------------------------------------------------------------------
BENCH_NAMES = ("Chargers DEF", "Raiders DEF", "Jets DEF")


def assert_no_bench_keep(result):
    texts = [result["why"], result["reason"], result.get("headline") or "", *result["supporting"], *result["against"], *result["uncertainty"],
             (result.get("selection") or {}).get("head_to_head") and result["selection"]["head_to_head"]["reason"] or ""]
    for text in texts:
        for name in BENCH_NAMES:
            assert f"{name} stays" not in text and f"Keep {name}" not in text, text


def test_head_to_head_decided_names_the_winner_and_never_keeps_a_bench_defense():
    stats = {**LAC_FAVORED, "LV": {"sacks": 4, "ints": 1, "frec": 1}, "KC": {"sacks_suffered": 5, "pass_ints": 2, "fum_lost": 1}}
    result = recommend_defense(cle(), [lac(), lv()], defense_evidence=evidence(stats), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK, now=REC_NOW)
    duel = result["selection"]["head_to_head"]
    assert duel["reason"].startswith("Head-to-head between Chargers DEF and Raiders DEF: Raiders DEF by 2–0 evidence families")
    assert (result["state"], result["headline"], result["recommended"]["team"], result["other"]["team"]) == ("CHANGE", "Start Raiders DEF", "LV", "CLE")
    assert_no_bench_keep(result)


def test_head_to_head_undecided_keeps_the_real_starter_with_decision_level_top_fields():
    stats = {**LAC_FAVORED, "LV": LAC_FAVORED["LAC"], "KC": LAC_FAVORED["DEN"]}
    result = recommend_defense(cle(), [lac(), lv()], defense_evidence=evidence(stats), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK, now=REC_NOW)
    duel = result["selection"]["head_to_head"]
    assert duel["decisive"] is False and "did not separate them" in duel["reason"] and "Browns DEF (your starter) stays as a close call" in duel["reason"]
    assert (result["state"], result["action"], result["headline"], result["selection"]["state"]) == ("CLOSE_CALL", "KEEP_CURRENT", "Keep Browns DEF", "TIED")
    assert result["recommended"]["team"] == "CLE" and result["other"] is None and result["alternative"] is None
    # Top-level counts are not the first finalist's; per-alternative votes live only in alternatives_evaluated.
    assert result["votes"] is None and result["families"] == [] and result["families_compared"] is None
    assert [row["votes"] for row in result["alternatives_evaluated"]] == [{"CURRENT": 1, "ALTERNATIVE": 2}] * 2
    assert_no_bench_keep(result)
    summary = recommendation_summary(result)
    assert summary["votes"] == {} and summary["family_votes"] == {} and summary["recommended_team"] == "CLE" and summary["other_team"] is None
    assert summary["selection_state"] == "TIED" and [row["state"] for row in summary["alternatives"]] == ["CHANGE", "CHANGE"]


def test_three_way_tie_keeps_starter_with_distinct_other_and_alternative():
    stats = {**LAC_FAVORED, "LV": LAC_FAVORED["LAC"], "KC": LAC_FAVORED["DEN"], "NYJ": LAC_FAVORED["LAC"], "MIA": LAC_FAVORED["DEN"]}
    jets = nyj(value_range={"low": 6.8, "high": 8.9}, rank=9)
    result = recommend_defense(cle(), [lac(), lv(), jets], defense_evidence=evidence(stats), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK, now=REC_NOW)
    assert result["selection"]["state"] == "TIED" and result["selection"]["head_to_head"] is None and len(result["selection"]["finalists"]) == 3
    assert result["recommended"]["team"] == "CLE" and result["other"] is None and result["alternative"] is None
    assert result["other"] != result["recommended"]
    assert "Chargers DEF, Raiders DEF and Jets DEF each qualify" in result["why"] and "exactly two finalists" in result["why"]
    assert_no_bench_keep(result)
    assert_no_numeric_authority(result)


def test_projection_age_keeps_exact_seconds_beyond_the_limit():
    late = iso(REC_NOW - timedelta(hours=72, seconds=1))
    stale = fams(recommend(cle(generated=late), lac(generated=late)))["FORECAST"]["inputs"]["projection"]
    assert stale["age_seconds"] == 72 * 3600 + 1 and stale["usable"] is False
    exact = iso(REC_NOW - timedelta(hours=72))
    assert fams(recommend(cle(generated=exact), lac(generated=exact)))["FORECAST"]["inputs"]["projection"]["age_seconds"] == 72 * 3600


# --- CLOSE_CALL is applied like KEEP; LIMITED stays attach-only; neutral head-to-head state -------------------------------------------
def test_integration_close_call_is_applied_as_a_preliminary_keep_in_lineup_and_snapshot():
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs(observed=LAC_EVEN_TREND)  # forecast even, trend even, matchup favors LAC: 1–0
    baseline = build_lineup_decision(copy.deepcopy(rows), **kwargs)
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    recommendation = slot["defense_recommendation"]
    assert (recommendation["state"], recommendation["applied"], recommendation["families_compared"]) == ("CLOSE_CALL", True, 3)
    assert (slot["status"], slot["status_label"], slot["basis"], slot["recommended"]["player_id"]) == ("STABLE", "Stable", "DEFENSE_EVIDENCE", "CLE")
    confidence = slot["decision_confidence"]
    assert confidence["state"] == "PRELIMINARY"
    assert confidence["reason"].startswith("Close call under the experimental DEF rule: 3 families compared, votes 1–0 for the alternative; keeping Browns DEF.")
    assert slot["why"].startswith("Close call, Browns DEF stays (PRELIMINARY, experimental rule)")
    assert lineup["changes"] == baseline["changes"] == []
    assert [item["player_id"] for item in lineup["recommended_lineup"]] == [item["player_id"] for item in baseline["recommended_lineup"]]
    assert {item["slot"]: (item["basis"], item["status"]) for item in lineup["recommended_lineup"]}["DEF"] == ("DEFENSE_EVIDENCE", "STABLE")
    # Honest lineup-level wording: nothing supported favors a change; the DEF keep is never described as supported.
    assert "supported" not in lineup["summary"]["action"].lower()
    assert lineup["summary"]["why"] == "No supported evidence favors a change to your current Sleeper lineup."
    output = {item["decision_subject"]: item for item in lineup["forward_validation"]["snapshots"]}["sleeper:CLE"]["decision_output"]
    assert output["slot_basis"] == "DEFENSE_EVIDENCE" and output["defense_recommendation"]["state"] == "CLOSE_CALL"
    assert output["defense_recommendation"]["applied"] is True and "PRELIMINARY" in str(output)
    # Non-DEF slots are byte-identical.
    assert [s for s in lineup["slots"] if s["slot"] != "DEF"] == [s for s in baseline["slots"] if s["slot"] != "DEF"]


@pytest.mark.parametrize("observed", ["CLE_FAVORED", "LAC_EVEN_TREND"])
def test_team_page_renders_applied_def_keep_and_close_call_outside_supported_calls(observed):
    # Regression: an applied DEF keep/close call is STABLE without a best_alternative and once crashed "Closest supported calls".
    from services.lineup_decision_intelligence import build_lineup_decision, lineup_reconciliation_view
    from test_ux5_lineup_route_contract import render_team_page
    rows, kwargs, defense, _, _ = real_inputs(observed=globals()[observed])
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    assert def_slot(lineup)["basis"] == "DEFENSE_EVIDENCE" and def_slot(lineup)["status"] == "STABLE"
    html = render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup))
    assert "<strong>Recommendation (PRELIMINARY, experimental rule):</strong> Keep Browns DEF" in html
    assert "<strong>DEF</strong> Browns DEF over" not in html


def test_integration_limited_keeps_the_engines_decision_and_confidence():
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs()
    defense = {**defense, "evidence": {"currency": "NOT_CURRENT", "reason": "Fixture: statistics not current.", "blocker": "TEAM_DEFENSE_STALE"}}
    baseline = def_slot(build_lineup_decision(copy.deepcopy(rows), **kwargs))
    slot = def_slot(build_lineup_decision(rows, defense_evidence=defense, **kwargs))
    assert (slot["defense_recommendation"]["state"], slot["defense_recommendation"]["applied"]) == ("LIMITED", False)
    assert (slot["basis"], slot["status"], slot["decision_confidence"]) == (baseline["basis"], baseline["status"], baseline["decision_confidence"])
    assert baseline["basis"] == "CURRENT_KEPT" and slot["decision_confidence"]["state"] != "PRELIMINARY"


def test_head_to_head_state_is_neutral_and_order_independent():
    stats = {**LAC_FAVORED, "LV": {"sacks": 4, "ints": 1, "frec": 1}, "KC": {"sacks_suffered": 5, "pass_ints": 2, "fum_lost": 1}}
    duels = [recommend_defense(cle(), order, defense_evidence=evidence(stats), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK,
                               now=REC_NOW)["selection"]["head_to_head"] for order in ([lac(), lv()], [lv(), lac()])]
    assert [(duel["state"], duel["winner_player_id"], duel["winner"]) for duel in duels] == [("WINNER", "LV", "Raiders DEF")] * 2
    tied = {**LAC_FAVORED, "LV": LAC_FAVORED["LAC"], "KC": LAC_FAVORED["DEN"]}
    undecided = [recommend_defense(cle(), order, defense_evidence=evidence(tied), schedule_rows=NYJ_SCHEDULE, season=SEASON, week=WEEK,
                                   now=REC_NOW)["selection"]["head_to_head"] for order in ([lac(), lv()], [lv(), lac()])]
    assert [(duel["state"], duel["winner_player_id"]) for duel in undecided] == [("UNDECIDED", None)] * 2


# --- explicit Sleeper non-playing status on a team DEF ----------------------------------------------------------------------------------
def test_def_starter_out_requires_replacement_and_the_rule_is_neutrally_blocked():
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs(extra_def=True)
    rows[1]["injury_status"] = "Out"
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    recommendation = slot["defense_recommendation"]
    assert (slot["status"], slot["recommended"]) == ("REPLACEMENT_REQUIRED", None)
    assert (recommendation["state"], recommendation["action"], recommendation["headline"], recommendation["blocker"]) == ("BLOCKED", "NONE", None, "CURRENT_STARTER_UNAVAILABLE")
    assert recommendation["applied"] is False and "Browns DEF cannot play (Out)" in recommendation["why"]
    for text in (recommendation["why"], slot["why"]):
        assert "Keep Browns DEF" not in text and "Browns DEF stays" not in text
    browns = next(player for player in lineup["players"] if player["player_id"] == "CLE")
    assert (browns["availability"], browns["health"]["state"]) == ("UNAVAILABLE", "OUT")


@pytest.mark.parametrize("status", ["Out", "IR", "Suspended"])
def test_def_bench_non_playing_status_is_gated_out_and_never_recommended(status):
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs(extra_def=True)
    rows[2]["injury_status"] = status  # LAC would otherwise be the CHANGE
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    recommendation = def_slot(lineup)["defense_recommendation"]
    assert [(row["team"], row["blocker"]) for row in recommendation["alternatives_gated"]] == [("LAC", "ALTERNATIVE_UNAVAILABLE")]
    assert [row["team"] for row in recommendation["alternatives_evaluated"]] == ["NYJ"]
    assert (recommendation.get("recommended") or {}).get("player_id") != "LAC"
    assert all((change.get("start") or {}).get("player_id") != "LAC" for change in lineup["changes"])


@pytest.mark.parametrize("status", ["", None, "Not applicable", "Active", "Questionable"])
def test_def_without_a_non_playing_status_stays_available_and_unchanged(status):
    from services.lineup_decision_intelligence import build_lineup_decision
    rows, kwargs, defense, _, _ = real_inputs()
    rows[1]["injury_status"] = rows[2]["injury_status"] = status
    lineup = build_lineup_decision(rows, defense_evidence=defense, **kwargs)
    slot = def_slot(lineup)
    assert slot["defense_recommendation"]["state"] == "CHANGE" and slot["recommended"]["player_id"] == "LAC"
    for player in lineup["players"]:
        if player["position"] == "DEF":
            assert (player["availability"], player["health"]["state"]) == ("AVAILABLE", "NOT_APPLICABLE")
