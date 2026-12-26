"""Focused tests for the W1 waiver roster decision engine (services/waiver_roster_decision.py)."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from services.team_codes import CANONICAL_TEAMS
from services.team_needs import league_settings_contract, team_needs_contract
from services.waiver_roster_decision import (NO_SAFE_DROP_REASON, ROS_UNAVAILABLE_LABEL, build_manager_plan, build_waiver_roster_decision, compare_ros_values,
                                             player_value_context, priority_by_player, production_check_release, replacement_context, roster_player_status,
                                             ros_materiality, ros_player_value, selected_player_priority)

SEASON, WEEK = 2026, 11
NOW = datetime(2026, 11, 15, 17, 0, tzinfo=timezone.utc)
RECORDED = (NOW - timedelta(hours=2)).isoformat()


def week_evidence(byes=(), locked_games=()):
    """Bye rows for all 32 teams plus one game per playing team; locked games kicked off an hour ago."""
    bye_rows = [{"season": SEASON, "team": team, "bye_week": WEEK if team in byes else 5, "source": "automated:nflverse-schedules:derived-bye:test",
                 "source_recorded_at": RECORDED, "retrieved_at": RECORDED} for team in sorted(CANONICAL_TEAMS)]

    def game(home, away, kickoff):
        return {"season": SEASON, "week": WEEK, "home_team": home, "away_team": away, "game_time_utc": kickoff.isoformat(),
                "source": "automated:nflverse-schedules:games.csv.gz:sha256:test", "source_recorded_at": RECORDED, "retrieved_at": RECORDED}

    in_locked = {team for pair in locked_games for team in pair}
    playing = [team for team in sorted(CANONICAL_TEAMS) if team not in byes and team not in in_locked]
    schedule = [game(home, away, NOW - timedelta(hours=1)) for home, away in locked_games]
    schedule += [game(home, away, NOW + timedelta(days=1)) for home, away in zip(playing[0::2], playing[1::2])]
    return schedule, bye_rows


def rank(position, ecr, horizon="this_week", **overrides):
    row = {"position": position, "ecr": ecr, "horizon": horizon, "scoring": "PPR", "season": SEASON, "week": WEEK if horizon == "this_week" else None,
           "source_age_seconds": 3600, "source_date": "2026-11-14", "expert_best_rank": ecr - 1, "expert_worst_rank": ecr + 1}
    return {**row, **overrides}


def ros(position, ecr):
    return rank(position, ecr, horizon="rest_of_season")


def player(player_id, position, team, *, starter=True, index=None, health="HEALTHY", reserve=False):
    return {"player_id": player_id, "player": player_id, "position": position, "team": team, "is_starter": starter, "lineup_index": index,
            "lineup_slot": position if starter else None, "reserve": reserve, "taxi": False, "health_state": health, "health_freshness_state": "FRESH"}


def candidate(player_id, position, team, *, health="HEALTHY", identity="RESOLVED"):
    return {"player_id": player_id, "player": player_id, "position": position, "team": team, "identity_state": identity, "ownership_state": "VERIFIED",
            "eligibility_state": "VERIFIED", "health_state": health, "health_freshness_state": "FRESH", "health_source": "Sleeper API"}


def decide(roster, candidates, *, this_week=None, rest_of_season=None, slots=("WR",), capacity=None, full_ppr=True, byes=(), locked_games=(),
           empty_slots=(), **overrides):
    schedule, bye_rows = week_evidence(byes, locked_games)
    rankings = {"horizons": {
        "this_week": {"state": "AVAILABLE" if this_week else "UNAVAILABLE", "max_age_seconds": 172800, "ranks": dict(this_week or {})},
        "rest_of_season": {"state": "AVAILABLE" if rest_of_season else "UNAVAILABLE", "max_age_seconds": 604800, "ranks": dict(rest_of_season or {})},
    }}
    settings = league_settings_contract({"roster_positions": [*slots, "BN", "BN"], "scoring_settings": {"rec": 1 if full_ppr else 0.5}})
    args = dict(roster=roster, candidates=candidates, rankings=rankings, league_settings=settings, season=SEASON, week=WEEK, schedule_rows=schedule,
                bye_rows=bye_rows, now=NOW, pool_allowed=True, empty_required_slots=None if empty_slots is None else list(empty_slots),
                roster_capacity=capacity if capacity is not None else sum(1 for item in roster if not item["reserve"]),
                faab_balance={"state": "AVAILABLE", "remaining": 41, "budget": 100}, schedule_max_age_seconds=86400)
    args.update(overrides)
    return build_waiver_roster_decision(**args)


def one_wr_starter(**overrides):
    return decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-free", "WR", "DEN")], capacity=2, **overrides)


@pytest.mark.parametrize("candidate_rank,urgency,verdict", [
    (rank("WR", 10), "MATERIAL", "ACT"),
    (rank("WR", 10, expert_worst_rank=35), "OPTIONAL", "OPTIONAL"),
    (rank("WR", 10, expert_best_rank=None, expert_worst_rank=None), "OPTIONAL", "OPTIONAL"),
])
def test_better_ranked_candidate_with_open_spot_is_an_add_and_materiality_sets_urgency(candidate_rank, urgency, verdict):
    result = one_wr_starter(this_week={"wr-start": rank("WR", 30), "wr-free": candidate_rank})
    move = result["moves"][0]
    assert (move["decision"], move["kind"], move["urgency"]) == ("ADD", "CURRENT_WEEK_UPGRADE", urgency)
    assert move["add"]["player_id"] == "wr-free" and move["over"]["player_id"] == "wr-start" and move["drop"] is None
    assert (move["state_label"], move["drop_state"], move["drop_safety"]["state"]) == ("ADD — OPEN ROSTER SPOT", "NOT_REQUIRED", "NOT_REQUIRED")
    assert result["verdict"]["state"] == verdict and result["verdict"]["save_faab"] is False
    if urgency == "OPTIONAL" and candidate_rank["expert_worst_rank"]:
        assert move["materiality_text"].startswith("CLOSE CALL")


def test_full_roster_drops_lowest_rest_of_season_same_position_bench_player():
    roster = [player("wr-start", "WR", "KC", index=0), player("wr-bench-a", "WR", "BUF", starter=False), player("wr-bench-b", "WR", "CIN", starter=False),
              player("wr-stud", "WR", "LAR", starter=False)]
    this_week = {"wr-start": rank("WR", 30), "wr-free": rank("WR", 10), "wr-bench-a": rank("WR", 40), "wr-bench-b": rank("WR", 50)}
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], this_week=this_week,
                    rest_of_season={"wr-free": ros("WR", 20), "wr-bench-a": ros("WR", 60), "wr-bench-b": ros("WR", 45), "wr-stud": ros("WR", 5)})
    move = result["moves"][0]
    assert (move["decision"], move["drop_state"]) == ("ADD_DROP", "VERIFIED")
    assert (move["drop"]["player_id"], move["drop"]["basis"], move["drop"]["role"]) == ("wr-bench-a", "rest_of_season", "BENCH")
    assert ROS_UNAVAILABLE_LABEL not in move["disclosures"]
    assert (move["state_label"], move["drop_safety"]["state"], move["value_combination"]) == ("ADD + DROP", "SUPPORTED", "A_BOTH")
    assert move["drop"]["reason"] == ("wr-bench-a is your weakest releasable WR for the rest of the season (WR ROS ECR 60.0 vs 20.0; expert ranges 59–61 vs 19–21 "
                                      "do not overlap); every starting slot, including FLEX, can still be filled this week and for the rest of the season.")
    assert move["rest_of_season"]["text"] == "wr-free ranks ahead of wr-bench-a for the rest of the season (WR ROS ECR 20.0 vs 60.0; lower is better)."
    assert move["impact"] == "Current-week upgrade over wr-start; rest-of-season value clearly improves over wr-bench-a, who is released"
    assert (result["verdict"]["state"], result["verdict"]["counts"]["executable"]) == ("ACT", 1)
    status = result["ros_value"]["drop_status"]
    assert (status["wr-bench-a"]["state"], status["wr-start"]["state"]) == ("SAFE", "PROTECTED")
    assert status["wr-bench-b"] == {"state": "PROTECTED", "reason": "The only available WR with a better fresh rest-of-season rank (wr-free) is already a recommended add, "
                                                                    "so releasing him as well would give up rest-of-season value."}
    assert status["wr-stud"] == {"state": "PROTECTED", "reason": "No available WR has a better fresh rest-of-season rank than his WR ROS ECR 5.0, so releasing him would give up rest-of-season value."}


def test_roster_ahead_of_every_ranked_candidate_holds_and_passes():
    result = one_wr_starter(this_week={"wr-start": rank("WR", 8), "wr-free": rank("WR", 25)}, rest_of_season={"wr-start": ros("WR", 5), "wr-free": ros("WR", 40)})
    assert result["moves"] == [] and result["positions"]["WR"]["status"] == "HOLD" and result["hold_positions"] == ["WR"]
    assert result["verdict"]["state"] == "PASS" and result["verdict"]["save_faab_text"] == "Save FAAB."


def test_unranked_candidate_cannot_prove_an_upgrade():
    result = one_wr_starter(this_week={"wr-start": rank("WR", 30)})
    assert result["moves"] == [] and result["positions"]["WR"]["status"] == "INSUFFICIENT_EVIDENCE"
    assert result["positions"]["WR"]["reason"] == "No available WR has a current consensus rank to compare."


def test_unranked_starter_cannot_be_shown_worse_than_a_ranked_candidate():
    result = one_wr_starter(this_week={"wr-free": rank("WR", 10)})
    summary = result["positions"]["WR"]
    assert result["moves"] == [] and summary["status"] == "INSUFFICIENT_EVIDENCE" and summary["unranked_starters"] == ["wr-start"]
    assert summary["reason"].startswith("wr-start has no current consensus rank")


@pytest.mark.parametrize("stale_field", [{"source_age_seconds": 172801}, {"week": WEEK - 1}, {"scoring": "STD"}])
def test_stale_wrong_week_or_non_ppr_candidate_rank_is_treated_as_unranked(stale_field):
    result = one_wr_starter(this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10, **stale_field)})
    summary = result["positions"]["WR"]
    assert result["moves"] == [] and summary["status"] == "INSUFFICIENT_EVIDENCE"
    assert (summary["ranked_candidates"], summary["unranked_candidates"]) == (0, 1)


def test_league_not_verified_as_full_ppr_cannot_use_ppr_ranks():
    result = one_wr_starter(this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)}, full_ppr=False)
    assert result["moves"] == [] and result["verdict"]["state"] == "INSUFFICIENT_EVIDENCE"
    assert "not verified as Full PPR" in result["verdict"]["reasons"][0]


@pytest.mark.parametrize("evidence", [{"byes": ("DEN", "SEA")}, {"locked_games": (("DEN", "LV"),)}])
def test_candidate_on_bye_or_already_kicked_off_is_not_a_current_week_add(evidence):
    result = one_wr_starter(this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)}, **evidence)
    assert result["moves"] == [] and result["positions"]["WR"]["status"] == "HOLD"
    assert result["positions"]["WR"]["reason"] == "No verified, healthy, unlocked WR with a current game is available this week."


def test_starter_on_bye_with_playable_bench_coverage_needs_no_waiver_move():
    roster = [player("k-start", "K", "MIN", index=0), player("k-bench", "K", "KC", starter=False)]
    result = decide(roster, [candidate("k-free", "K", "DEN")], this_week={"k-start": rank("K", 5), "k-bench": rank("K", 12), "k-free": rank("K", 20)},
                    slots=("K",), byes=("MIN", "SEA"))
    assert result["moves"] == [] and result["verdict"]["state"] == "PASS"
    assert [(note["slot"], note["player_id"], note["replaces"]) for note in result["lineup_notes"]] == [("K", "k-bench", "k-start")]
    assert result["lineup_notes"][0]["note"].endswith("no waiver move is needed.")


def test_starter_on_bye_without_coverage_is_a_required_must_fill():
    candidates = [candidate("k-alt", "K", "BUF"), candidate("k-free", "K", "DEN")]
    result = decide([player("k-start", "K", "MIN", index=0)], candidates, this_week={"k-start": rank("K", 5), "k-free": rank("K", 12), "k-alt": rank("K", 18)},
                    slots=("K",), byes=("MIN", "SEA"), capacity=2)
    move = result["moves"][0]
    assert (move["kind"], move["urgency"], move["decision"], move["trigger"]) == ("MUST_FILL", "REQUIRED", "ADD", "BYE")
    assert move["add"]["player_id"] == "k-free" and move["slot_player"]["player_id"] == "k-start"
    assert result["verdict"]["state"] == "ACT"


def test_empty_required_slot_is_a_must_fill_only_when_sleeper_reports_it():
    roster = [player("wr-start", "WR", "KC", index=0), player("wr-bench", "WR", "BUF", starter=False)]
    ranks = {"wr-start": rank("WR", 30), "k-free": rank("K", 10)}
    reported = decide(roster, [candidate("k-free", "K", "DEN")], this_week=ranks, slots=("WR", "K"), empty_slots=("K",), capacity=3)
    move = reported["moves"][0]
    assert (move["kind"], move["trigger"], move["decision"], move["add"]["player_id"]) == ("MUST_FILL", "EMPTY_SLOT", "ADD", "k-free")
    unreported = decide(roster, [candidate("k-free", "K", "DEN")], this_week=ranks, slots=("WR", "K"), empty_slots=None, capacity=3)
    assert unreported["moves"] == [] and unreported["positions"]["K"]["status"] == "INSUFFICIENT_EVIDENCE"


def test_upgrade_without_a_verified_safe_drop_is_monitor_with_reason():
    roster = [player("wr-start", "WR", "KC", index=0), player("rb-bench", "RB", "BUF", starter=False)]
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)})
    move = result["moves"][0]
    assert (move["decision"], move["reason"], move["drop"], move["drop_state"]) == ("MONITOR", NO_SAFE_DROP_REASON, None, "UNVERIFIED")
    assert "rest-of-season value is unavailable" in move["monitor_detail"]
    assert result["verdict"]["state"] == "OPTIONAL"


def test_only_bench_coverage_player_is_never_the_drop():
    roster = [player("k-start", "K", "MIN", index=0), player("k-bench", "K", "KC", starter=False)]
    result = decide(roster, [candidate("k-free", "K", "DEN")], this_week={"k-start": rank("K", 5), "k-bench": rank("K", 20), "k-free": rank("K", 12)},
                    rest_of_season={"k-bench": ros("K", 30), "k-free": ros("K", 10)}, slots=("K",), byes=("MIN", "SEA"))
    move = result["moves"][0]
    assert (move["kind"], move["over"]["player_id"], move["decision"], move["drop"]) == ("CURRENT_WEEK_UPGRADE", "k-bench", "MONITOR", None)
    assert move["monitor_detail"] == "k-bench is protected: Covers the K slot this week for k-start (verified bye)."
    assert (move["drop_blocker"], result["ros_value"]["drop_status"]["k-bench"]["state"]) == ("PROTECTED", "PROTECTED")


def test_reserve_player_does_not_consume_an_active_roster_spot_or_become_a_drop():
    roster = [player("wr-start", "WR", "KC", index=0), player("wr-ir", "WR", "BUF", starter=False, health="IR", reserve=True)]
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)}, capacity=2)
    assert (result["moves"][0]["decision"], result["moves"][0]["drop"]) == ("ADD", None)


def test_reserve_and_taxi_players_do_not_satisfy_team_depth_needs():
    settings = league_settings_contract({"roster_positions": ["RB", "BN"], "scoring_settings": {"rec": 1}})
    needs = team_needs_contract([{"position": "RB"}, {"position": "RB", "sleeper_reserve": True}, {"position": "RB", "sleeper_taxi": True}], settings)
    assert (needs["RB"]["rostered"], needs["RB"]["depth_shortage"]) == (1, 3)


def test_unverified_ownership_blocks_every_position_and_move():
    result = one_wr_starter(this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)}, pool_allowed=False, pool_blockers=["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"])
    assert result["verdict"]["state"] == "BLOCKED" and result["moves"] == [] and result["blockers"] == ["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"]
    assert {summary["status"] for summary in result["positions"].values()} == {"BLOCKED"}


def test_unverified_roster_identity_blocks_and_unresolved_candidate_is_excluded():
    ranks = {"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)}
    blocked = decide([player("wr-start", "WR", "KC", index=0), player("", "WR", "BUF", starter=False)], [candidate("wr-free", "WR", "DEN")], this_week=ranks)
    assert blocked["verdict"]["state"] == "BLOCKED" and blocked["blockers"] == ["WAIVER_ROSTER_IDENTITY_UNVERIFIED"]
    excluded = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-free", "WR", "DEN", identity="AMBIGUOUS")], this_week=ranks, capacity=2)
    assert excluded["moves"] == [] and excluded["positions"]["WR"]["ranked_candidates"] == 0


def test_pass_requires_a_completed_comparison_and_is_distinct_from_insufficient_evidence():
    passed = one_wr_starter(this_week={"wr-start": rank("WR", 8), "wr-free": rank("WR", 25)}, rest_of_season={"wr-start": ros("WR", 5), "wr-free": ros("WR", 40)})
    no_ranks = one_wr_starter(this_week=None)
    no_week = one_wr_starter(this_week={"wr-start": rank("WR", 8), "wr-free": rank("WR", 25)}, week=None)
    assert (passed["verdict"]["state"], passed["verdict"]["save_faab"]) == ("PASS", True)
    for result in (no_ranks, no_week):
        assert (result["verdict"]["state"], result["verdict"]["save_faab"], result["moves"]) == ("INSUFFICIENT_EVIDENCE", False, [])
    assert no_ranks["verdict"]["reasons"] == ["No fresh current-week consensus ranks are available."]
    assert no_week["blockers"] == ["CURRENT_WEEK_UNVERIFIED"]


def rollover_rankings(rest_of_season):
    """Sleeper has moved to WEEK, but the publisher's fresh scrape still ranks only last week's games."""
    return {"horizons": {
        "this_week": {"state": "UNAVAILABLE", "max_age_seconds": 172800, "ranks": {}, "freshness_state": "FRESH", "latest_source_date": "2026-11-15",
                      "latest_source_age_seconds": 3600, "week_coverage": {"state": "EARLIER_WEEK_ONLY", "target_week": WEEK, "source_weeks": {str(WEEK - 1): 40},
                                                                         "latest_source_week": WEEK - 1, "undated_rows": 0}},
        "rest_of_season": {"state": "AVAILABLE", "max_age_seconds": 604800, "ranks": dict(rest_of_season)}}}


def test_the_weekly_rollover_gap_is_named_but_grants_no_current_week_authority():
    roster = [player("wr-start", "WR", "KC", index=0), player("wr-bench", "WR", "BUF", starter=False)]
    rankings = rollover_rankings({"wr-start": ros("WR", 10), "wr-bench": ros("WR", 30), "wr-free": ros("WR", 40)})
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], rankings=rankings)
    verdict = result["verdict"]
    assert (verdict["state"], verdict["headline"], result["moves"], verdict["save_faab"]) == ("INSUFFICIENT_EVIDENCE", "WAITING FOR WEEK 11 RANKS", [], False)
    assert verdict["reasons"] == ["Week 11 consensus ranks are not published yet: the source's newest file (scraped 2026-11-15) still ranks Week 10 games. "
                                  "They are used automatically once the source publishes them."]
    assert "rest-of-season depth and drop safety were still checked" in verdict["detail"]
    assert (result["evidence"]["this_week_state"], result["evidence"]["this_week_blocker"]) == ("UNAVAILABLE", "CURRENT_WEEK_NOT_YET_PUBLISHED")
    assert (result["positions"]["WR"]["status"], result["positions"]["WR"]["reason"]) == ("INSUFFICIENT_EVIDENCE", "Week 11 consensus ranks are not published yet.")
    assert build_manager_plan(result)["headline"] == "WAITING FOR WEEK 11 RANKS"
    # A hard safety failure still outranks the rollover explanation.
    blocked = decide(roster, [candidate("wr-free", "WR", "DEN")], rankings=rankings, pool_allowed=False, pool_blockers=["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"])
    assert (blocked["verdict"]["state"], blocked["verdict"]["headline"]) == ("BLOCKED", "BLOCKED")


def test_a_questionable_starter_lists_the_bench_back_kept_as_his_cover():
    roster = [player("rb-start", "RB", "KC", index=0, health="QUESTIONABLE"), player("rb-bench", "RB", "BUF", starter=False),
              player("wr-bench", "WR", "CIN", starter=False)]
    result = decide(roster, [], slots=("RB",), rest_of_season={"rb-start": ros("RB", 10), "rb-bench": ros("RB", 20), "wr-bench": ros("WR", 30)})
    assert result["health_watch"] == [{"player_id": "rb-start", "player": "rb-start", "position": "RB", "slot": "RB", "health_state": "QUESTIONABLE", "team": "KC",
                                       "backups": [{"player_id": "rb-bench", "player": "rb-bench", "position": "RB", "health_state": "HEALTHY"}]}]
    assert result["ros_value"]["protected"]["rb-bench"] == "Backup for rb-start (Questionable) at RB this week."


def test_the_production_check_may_show_a_release_only_for_the_decisions_own_add_and_drop():
    roster = [player("wr-start", "WR", "KC", index=0), player("wr-bench", "WR", "BUF", starter=False)]
    selected = {"player_id": "wr-bench", "player": "Bench WR"}
    released = decide(roster, [candidate("wr-free", "WR", "DEN"), candidate("wr-other", "WR", "LV")],
                      this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10), "wr-bench": rank("WR", 45), "wr-other": rank("WR", 12)},
                      rest_of_season={"wr-start": ros("WR", 15), "wr-free": ros("WR", 20), "wr-bench": ros("WR", 60), "wr-other": ros("WR", 25)})
    move = released["moves"][0]
    assert (move["decision"], move["add"]["player_id"], move["drop"]["player_id"]) == ("ADD_DROP", "wr-free", "wr-bench")
    assert production_check_release(released, selected, "wr-free") == {"state": "AUTHORIZED", "priority": 1, "text": "verified by Priority Move #1"}
    (backup,) = move["fallbacks"]
    assert (backup["player_id"], backup["claim"]["state"], backup["claim"]["drop"]["player_id"]) == ("wr-other", "ADD_DROP", "wr-bench")
    assert production_check_release(released, selected, "wr-other") == {"state": "AUTHORIZED", "priority": 1, "text": "verified backup claim for Priority Move #1"}
    unrelated = production_check_release(released, selected, "wr-unlisted")
    assert unrelated == {"state": "NOT_AUTHORIZED", "priority": None,
                         "text": "The waiver decision releases Bench WR only in Priority Move #1 (ADD wr-free), not for this player."}
    kept = decide(roster, [candidate("wr-free", "WR", "DEN")], rest_of_season={"wr-start": ros("WR", 15), "wr-bench": ros("WR", 20), "wr-free": ros("WR", 60)})
    status = production_check_release(kept, selected, "wr-free")
    assert status["state"] == "NOT_AUTHORIZED" and status["text"].startswith("The waiver decision does not release Bench WR (DROP STATUS ")
    assert kept["moves"] == [] and "ROSTER SPOT" in status["text"]


def test_rest_of_season_unavailable_keeps_the_current_week_upgrade_but_never_verifies_a_drop():
    roster = [player("wr-start", "WR", "KC", index=0), player("wr-bench", "WR", "BUF", starter=False)]
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], this_week={"wr-start": rank("WR", 30), "wr-bench": rank("WR", 45), "wr-free": rank("WR", 10)})
    move = result["moves"][0]
    assert (move["kind"], move["decision"], move["drop"], move["drop_blocker"]) == ("CURRENT_WEEK_UPGRADE", "MONITOR", None, "ROS_VALUE_UNAVAILABLE")
    assert (move["state_label"], move["reason"], move["drop_safety"]["state"]) == ("MONITOR — ROS VALUE UNAVAILABLE", NO_SAFE_DROP_REASON, "NOT_SUPPORTED")
    assert move["monitor_detail"].startswith("A safe release cannot be verified because rest-of-season value is unavailable")
    assert move["current_week"]["text"] == "wr-free ECR 10.0 vs wr-start ECR 30.0: wr-free is stronger this week."
    assert (move["value_combination"], result["verdict"]["state"]) == ("D_CURRENT_WEEK_ONLY", "OPTIONAL")
    assert ROS_UNAVAILABLE_LABEL in move["disclosures"] and result["rest_of_season"]["label"] == ROS_UNAVAILABLE_LABEL
    assert result["ros_value"]["drop_status"]["wr-bench"]["state"] == "UNVERIFIED"


def test_unranked_candidate_is_disclosed_rather_than_ranked_below_the_roster():
    result = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-ranked", "WR", "DEN"), candidate("wr-unranked", "WR", "BUF")],
                    this_week={"wr-start": rank("WR", 8), "wr-ranked": rank("WR", 25)}, capacity=2)
    summary = result["positions"]["WR"]
    assert summary["status"] == "HOLD" and summary["reason"] == "Your WR starter(s) rank ahead of every ranked available WR this week."
    assert summary["rank_disclosure"] == "1 ranked candidate(s) compared; 1 additional player(s) were unranked and were not used to prove superiority."


def test_must_fill_leads_with_the_ranked_subset_and_discloses_unranked_options():
    candidates = [candidate("k-a", "K", "BUF"), candidate("k-ranked", "K", "DEN"), candidate("k-b", "K", "CIN")]
    result = decide([player("k-start", "K", "MIN", index=0)], candidates, this_week={"k-start": rank("K", 5), "k-ranked": rank("K", 14)},
                    slots=("K",), byes=("MIN", "SEA"), capacity=2)
    move = result["moves"][0]
    assert move["add"]["player_id"] == "k-ranked" and [backup["player_id"] for backup in move["fallbacks"]] == ["k-a", "k-b"]
    assert "1 ranked option(s) ordered by current consensus; 2 unranked option(s) follow and were not used to prove superiority." in move["disclosures"]


def test_upgrade_fallbacks_are_the_next_better_ranked_alternatives_in_rank_order():
    ecrs = {"DEN": 22, "BUF": 12, "CIN": 18, "CLE": 40, "DAL": 15, "DET": 20}
    candidates = [candidate(f"wr-{ecr}", "WR", team) for team, ecr in ecrs.items()]
    this_week = {"wr-start": rank("WR", 30), **{f"wr-{ecr}": rank("WR", ecr) for ecr in ecrs.values()}}
    move = decide([player("wr-start", "WR", "KC", index=0)], candidates, this_week=this_week, capacity=2)["moves"][0]
    assert move["add"]["player_id"] == "wr-12" and [backup["player_id"] for backup in move["fallbacks"]] == ["wr-15", "wr-18", "wr-20"]


def test_one_bench_player_is_never_the_drop_for_two_moves():
    roster = [player("wr-start", "WR", "KC", index=0), player("wr-bench", "WR", "BUF", starter=False)]
    result = decide(roster, [candidate("wr-free", "WR", "DEN"), candidate("wr-stash", "WR", "CIN")],
                    this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)},
                    rest_of_season={"wr-bench": ros("WR", 80), "wr-free": ros("WR", 20), "wr-stash": ros("WR", 40)})
    first, second = result["moves"]
    assert (first["kind"], first["decision"], first["drop"]["player_id"]) == ("CURRENT_WEEK_UPGRADE", "ADD_DROP", "wr-bench")
    assert (second["kind"], second["add"]["player_id"], second["decision"], second["drop"], second["reason"]) == ("DEPTH_UPGRADE", "wr-stash", "MONITOR", None, NO_SAFE_DROP_REASON)
    assert (second["drop_blocker"], second["monitor_detail"]) == ("DROP_ALREADY_USED", "wr-bench is already the drop for a higher-priority move.")


def test_questionable_candidate_is_monitor_only_even_when_ranked_ahead():
    result = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-q", "WR", "DEN", health="QUESTIONABLE")],
                    this_week={"wr-start": rank("WR", 30), "wr-q": rank("WR", 10)}, capacity=2)
    move = result["moves"][0]
    assert (move["decision"], move["reason"], move["add"]["health_state"]) == ("MONITOR", "HEALTH DESIGNATION PREVENTS A SUPPORTED ADD.", "QUESTIONABLE")
    assert result["verdict"]["state"] == "OPTIONAL"


# W3: fresh rest-of-season value and safe drop decisions.

def full_wr_roster(*bench):
    return [player("wr-start", "WR", "KC", index=0), *bench]


WR_UPGRADE = {"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)}


def test_stale_rest_of_season_source_is_never_drop_authority():
    def stale(ecr):
        return rank("WR", ecr, horizon="rest_of_season", source_age_seconds=752400, source_date="2026-11-07")

    result = decide(full_wr_roster(player("wr-bench", "WR", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": stale(40), "wr-bench": stale(90), "wr-free": stale(20)})
    move = result["moves"][0]
    assert (result["rest_of_season"]["state"], result["rest_of_season"]["label"]) == ("STALE", ROS_UNAVAILABLE_LABEL)
    assert result["rest_of_season"]["reason"].startswith("The newest rest-of-season consensus was published 2026-11-07, 8 days 17 hours ago; the limit is 7 days.")
    assert (move["decision"], move["state_label"], move["drop_blocker"]) == ("MONITOR", "MONITOR — ROS VALUE UNAVAILABLE", "ROS_VALUE_UNAVAILABLE")
    assert (result["ros_value"]["candidates"]["wr-free"]["evidence_state"], result["ros_value"]["candidates"]["wr-free"]["ros_ecr"]) == ("STALE", None)


@pytest.mark.parametrize("starter_ros,decision,drop,blocker,combination", [
    (15, "MONITOR", None, "ROSTER_ROS_STRONGER", "B_SHORT_TERM"),
    (45, "ADD_DROP", "wr-start", None, "A_BOTH"),
])
def test_replaced_starter_is_released_only_when_fresh_ros_supports_it(starter_ros, decision, drop, blocker, combination):
    result = decide(full_wr_roster(player("rb-bench", "RB", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": ros("WR", starter_ros), "wr-free": ros("WR", 30), "rb-bench": ros("RB", 90)})
    move = result["moves"][0]
    assert (move["decision"], (move["drop"] or {}).get("player_id"), move["drop_blocker"], move["value_combination"]) == (decision, drop, blocker, combination)
    assert move["current_week"]["text"] == "wr-free ECR 10.0 vs wr-start ECR 30.0: wr-free is stronger this week."
    if drop:
        assert (move["drop"]["role"], move["impact"]) == ("REPLACED_STARTER", "Current-week and clear rest-of-season upgrade over wr-start")
    else:
        assert move["monitor_detail"] == ("wr-start ranks ahead of wr-free for the rest of the season (WR ROS ECR 15.0 vs 30.0; lower is better). "
                                          "The current-week edge is short-term, so wr-start is kept.")
        assert move["impact"] == "Short-term current-week edge only; wr-start keeps more rest-of-season value"


def test_roster_player_without_a_ros_rank_is_never_released():
    result = decide(full_wr_roster(player("wr-bench", "WR", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": ros("WR", 10), "wr-free": ros("WR", 20)})
    move = result["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"], move["state_label"]) == ("MONITOR", None, "ROSTER_ROS_UNRANKED", "MONITOR — NO SAFE DROP VERIFIED")
    assert move["monitor_detail"].startswith("wr-bench has no fresh rest-of-season rank (unranked).")
    assert result["ros_value"]["drop_status"]["wr-bench"] == {"state": "UNVERIFIED", "reason": "No fresh rest-of-season rank (unranked), so releasing him cannot be verified."}


def test_candidate_without_a_ros_rank_is_unranked_and_cannot_justify_a_drop():
    result = decide(full_wr_roster(player("wr-bench", "WR", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": ros("WR", 20), "wr-bench": ros("WR", 70)})
    move = result["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"]) == ("MONITOR", None, "CANDIDATE_ROS_UNRANKED")
    assert move["monitor_detail"] == "wr-free has no fresh rest-of-season rank (unranked), so releasing a roster player for him cannot be verified."
    value = result["ros_value"]["candidates"]["wr-free"]
    assert (value["evidence_state"], value["ros_ecr"], value["blocker"]) == ("UNRANKED", None, "NO_ROS_RANK")


@pytest.mark.parametrize("hold,reason", [({"reserve": True, "health_state": "IR"}, "On IR (reserve)"), ({"taxi": True}, "On the taxi squad")])
def test_reserve_and_taxi_players_are_never_the_active_drop(hold, reason):
    stash = {**player("wr-stash", "WR", "CIN", starter=False), **hold}
    result = decide(full_wr_roster(player("wr-bench", "WR", "BUF", starter=False), stash), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": ros("WR", 10), "wr-free": ros("WR", 20), "wr-bench": ros("WR", 50), "wr-stash": ros("WR", 99)}, capacity=2)
    assert (result["moves"][0]["decision"], result["moves"][0]["drop"]["player_id"]) == ("ADD_DROP", "wr-bench")
    status = result["ros_value"]["drop_status"]["wr-stash"]
    assert status["state"] == "PROTECTED" and status["reason"].startswith(reason)


def test_only_the_bench_player_covering_a_required_slot_is_protected():
    roster = [player("rb-out", "RB", "KC", index=0, health="OUT"), player("rb-cover", "RB", "BUF", starter=False), player("rb-spare", "RB", "CIN", starter=False)]
    kwargs = dict(slots=("RB",), this_week={"rb-cover": rank("RB", 20), "rb-spare": rank("RB", 40), "rb-free": rank("RB", 30)},
                  rest_of_season={"rb-out": ros("RB", 10), "rb-cover": ros("RB", 50), "rb-spare": ros("RB", 60), "rb-free": ros("RB", 25)})
    result = decide(roster, [candidate("rb-free", "RB", "DEN")], **kwargs)
    move = result["moves"][0]
    assert (move["kind"], move["decision"], move["drop"]["player_id"]) == ("DEPTH_UPGRADE", "ADD_DROP", "rb-spare")
    assert result["ros_value"]["drop_status"]["rb-cover"] == {"state": "PROTECTED", "reason": "Covers the RB slot this week for rb-out (injury)."}
    sole = decide(roster[:2], [candidate("rb-free", "RB", "DEN")], **kwargs)
    assert sole["moves"] == [] and sole["ros_value"]["drop_status"]["rb-cover"]["state"] == "PROTECTED"


@pytest.mark.parametrize("health,protected", [("QUESTIONABLE", True), ("DOUBTFUL", True), ("HEALTHY", False)])
def test_backup_for_a_questionable_or_doubtful_starter_is_protected(health, protected):
    roster = [player("rb-start", "RB", "KC", index=0, health=health), player("rb-backup", "RB", "BUF", starter=False)]
    result = decide(roster, [candidate("rb-free", "RB", "DEN")], slots=("RB",),
                    this_week={"rb-start": rank("RB", 20), "rb-backup": rank("RB", 35), "rb-free": rank("RB", 25)},
                    rest_of_season={"rb-start": ros("RB", 10), "rb-backup": ros("RB", 70), "rb-free": ros("RB", 30)})
    status = result["ros_value"]["drop_status"]["rb-backup"]
    if protected:
        assert result["moves"] == [] and status == {"state": "PROTECTED", "reason": f"Backup for rb-start ({health.title()}) at RB this week."}
    else:
        assert (result["moves"][0]["kind"], result["moves"][0]["drop"]["player_id"], status["state"]) == ("DEPTH_UPGRADE", "rb-backup", "SAFE")


def test_player_whose_game_has_kicked_off_is_never_released():
    roster = full_wr_roster(player("wr-locked", "WR", "BUF", starter=False), player("wr-open", "WR", "CIN", starter=False))
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE, locked_games=(("BUF", "MIA"),),
                    rest_of_season={"wr-start": ros("WR", 5), "wr-free": ros("WR", 20), "wr-locked": ros("WR", 90), "wr-open": ros("WR", 50)})
    assert (result["moves"][0]["decision"], result["moves"][0]["drop"]["player_id"]) == ("ADD_DROP", "wr-open")
    assert result["ros_value"]["drop_status"]["wr-locked"] == {"state": "PROTECTED", "reason": "His game has already kicked off this week, so his roster spot is locked."}


def test_full_roster_without_a_same_position_release_stays_monitor():
    roster = full_wr_roster(player("wr-bench", "WR", "BUF", starter=False))
    result = decide(roster, [candidate("k-free", "K", "DEN")], slots=("WR", "K"), empty_slots=("K",), this_week={"wr-start": rank("WR", 30), "k-free": rank("K", 10)},
                    rest_of_season={"wr-bench": ros("WR", 99), "k-free": ros("K", 3)})
    move = result["moves"][0]
    assert (move["kind"], move["decision"], move["drop"], move["drop_blocker"]) == ("MUST_FILL", "MONITOR", None, "NO_SAME_POSITION_RELEASE")
    assert move["monitor_detail"] == ("No K on your active roster can be released for k-free. A release at a different position was checked: "
                                      "wr-bench (WR) — WR depth would fall to 1, below the supported target of 4.")
    assert (move["state_label"], result["verdict"]["state"], result["verdict"]["counts"]["executable"]) == ("MONITOR — NO SAFE DROP VERIFIED", "ACT", 0)


def test_same_position_ros_comparison_is_ordinal_and_lower_is_better():
    candidate_value = {"position": "RB", "evidence_state": "RANKED", "ros_ecr": 31.0}
    roster_value = {"position": "RB", "evidence_state": "RANKED", "ros_ecr": 62.0}
    assert compare_ros_values(candidate_value, roster_value, candidate_name="Candidate", roster_name="Roster RB") == {
        "state": "CANDIDATE_BETTER", "candidate_ecr": 31.0, "roster_ecr": 62.0,
        "reason": "Candidate ranks ahead of Roster RB for the rest of the season (RB ROS ECR 31.0 vs 62.0; lower is better)."}
    assert compare_ros_values(roster_value, candidate_value, candidate_name="Roster RB", roster_name="Candidate")["state"] == "ROSTER_BETTER"
    assert compare_ros_values(candidate_value, dict(candidate_value), candidate_name="a", roster_name="b")["state"] == "TIED"


@pytest.mark.parametrize("candidate_position,other_position", [("RB", "WR"), ("WR", "TE")])
def test_ros_ranks_are_never_compared_across_positions(candidate_position, other_position):
    comparison = compare_ros_values({"position": candidate_position, "evidence_state": "RANKED", "ros_ecr": 25.0},
                                    {"position": other_position, "evidence_state": "RANKED", "ros_ecr": 40.0}, candidate_name="a", roster_name="b")
    assert comparison["state"] == "NOT_COMPARABLE" and "candidate_ecr" not in comparison
    roster = [player("start", candidate_position, "KC", index=0), player("other", other_position, "BUF", starter=False)]
    result = decide(roster, [candidate("free", candidate_position, "DEN")], slots=(candidate_position,),
                    this_week={"start": rank(candidate_position, 30), "free": rank(candidate_position, 10)},
                    rest_of_season={"start": ros(candidate_position, 5), "free": ros(candidate_position, 25), "other": ros(other_position, 40)})
    move = result["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"]) == ("MONITOR", None, "ROSTER_ROS_STRONGER")
    assert "other" not in move["monitor_detail"] and result["ros_value"]["roster"]["other"]["position"] == other_position


def test_flex_coverage_can_protect_a_player_but_never_compares_positions():
    roster = full_wr_roster(player("te-start", "TE", "BUF", index=1), {**player("rb-flex", "RB", "MIN", index=2), "lineup_slot": "FLEX"},
                            player("te-bench", "TE", "CIN", starter=False))
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], slots=("WR", "TE", "FLEX"), byes=("MIN", "SEA"),
                    this_week={**WR_UPGRADE, "te-start": rank("TE", 8), "te-bench": rank("TE", 20)},
                    rest_of_season={"wr-start": ros("WR", 12), "wr-free": ros("WR", 25), "te-start": ros("TE", 5), "te-bench": ros("TE", 40), "rb-flex": ros("RB", 20)})
    move = result["moves"][0]
    assert (move["position"], move["decision"], move["drop"], move["drop_blocker"]) == ("WR", "MONITOR", None, "ROSTER_ROS_STRONGER")
    assert "te-bench" not in move["monitor_detail"]
    assert result["ros_value"]["drop_status"]["te-bench"] == {"state": "PROTECTED", "reason": "Covers the FLEX slot this week for rb-flex (verified bye)."}
    assert [(note["slot"], note["player_id"]) for note in result["lineup_notes"]] == [("FLEX", "te-bench")]


@pytest.mark.parametrize("occupant_ros,decision,drop,blocker", [
    (None, "MONITOR", None, "ROS_VALUE_UNAVAILABLE"),
    (20, "ADD_DROP", "k-start", None),
    (2, "MONITOR", None, "ROSTER_ROS_STRONGER"),
])
def test_kicker_slot_fill_stays_required_and_releases_the_bye_kicker_only_with_ros_support(occupant_ros, decision, drop, blocker):
    rest_of_season = None if occupant_ros is None else {"k-start": ros("K", occupant_ros), "k-free": ros("K", 8), "k-alt": ros("K", 4)}
    result = decide([player("k-start", "K", "MIN", index=0)], [candidate("k-alt", "K", "BUF"), candidate("k-free", "K", "DEN")], slots=("K",), byes=("MIN", "SEA"),
                    this_week={"k-start": rank("K", 5), "k-free": rank("K", 12), "k-alt": rank("K", 18)}, rest_of_season=rest_of_season)
    move = result["moves"][0]
    assert (move["kind"], move["urgency"], move["add"]["player_id"], [backup["player_id"] for backup in move["fallbacks"]]) == ("MUST_FILL", "REQUIRED", "k-free", ["k-alt"])
    assert (move["decision"], (move["drop"] or {}).get("player_id"), move["drop_blocker"]) == (decision, drop, blocker)
    assert (result["verdict"]["state"], result["verdict"]["counts"]["executable"]) == ("ACT", 1 if drop else 0)
    if drop:
        assert move["drop"]["role"] == "SLOT_OCCUPANT"
    elif blocker == "ROSTER_ROS_STRONGER":
        assert move["monitor_detail"].endswith("The slot fill is short-term, so k-start is kept.")


def test_current_week_hold_coexists_with_an_optional_ros_depth_upgrade():
    roster = [player("rb-start", "RB", "KC", index=0), player("rb-bench", "RB", "BUF", starter=False)]
    result = decide(roster, [candidate("rb-free", "RB", "DEN")], slots=("RB",),
                    this_week={"rb-start": rank("RB", 10), "rb-bench": rank("RB", 50), "rb-free": rank("RB", 30)},
                    rest_of_season={"rb-start": ros("RB", 8), "rb-bench": ros("RB", 65), "rb-free": ros("RB", 30)})
    move = result["moves"][0]
    assert (move["kind"], move["decision"], move["drop"]["player_id"], move["value_combination"]) == ("DEPTH_UPGRADE", "ADD_DROP", "rb-bench", "C_DEPTH")
    assert (move["impact"], move["current_week"]["text"]) == ("Rest-of-season depth upgrade (bench); your current-week lineup is unchanged",
                                                               "Bench depth move: your current-week lineup is unchanged.")
    assert (result["positions"]["RB"]["status"], result["hold_positions"], result["verdict"]["state"]) == ("HOLD", ["RB"], "OPTIONAL")


def test_pass_without_fresh_ros_is_not_a_full_pass_and_withholds_save_faab():
    week = {"wr-start": rank("WR", 8), "wr-free": rank("WR", 25)}
    fresh = one_wr_starter(this_week=week, rest_of_season={"wr-start": ros("WR", 5), "wr-free": ros("WR", 40)})
    missing = one_wr_starter(this_week=week)
    assert fresh["verdict"]["state"] == missing["verdict"]["state"] == "PASS"
    assert (fresh["verdict"]["save_faab"], fresh["verdict"]["save_faab_text"], fresh["rest_of_season"]["label"]) == (True, "Save FAAB.", None)
    assert "not evaluated" not in fresh["verdict"]["detail"]
    assert (missing["verdict"]["save_faab"], missing["verdict"]["save_faab_text"], missing["rest_of_season"]["label"]) == (False, None, ROS_UNAVAILABLE_LABEL)
    assert missing["verdict"]["detail"].endswith("Rest-of-season depth upgrades were not evaluated because rest-of-season value is unavailable; "
                                                 "refresh it before deciding to save FAAB.")


def test_fresh_ros_never_turns_missing_current_week_evidence_into_a_pass():
    result = one_wr_starter(this_week=None, rest_of_season={"wr-start": ros("WR", 5), "wr-free": ros("WR", 40)})
    assert (result["verdict"]["state"], result["verdict"]["save_faab"], result["moves"]) == ("INSUFFICIENT_EVIDENCE", False, [])
    assert result["rest_of_season"]["state"] == "AVAILABLE"


def test_fresh_ros_breaks_a_slot_fill_tie_as_preliminary_while_current_week_ranks_are_unavailable():
    # Stale current-week consensus beside fresh rest-of-season ranks: with no current-week rank at all, an empty required slot is ordered by
    # fresh ROS consensus (labelled PRELIMINARY), not by name.
    result = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-zed", "WR", "DEN"), candidate("wr-abe", "WR", "LV")],
                    slots=("WR", "WR"), capacity=3, empty_slots=("WR",),
                    rest_of_season={"wr-start": ros("WR", 30), "wr-zed": ros("WR", 5), "wr-abe": ros("WR", 60)})
    (move,) = result["moves"]
    assert (move["add"]["player_id"], [fallback["player_id"] for fallback in move["fallbacks"]]) == ("wr-zed", ["wr-abe"])
    assert {view["rank"]["state"] for view in (move["add"], *move["fallbacks"])} == {"UNRANKED"}
    assert move["ordering"] == "ROS_TIEBREAK_PRELIMINARY"
    assert any(text.startswith("PRELIMINARY: no option has a current-week rank") for text in move["disclosures"])


def test_slot_fill_without_any_rank_keeps_stable_name_order():
    result = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-zed", "WR", "DEN"), candidate("wr-abe", "WR", "LV")],
                    slots=("WR", "WR"), capacity=3, empty_slots=("WR",), rest_of_season={"wr-start": ros("WR", 30)})
    (move,) = result["moves"]
    assert move["add"]["player_id"] == "wr-abe" and move["ordering"] == "VERIFIED_EQUIVALENT_OPTIONS"


def test_blocked_ownership_withholds_every_move_even_with_fresh_ros():
    result = one_wr_starter(this_week=WR_UPGRADE, rest_of_season={"wr-start": ros("WR", 40), "wr-free": ros("WR", 5)},
                            pool_allowed=False, pool_blockers=["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"])
    assert (result["verdict"]["state"], result["moves"], result["ros_value"]["drop_status"]) == ("BLOCKED", [], {})


def test_ros_value_never_erases_a_questionable_designation():
    roster = full_wr_roster(player("wr-bench", "WR", "BUF", starter=False))
    result = decide(roster, [candidate("wr-q", "WR", "DEN", health="QUESTIONABLE")], this_week={"wr-start": rank("WR", 30), "wr-q": rank("WR", 10)},
                    rest_of_season={"wr-start": ros("WR", 40), "wr-bench": ros("WR", 90), "wr-q": ros("WR", 5)})
    assert [move["kind"] for move in result["moves"]] == ["CURRENT_WEEK_UPGRADE"]
    move = result["moves"][0]
    assert (move["decision"], move["state_label"], move["drop"], move["drop_safety"]["state"]) == ("MONITOR", "MONITOR — HEALTH DESIGNATION", None, "NOT_EVALUATED")
    assert (move["add"]["health_state"], move["add"]["ros_value"]["evidence_state"]) == ("QUESTIONABLE", "RANKED")


def test_each_release_is_checked_after_the_higher_priority_moves():
    unverified_flex = {**player("flex-start", "RB", "KC", index=0), "lineup_slot": "FLEX", "health_freshness_state": "STALE"}
    roster = [unverified_flex, player("rb-bench", "RB", "BUF", starter=False), player("wr-bench", "WR", "CIN", starter=False)]
    result = decide(roster, [candidate("rb-free", "RB", "MIN"), candidate("wr-free", "WR", "SEA")], slots=("FLEX",), byes=("MIN", "SEA"),
                    this_week={"flex-start": rank("RB", 20), "rb-bench": rank("RB", 40), "wr-bench": rank("WR", 50)},
                    rest_of_season={"flex-start": ros("RB", 10), "rb-bench": ros("RB", 60), "wr-bench": ros("WR", 70), "rb-free": ros("RB", 30), "wr-free": ros("WR", 35)})
    first, second = result["moves"]
    reason = "Releasing wr-bench after the higher-priority moves would leave fewer starting slots covered this week (bye, injury, or kickoff lock)."
    assert (first["kind"], first["decision"], first["drop"]["player_id"]) == ("DEPTH_UPGRADE", "ADD_DROP", "rb-bench")
    assert (second["position"], second["decision"], second["drop"], second["drop_blocker"], second["monitor_detail"]) == ("WR", "MONITOR", None, "LINEUP_COVERAGE", reason)
    assert result["ros_value"]["drop_status"]["wr-bench"] == {"state": "PROTECTED", "reason": reason}


def test_ros_rows_without_a_verifiable_source_date_never_authorize_a_drop():
    def undated(ecr):
        return rank("WR", ecr, horizon="rest_of_season", source_date=None)

    result = decide(full_wr_roster(player("wr-bench", "WR", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": undated(40), "wr-bench": undated(90), "wr-free": undated(20)})
    move = result["moves"][0]
    assert (result["rest_of_season"]["state"], result["rest_of_season"]["blocker"]) == ("BLOCKED", "SOURCE_FRESHNESS_UNVERIFIED")
    assert (move["decision"], move["drop"], move["drop_blocker"]) == ("MONITOR", None, "ROS_VALUE_UNAVAILABLE")
    rankings = {"horizons": {"rest_of_season": {"max_age_seconds": 604800, "ranks": {"wr-free": undated(20)}}}}
    value = ros_player_value({"state": "AVAILABLE"}, rankings, "wr-free", "WR", season=SEASON)
    assert (value["evidence_state"], value["blocker"], value["ros_ecr"]) == ("BLOCKED", "ROS_SOURCE_DATE_MISSING", None)


def test_drop_status_judges_a_release_with_its_replacement_not_as_a_bare_removal():
    unverified = {**player("wr-b", "WR", "BUF", index=1), "health_freshness_state": "STALE"}
    roster = [player("wr-a", "WR", "KC", index=0), unverified, player("wr-c", "WR", "CIN", starter=False)]
    result = decide(roster, [candidate("wr-s1", "WR", "DEN"), candidate("wr-s2", "WR", "LAR")], slots=("WR", "WR"), capacity=4,
                    this_week={"wr-a": rank("WR", 10), "wr-b": rank("WR", 20), "wr-c": rank("WR", 50), "wr-s1": rank("WR", 60), "wr-s2": rank("WR", 70)},
                    rest_of_season={"wr-a": ros("WR", 5), "wr-b": ros("WR", 8), "wr-c": ros("WR", 50), "wr-s1": ros("WR", 10), "wr-s2": ros("WR", 15)})
    assert [(move["kind"], move["decision"], move["add"]["player_id"]) for move in result["moves"]] == [("DEPTH_UPGRADE", "ADD", "wr-s1")]
    assert result["ros_value"]["drop_status"]["wr-c"] == {
        "state": "SAFE", "reason": "Releasable: available wr-s2 is clearly ahead of him for the rest of the season (WR ROS ECR 15.0 vs 50.0; expert ranges 14–16 vs "
                                   "49–51 do not overlap) and the lineup stays covered; no current move uses this release."}


def test_questionable_flex_starter_keeps_a_backup_at_each_eligible_position():
    roster = [{**player("flex-q", "WR", "KC", index=0, health="QUESTIONABLE"), "lineup_slot": "FLEX"},
              player("rb-bench", "RB", "BUF", starter=False), player("te-bench", "TE", "CIN", starter=False)]
    result = decide(roster, [candidate("rb-free", "RB", "DEN")], slots=("FLEX",),
                    this_week={"flex-q": rank("WR", 20), "rb-bench": rank("RB", 10), "te-bench": rank("TE", 5), "rb-free": rank("RB", 30)},
                    rest_of_season={"flex-q": ros("WR", 10), "rb-bench": ros("RB", 60), "te-bench": ros("TE", 8), "rb-free": ros("RB", 25)})
    reason = "Backup for flex-q (Questionable) at FLEX this week."
    assert result["ros_value"]["protected"] == {"rb-bench": reason, "te-bench": reason}
    assert result["moves"] == [] and result["ros_value"]["drop_status"]["rb-bench"] == {"state": "PROTECTED", "reason": reason}


# W4: material rest-of-season edge and positional replacement context.

FORBIDDEN_VALUE_UNITS = re.compile(r"\b(points?|pts|vor|value score)\b|%|\$")


def rosr(position, ecr, best, worst, **overrides):
    return rank(position, ecr, horizon="rest_of_season", expert_best_rank=best, expert_worst_rank=worst, **overrides)


def value(position, ecr, best=None, worst=None, *, evidence_state="RANKED", range_state=None):
    return {"player_id": f"{position}-{ecr}", "position": position, "evidence_state": evidence_state, "ros_ecr": ecr, "expert_best_rank": best,
            "expert_worst_rank": worst, "expert_rank_sd": None, "range_state": range_state or ("VALID" if best is not None else "MISSING")}


@pytest.mark.parametrize("candidate_value,roster_value,state,separation,effect", [
    (value("K", 3.1, 2, 5), value("K", 10.8, 8, 16), "CLEAR_EDGE", "NON_OVERLAPPING", "SUPPORTS_RELEASE"),
    (value("K", 10.3, 5, 15), value("K", 10.8, 8, 16), "CLOSE_CALL", "OVERLAPPING", "DOES_NOT_SUPPORT_RELEASE"),
    (value("DEF", 6.3, 3, 9), value("DEF", 15.0, 11, 18), "CLEAR_EDGE", "NON_OVERLAPPING", "SUPPORTS_RELEASE"),
    (value("DEF", 11.2, 6, 17), value("DEF", 11.3, 4, 18), "CLOSE_CALL", "OVERLAPPING", "DOES_NOT_SUPPORT_RELEASE"),
    (value("TE", 13.8, 13, 15), value("TE", 21.8, 15, 28), "CLOSE_CALL", "OVERLAPPING", "DOES_NOT_SUPPORT_RELEASE"),
    (value("RB", 20.0, 15, 25), value("RB", 21.0, 15, 25), "CLOSE_CALL", "OVERLAPPING", "DOES_NOT_SUPPORT_RELEASE"),
    (value("RB", 20.0, 15, 25), value("RB", 20.0, 16, 24), "TIED", "OVERLAPPING", "DOES_NOT_SUPPORT_RELEASE"),
    (value("WR", 30.0, 25, 35), value("WR", 10.0, 8, 12), "ROSTER_BETTER", "NON_OVERLAPPING", "KEEP_ROSTER_PLAYER"),
    (value("WR", 12.0), value("WR", 30.0, 25, 35), "UNVERIFIED", "UNVERIFIED", "DOES_NOT_SUPPORT_RELEASE"),
    (value("WR", 12.0, range_state="INVALID"), value("WR", 30.0, 25, 35), "UNVERIFIED", "UNVERIFIED", "DOES_NOT_SUPPORT_RELEASE"),
    (value("WR", 12.0, evidence_state="STALE", range_state="NOT_RANKED"), value("WR", 30.0, 25, 35), "UNVERIFIED", "UNVERIFIED", "DOES_NOT_SUPPORT_RELEASE"),
    (value("RB", 25.0, 20, 30), value("WR", 40.0, 35, 45), "NOT_COMPARABLE", "NOT_APPLICABLE", "NOT_APPLICABLE"),
    (value("WR", 25.0, 20, 30), value("TE", 40.0, 35, 45), "NOT_COMPARABLE", "NOT_APPLICABLE", "NOT_APPLICABLE"),
])
def test_ros_materiality_needs_non_overlapping_expert_ranges_at_one_position(candidate_value, roster_value, state, separation, effect):
    result = ros_materiality(candidate_value, roster_value, candidate_name="cand", roster_name="mine")
    assert (result["contract_id"], result["state"], result["separation"], result["decision_effect"]) == ("waiver.ros_materiality.v1", state, separation, effect)
    assert not FORBIDDEN_VALUE_UNITS.search(" ".join((result["reason"], result["summary"], result["label"])).lower())


def test_close_call_explanation_names_both_expert_ranges():
    result = ros_materiality(value("K", 10.3, 5, 15), value("K", 10.8, 8, 16), candidate_name="Tyler Bass", roster_name="Jake Bates")
    assert result["reason"] == ("Tyler Bass ranks ahead of Jake Bates for the rest of the season (K ROS ECR 10.3 vs 10.8; lower is better), but their expert ranges "
                                "overlap (Tyler Bass 5–15 vs Jake Bates 8–16), so the edge is a close call.")
    assert result["summary"] == "Expert ranges overlap (Tyler Bass 5–15 vs Jake Bates 8–16), so the rest-of-season edge is a close call, not a clear upgrade."


def test_tiny_kicker_ros_edge_never_releases_the_starter_but_a_clear_edge_does():
    roster = [player("k-bates", "K", "DET", index=0)]
    week = {"k-bates": rank("K", 10.0, expert_best_rank=7, expert_worst_rank=12), "k-bass": rank("K", 3.7, expert_best_rank=2, expert_worst_rank=5),
            "k-little": rank("K", 4.7, expert_best_rank=1, expert_worst_rank=9)}
    rest = {"k-bates": rosr("K", 10.8, 8, 16), "k-bass": rosr("K", 10.3, 5, 15), "k-little": rosr("K", 3.1, 2, 5)}
    close_only = decide(roster, [candidate("k-bass", "K", "BUF")], slots=("K",), this_week=week, rest_of_season=rest)
    move = close_only["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"], move["state_label"], move["urgency"]) == ("MONITOR", None, "ROS_EDGE_NOT_MATERIAL", "MONITOR — CLOSE ROS CALL", "MATERIAL")
    assert (move["ros_materiality"]["state"], move["value_combination"], close_only["verdict"]["state"]) == ("CLOSE_CALL", "A_CLOSE_ROS", "OPTIONAL")
    assert close_only["ros_value"]["drop_status"]["k-bates"]["state"] == "PROTECTED"
    both = decide(roster, [candidate("k-bass", "K", "BUF"), candidate("k-little", "K", "JAX")], slots=("K",), this_week=week, rest_of_season=rest)
    move = both["moves"][0]
    assert (move["decision"], move["add"]["player_id"], move["drop"]["player_id"], move["drop"]["role"]) == ("ADD_DROP", "k-little", "k-bates", "REPLACED_STARTER")
    assert (move["ros_materiality"]["state"], move["urgency"], move["value_combination"]) == ("CLEAR_EDGE", "OPTIONAL", "A_BOTH")
    assert (move["passed_over"]["player_id"], move["passed_over"]["blocker"], move["passed_over"]["rank_text"]) == ("k-bass", "ROS_EDGE_NOT_MATERIAL", "K ECR 3.7")
    assert [(backup["player_id"], backup["ros_materiality"]["state"]) for backup in move["fallbacks"]] == [("k-bass", "CLOSE_CALL")]
    assert player_value_context(both, both["ros_value"]["roster"]["k-bates"], "k-bates", rostered=True)["materiality"]["state"] == "CLEAR_EDGE"


@pytest.mark.parametrize("ranges,blocker,label,status", [
    ({"wr-start": (18, 14, 22), "wr-bench": (24, 19, 30), "wr-free": (20, 15, 26)}, "ROS_EDGE_NOT_MATERIAL", "MONITOR — CLOSE ROS CALL", "PROTECTED"),
    ({"wr-start": (30, None, None), "wr-bench": (60, None, None), "wr-free": (20, None, None)}, "ROS_MATERIALITY_UNVERIFIED", "MONITOR — ROS MATERIALITY UNVERIFIED", "UNVERIFIED"),
])
def test_full_roster_release_needs_a_clear_ros_edge(ranges, blocker, label, status):
    roster = full_wr_roster(player("wr-bench", "WR", "BUF", starter=False))
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE, rest_of_season={pid: rosr("WR", *values) for pid, values in ranges.items()})
    move = result["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"], move["state_label"]) == ("MONITOR", None, blocker, label)
    assert result["ros_value"]["drop_status"]["wr-bench"]["state"] == status
    assert result["ros_value"]["roster"]["wr-bench"]["evidence_state"] == "RANKED"


def test_bench_depth_is_released_before_a_clearly_beaten_starter():
    roster = full_wr_roster(player("wr-bench", "WR", "BUF", starter=False))
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": rosr("WR", 40, 35, 45), "wr-bench": rosr("WR", 60, 55, 66), "wr-free": rosr("WR", 20, 17, 23)})
    move = result["moves"][0]
    assert (move["decision"], move["drop"]["player_id"], move["drop"]["role"], move["ros_materiality"]["state"]) == ("ADD_DROP", "wr-bench", "BENCH", "CLEAR_EDGE")
    assert result["ros_value"]["drop_status"]["wr-start"]["state"] == "PROTECTED"


def test_close_ros_depth_comparison_is_a_hold_note_unless_a_roster_spot_is_open():
    roster = [player("rb-start", "RB", "KC", index=0), player("rb-bench", "RB", "BUF", starter=False)]
    kwargs = dict(slots=("RB",), this_week={"rb-start": rank("RB", 10), "rb-bench": rank("RB", 40), "rb-white": rank("RB", 30)},
                  rest_of_season={"rb-start": rosr("RB", 8, 6, 10), "rb-bench": rosr("RB", 42.2, 35, 47), "rb-white": rosr("RB", 35, 31, 42)})
    full = decide(roster, [candidate("rb-white", "RB", "WAS")], **kwargs)
    [note] = full["depth_notes"]
    assert (full["moves"], full["verdict"]["state"], full["verdict"]["save_faab"]) == ([], "PASS", True)
    assert (note["position"], note["state"], note["label"], note["add"]["player_id"], note["over"]["player_id"]) == ("RB", "CLOSE_CALL", "CLOSE ROS CALL", "rb-white", "rb-bench")
    assert note["text"] == ("rb-white ranks ahead of rb-bench for the rest of the season (RB ROS ECR 35.0 vs 42.2; lower is better), but their expert ranges overlap "
                            "(rb-white 31–42 vs rb-bench 35–47), so the edge is a close call. No release is recommended.")
    open_spot = decide(roster, [candidate("rb-white", "RB", "WAS")], capacity=3, **kwargs)
    move = open_spot["moves"][0]
    assert (move["kind"], move["decision"], move["drop"], move["ros_materiality"]["state"]) == ("DEPTH_UPGRADE", "ADD", None, "CLOSE_CALL")
    assert move["impact"].startswith("Rest-of-season bench add for an open roster spot, not a clear upgrade over rb-bench")


def test_unverified_ros_materiality_keeps_a_pass_from_saying_save_faab():
    roster = [player("rb-start", "RB", "KC", index=0), player("rb-bench", "RB", "BUF", starter=False)]
    result = decide(roster, [candidate("rb-free", "RB", "WAS")], slots=("RB",),
                    this_week={"rb-start": rank("RB", 10), "rb-bench": rank("RB", 40), "rb-free": rank("RB", 30)},
                    rest_of_season={"rb-start": rosr("RB", 8, 6, 10), "rb-bench": rosr("RB", 60, None, None), "rb-free": rosr("RB", 30, 25, 35)})
    [note] = result["depth_notes"]
    assert (note["state"], result["verdict"]["state"], result["verdict"]["save_faab"], result["verdict"]["save_faab_text"]) == ("UNVERIFIED", "PASS", False, None)
    assert result["verdict"]["detail"].endswith("Rest-of-season expert separation could not be verified for RB depth, so saving FAAB is not yet supported.")


def test_required_slot_fill_stays_act_even_when_options_are_comparable():
    result = decide([player("wr-start", "WR", "KC", index=0)], [candidate("k-a", "K", "DEN"), candidate("k-b", "K", "BUF")], slots=("WR", "K"), empty_slots=("K",),
                    capacity=3, this_week={"wr-start": rank("WR", 30), "k-a": rank("K", 12), "k-b": rank("K", 13)},
                    rest_of_season={"k-a": rosr("K", 12, 8, 16), "k-b": rosr("K", 12.5, 9, 17)})
    move = result["moves"][0]
    assert (move["kind"], move["urgency"], move["decision"], result["verdict"]["state"]) == ("MUST_FILL", "REQUIRED", "ADD", "ACT")


def test_required_bye_fill_stays_act_when_releasing_the_bye_kicker_is_only_a_close_call():
    result = decide([player("k-start", "K", "MIN", index=0)], [candidate("k-free", "K", "DEN")], slots=("K",), byes=("MIN", "SEA"),
                    this_week={"k-start": rank("K", 5), "k-free": rank("K", 12)}, rest_of_season={"k-start": rosr("K", 10.8, 8, 16), "k-free": rosr("K", 10.3, 5, 15)})
    move = result["moves"][0]
    assert (move["kind"], move["urgency"], move["decision"], move["drop_blocker"], result["verdict"]["state"]) == ("MUST_FILL", "REQUIRED", "MONITOR", "ROS_EDGE_NOT_MATERIAL", "ACT")


def test_replacement_context_is_positional_and_built_only_from_verified_actionable_ranked_players():
    roster = [player("k-start", "K", "MIN", index=0), player("d-start", "DEF", "KC", index=1), player("te-start", "TE", "BUF", index=2),
              player("rb-start", "RB", "CIN", index=3), player("wr-start", "WR", "DAL", index=4)]
    candidates = [candidate("k-far", "K", "NYJ"), candidate("k-c", "K", "SEA"), candidate("k-b", "K", "LAR"), candidate("k-a", "K", "DEN"),
                  candidate("k-q", "K", "ATL", health="QUESTIONABLE"), candidate("k-unranked", "K", "MIA"), candidate("k-taken", "K", "PHI"),
                  candidate("d-a", "DEF", "DET"), candidate("d-b", "DEF", "GB"), candidate("te-a", "TE", "CHI"), candidate("rb-a", "RB", "HOU")]
    positions = {"k": "K", "d": "DEF", "te": "TE", "rb": "RB", "wr": "WR"}
    week = {item["player_id"]: rank(item["position"], 1 if item["player_id"].endswith("start") else 40) for item in [*roster, *candidates]}
    week.update({"k-far": rank("K", 34), "k-c": rank("K", 36), "k-b": rank("K", 38)})  # current-week order is the reverse of the ROS order
    rest = {"k-start": rosr("K", 12, 9, 15), "d-start": rosr("DEF", 10, 8, 12), "te-start": rosr("TE", 5, 4, 6), "rb-start": rosr("RB", 20, 18, 22),
            "wr-start": rosr("WR", 20, 18, 22), "k-a": rosr("K", 10, 8, 13), "k-b": rosr("K", 13, 11, 16), "k-c": rosr("K", 14, 12, 20), "k-far": rosr("K", 30, 25, 35),
            "k-q": rosr("K", 9, 7, 11), "k-taken": rosr("K", 2, 1, 3), "d-a": rosr("DEF", 11, 9, 14), "d-b": rosr("DEF", 12, 10, 15), "te-a": rosr("TE", 20, 15, 25),
            "rb-a": rosr("RB", 21, 19, 23)}
    result = decide(roster, candidates, slots=tuple(positions.values()), this_week=week, rest_of_season=rest, owned_player_ids=["k-taken"])
    pools, contexts = result["replacement"]["positions"], result["replacement"]["players"]
    assert result["moves"] == [] and pools["K"]["counts"] == {"available": 6, "ros_ranked": 5, "ros_unranked": 1, "materiality_capable": 5, "actionable": 4,
                                                             "comparison": 4, "recommended_adds_excluded": 0, "remaining": 4}
    assert [entry["player_id"] for entry in pools["K"]["comparison"]] == ["k-a", "k-b", "k-c", "k-far"]
    assert [entry["player_id"] for entry in pools["DEF"]["comparison"]] == ["d-a", "d-b"] and pools["WR"]["comparison"] == []
    for pool in pools.values():
        counts = pool["counts"]
        assert counts["available"] == counts["ros_ranked"] + counts["ros_unranked"] and counts["comparison"] <= min(counts["actionable"], counts["materiality_capable"])
    assert (contexts["k-start"]["state"], contexts["k-start"]["comparable_count"], [entry["player_id"] for entry in contexts["k-start"]["nearest"]]) == ("STRONG", 3, ["k-a", "k-b", "k-c"])
    assert contexts["k-start"]["reason"] == "3 healthy available kickers have fresh rest-of-season expert ranges reaching k-start's (9–15)."
    assert (contexts["d-start"]["state"], contexts["d-start"]["comparable_count"]) == ("STRONG", 2)
    assert (contexts["rb-start"]["state"], contexts["rb-start"]["reason"]) == ("LIMITED", "Only rb-a (RB ROS ECR 21.0, experts 19–23) reaches rb-start's rest-of-season expert range (18–22).")
    assert contexts["te-start"]["state"] == "SCARCE"
    assert contexts["te-start"]["reason"] == "No healthy available TE reaches te-start's rest-of-season expert range (4–6); the best available is te-a (TE ROS ECR 20.0, experts 15–25)."
    assert (contexts["wr-start"]["state"], contexts["wr-start"]["comparable_count"]) == ("UNVERIFIED", None)
    lookup = player_value_context(result, result["ros_value"]["roster"]["k-start"], "k-start", rostered=True)
    assert (lookup["materiality"]["state"], lookup["materiality"]["candidate"], lookup["replacement"]["state"]) == ("CLOSE_CALL", "k-a", "STRONG")
    far = player_value_context(result, result["ros_value"]["candidates"]["k-far"], "k-far", rostered=False)
    assert (far["materiality"]["state"], far["materiality"]["roster"]) == ("ROSTER_BETTER", "k-start")
    assert not FORBIDDEN_VALUE_UNITS.search(json.dumps(result["replacement"]).lower())
    assert not re.search(r"value_score|player_value\b|vor|points", json.dumps(result).lower())


def test_replacement_reason_names_the_clearly_better_option_and_the_excluded_add():
    def entry(player_id, name, ecr, best, worst):
        return {**value("DEF", ecr, best, worst), "player_id": player_id, "player": name}

    pool = {"comparison": [entry("d-pit", "Pittsburgh Steelers", 4.0, 1, 6), entry("d-gb", "Green Bay Packers", 6.0, 3, 9)],
            "recommended_adds": [{"player_id": "d-tb", "player": "Tampa Bay Buccaneers"}]}
    context = replacement_context({**value("DEF", 9.0, 7, 12), "player_id": "d-jax"}, "Jacksonville Jaguars", pool)
    assert (context["state"], context["comparable_count"], context["clearly_ahead_count"]) == ("STRONG", 2, 1)
    assert context["reason"] == ("2 healthy available defenses have fresh rest-of-season expert ranges reaching Jacksonville Jaguars' (7–12); 1 of them, "
                                 "Pittsburgh Steelers, is clearly ahead. Excludes Tampa Bay Buccaneers, already recommended to add.")
    own = replacement_context({**value("DEF", 5.0, 2, 8), "player_id": "d-tb"}, "Tampa Bay Buccaneers", pool)
    assert own["reason"] == "2 healthy available defenses have fresh rest-of-season expert ranges reaching Tampa Bay Buccaneers' (2–8)."


def test_stale_ros_leaves_replacement_context_and_materiality_unverified():
    def stale(ecr, best, worst):
        return rosr("WR", ecr, best, worst, source_age_seconds=752400, source_date="2026-11-07")

    result = decide(full_wr_roster(player("wr-bench", "WR", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": stale(40, 35, 45), "wr-bench": stale(90, 80, 99), "wr-free": stale(20, 17, 23)})
    move = result["moves"][0]
    assert (move["drop_blocker"], move["ros_materiality"], move["replacement_context"]) == ("ROS_VALUE_UNAVAILABLE", None, None)
    assert result["replacement"]["players"]["wr-bench"]["state"] == "UNVERIFIED" and result["replacement"]["positions"]["WR"]["comparison"] == []


def test_flex_coverage_never_names_a_cross_position_best_backup():
    roster = [{**player("rb-flex", "RB", "MIN", index=0), "lineup_slot": "FLEX"}, player("wr-bench", "WR", "BUF", starter=False), player("te-bench", "TE", "CIN", starter=False)]
    kwargs = dict(slots=("FLEX",), byes=("MIN", "SEA"), this_week={"rb-flex": rank("RB", 10), "wr-bench": rank("WR", 30), "te-bench": rank("TE", 5)})
    result = decide(roster, [], **kwargs)
    [note] = result["lineup_notes"]
    assert (note["player_id"], [option["player_id"] for option in note["options"]]) == (None, ["wr-bench", "te-bench"])
    assert note["note"] == ("FLEX has verified internal coverage for rb-flex from WR/TE bench options: wr-bench (WR); te-bench (TE). Consensus ranks are positional, "
                            "so no cross-position best is named; choose who starts. No waiver move is needed.")
    assert result["moves"] == [] and set(result["ros_value"]["protected"]) == {"wr-bench", "te-bench"}
    with_rb = decide([*roster, player("rb-bench", "RB", "DAL", starter=False)], [], **{**kwargs, "this_week": {**kwargs["this_week"], "rb-bench": rank("RB", 45)}})
    [note] = with_rb["lineup_notes"]
    assert (note["player_id"], note["note"]) == ("rb-bench", "Start rb-bench in the FLEX slot for rb-flex; no waiver move is needed.")


# Cross-position release (waiver.cross_position_drop.v1), the drop-candidate order, and the manager plan built on them.

FULL_SLOTS = ("QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF")


def ros_range(position, ecr, best, worst):
    return {**ros(position, ecr), "expert_best_rank": best, "expert_worst_rank": worst}


def starters_core(flex=None):
    return [player("qb", "QB", "CIN", index=0), player("rb-1", "RB", "TEN", index=1), player("rb-2", "RB", "NYJ", index=2), player("wr-1", "WR", "DAL", index=3),
            player("wr-2", "WR", "SEA", index=4), player("te-1", "TE", "LV", index=5), {**(flex or player("wr-3", "WR", "HOU", index=6)), "lineup_slot": "FLEX"},
            player("k", "K", "JAX", index=7), player("def", "DEF", "JAX", index=8)]


def surplus_bench():
    return [player("rb-3", "RB", "MIA", starter=False), player("rb-4", "RB", "PIT", starter=False), player("rb-5", "RB", "ARI", starter=False),
            player("wr-4", "WR", "NE", starter=False), player("wr-5", "WR", "SF", starter=False)]


FREE_AGENTS = [candidate("te-free", "TE", "WAS"), candidate("te-alt", "TE", "ATL"), candidate("rb-fa-1", "RB", "DET"), candidate("rb-fa-2", "RB", "BAL"),
               candidate("rb-fa-3", "RB", "CHI"), candidate("wr-fa-1", "WR", "NO"), candidate("wr-fa-2", "WR", "CLE")]
SURPLUS_WEEK = {"qb": rank("QB", 1), "rb-1": rank("RB", 16), "rb-2": rank("RB", 15), "wr-1": rank("WR", 3), "wr-2": rank("WR", 2), "wr-3": rank("WR", 12),
                "te-1": rank("TE", 29, expert_best_rank=23, expert_worst_rank=36), "k": rank("K", 2), "def": rank("DEF", 3), "rb-3": rank("RB", 22),
                "rb-4": rank("RB", 39), "rb-5": rank("RB", 42), "wr-4": rank("WR", 17), "wr-5": rank("WR", 16), "te-free": rank("TE", 10),
                "te-alt": rank("TE", 15, expert_best_rank=13, expert_worst_rank=17)}
SURPLUS_ROS = {"qb": ros("QB", 2), "rb-1": ros_range("RB", 19, 14, 26), "rb-2": ros_range("RB", 20, 17, 25), "wr-1": ros("WR", 4), "wr-2": ros("WR", 1),
               "wr-3": ros("WR", 13), "te-1": ros_range("TE", 22, 15, 28), "k": ros("K", 3), "def": ros("DEF", 4), "rb-3": ros_range("RB", 19, 17, 21),
               "rb-4": ros_range("RB", 40, 37, 43), "rb-5": ros_range("RB", 42, 35, 47), "wr-4": ros_range("WR", 15, 15, 16), "wr-5": ros_range("WR", 28, 26, 30),
               "te-free": ros_range("TE", 14, 13, 15), "te-alt": ros_range("TE", 14.5, 11, 17), "rb-fa-1": ros_range("RB", 35, 31, 42),
               "rb-fa-2": ros_range("RB", 42, 36, 48), "rb-fa-3": ros_range("RB", 47, 40, 50), "wr-fa-1": ros_range("WR", 25, 19, 29), "wr-fa-2": ros_range("WR", 30, 25, 35)}


def surplus_league(roster=None, *, week=None, rest=None, candidates=None, **overrides):
    """A full 14-player roster: one TE (below its depth target of 2) and five RBs and five WRs (each one above its target of 4)."""
    return decide(roster or starters_core() + surplus_bench(), FREE_AGENTS if candidates is None else candidates, this_week={**SURPLUS_WEEK, **(week or {})},
                  rest_of_season={**SURPLUS_ROS, **(rest or {})} if rest is not False else None, slots=FULL_SLOTS, **overrides)


def test_te_upgrade_releases_the_most_replaceable_surplus_rb_when_no_te_can_be_released():
    result = surplus_league()
    move = result["moves"][0]
    assert (move["position"], move["kind"], move["decision"], move["state_label"]) == ("TE", "CURRENT_WEEK_UPGRADE", "ADD_DROP", "ADD + DROP — CROSS-POSITION")
    assert (move["add"]["player_id"], move["drop"]["player_id"], move["drop"]["basis"], move["drop"]["add_basis"]) == ("te-free", "rb-5", "cross_position", "VERIFIED_NEED")
    assert move["drop"]["surplus"] == {"position": "RB", "count": 5, "count_after": 4, "depth_target": 4}
    # RB is chosen over the equally eligible WR because more waiver RBs reach his expert range (3 vs 2); positional ranks are never compared.
    assert [(option["player_id"], option["blocker"], option["replacement"]["comparable_count"]) for option in move["cross_position"]["options"]] == [
        ("rb-5", None, 3), ("wr-5", None, 2)]
    assert (move["rest_of_season"]["roster"], move["ros_materiality"]["state"], move["replacement_context"]["state"]) == ("te-1", "CLOSE_CALL", "STRONG")
    assert move["value_combination"] == "CROSS_POSITION_RELEASE" and move["impact"].startswith("Current-week upgrade over te-1, who stays as TE depth")
    assert move["drop_safety"]["state"] == "SUPPORTED" and move["drop"]["reason"].endswith(
        "Every starting slot, including FLEX, can still be filled this week and for the rest of the season. Ranks are not compared across positions.")
    assert any(text.startswith("Cross-position release:") and "No same-position release was verified: te-free ranks ahead of te-1" in text for text in move["disclosures"])
    assert (result["verdict"]["state"], result["verdict"]["counts"]["executable"]) == ("ACT", 1)
    status = result["ros_value"]["drop_status"]
    assert (status["rb-5"]["state"], status["te-1"]["state"]) == ("SAFE", "PROTECTED")
    rb_view = player_value_context(result, result["ros_value"]["roster"]["rb-5"], "rb-5", rostered=True)
    assert rb_view["materiality"]["label"] == "CROSS-POSITION RELEASE" and "never on a cross-position rank comparison" in rb_view["materiality"]["reason"]


def test_te_upgrade_releases_a_clearly_beaten_bench_te_before_any_other_position():
    roster = starters_core() + surplus_bench() + [player("te-2", "TE", "KC", starter=False)]
    move = surplus_league(roster, rest={"te-2": ros_range("TE", 40, 38, 42)})["moves"][0]
    assert (move["decision"], move["state_label"], move["drop"]["player_id"], move["drop"]["basis"], move["drop"]["role"]) == (
        "ADD_DROP", "ADD + DROP", "te-2", "rest_of_season", "BENCH")
    assert "cross_position" not in move


def test_candidate_better_this_week_but_not_rest_of_season_never_releases_a_player_at_another_position():
    result = surplus_league(rest={"te-free": ros_range("TE", 25, 24, 26), "te-alt": ros_range("TE", 26, 24, 28)})
    move = result["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"], move["value_combination"]) == ("MONITOR", None, "ROSTER_ROS_STRONGER", "B_SHORT_TERM")
    assert move["monitor_detail"] == ("te-1 ranks ahead of te-free for the rest of the season (TE ROS ECR 22.0 vs 25.0; lower is better). "
                                      "The current-week edge is short-term, so te-1 is kept.")
    assert [backup["claim"]["state"] for backup in move["fallbacks"]] == ["MONITOR"]
    assert result["ros_value"]["drop_status"]["rb-5"]["state"] != "SAFE" and result["verdict"]["counts"]["executable"] == 0


def rb_need_league(flex_fresh=True):
    """Three RBs (below the target of 4) and six WRs; rb-free is a rest-of-season RB upgrade on bye this week, so not a current-week one."""
    flex = {**player("wr-3", "WR", "HOU", index=6), **({} if flex_fresh else {"health_freshness_state": "STALE"})}
    roster = starters_core(flex) + [player("rb-3", "RB", "MIA", starter=False), player("wr-4", "WR", "NE", starter=False),
                                    player("wr-5", "WR", "SF", starter=False), player("wr-6", "WR", "BUF", starter=False)]
    return decide(roster, [candidate("rb-free", "RB", "MIN"), candidate("wr-fa-1", "WR", "NO"), candidate("wr-fa-2", "WR", "CLE")], slots=FULL_SLOTS,
                  byes=("MIN", "MIA", "NE", "SF"), this_week={key: SURPLUS_WEEK[key] for key in ("qb", "rb-1", "rb-2", "wr-1", "wr-2", "wr-3", "te-1", "k", "def")},
                  rest_of_season={**{key: SURPLUS_ROS[key] for key in ("qb", "rb-1", "rb-2", "wr-1", "wr-2", "wr-3", "te-1", "k", "def")},
                                  "rb-3": ros_range("RB", 45, 40, 50), "rb-free": ros_range("RB", 38, 35, 41), "wr-4": ros_range("WR", 15, 15, 16),
                                  "wr-5": ros_range("WR", 29, 27, 31), "wr-6": ros_range("WR", 30, 26, 34), "wr-fa-1": ros_range("WR", 32, 28, 36),
                                  "wr-fa-2": ros_range("WR", 35, 30, 40)})


@pytest.mark.parametrize("flex_fresh,drop", [(True, "wr-6"), (False, "wr-5")])
def test_rest_of_season_need_releases_surplus_depth_without_breaking_flex(flex_fresh, drop):
    result = rb_need_league(flex_fresh)
    [move] = result["moves"]
    assert (move["kind"], move["decision"], move["add"]["player_id"], move["drop"]["player_id"], move["drop"]["add_basis"]) == (
        "DEPTH_UPGRADE", "ADD_DROP", "rb-free", drop, "VERIFIED_NEED")
    assert move["current_week"]["text"] == "Bench depth move: your current-week lineup is unchanged."
    assert move["impact"] == f"Adds RB depth for the rest of the season while rb-3 stays; your current-week lineup is unchanged; {drop} (WR), surplus depth with strong waiver replacement, is released"
    keep = {entry["player_id"]: entry for entry in result["drop_candidates"]["players"]}
    if flex_fresh:
        assert keep["wr-5"]["state"] == "RELEASABLE"
    else:
        # wr-6 is the only bench player who can fill FLEX this week (wr-3's health is unverified and the rest are on bye), so he is kept.
        assert keep["wr-6"]["state"] == "KEEP" and "would leave fewer starting slots covered this week" in " ".join(keep["wr-6"]["reasons"])


def test_protected_and_starting_players_are_never_released_across_positions():
    questionable = player("wr-1", "WR", "DAL", index=3, health="QUESTIONABLE")
    roster = [questionable if item["player_id"] == "wr-1" else item for item in starters_core()]
    roster += [player("rb-3", "RB", "MIA", starter=False), player("rb-4", "RB", "PIT", starter=False), player("wr-4", "WR", "NE", starter=False),
               player("wr-5", "WR", "SF", starter=False), player("wr-6", "WR", "BUF", starter=False)]
    result = surplus_league(roster, week={"wr-6": rank("WR", 40)}, rest={"rb-1": ros_range("RB", 60, 55, 65), "wr-4": ros_range("WR", 27, 25, 29),
                                                                          "wr-5": ros_range("WR", 28, 26, 30), "wr-6": ros_range("WR", 15, 15, 16)})
    move = result["moves"][0]
    assert result["ros_value"]["protected"]["wr-5"] == "Backup for wr-1 (Questionable) at WR this week."
    weakest_starter = surplus_league(rest={"rb-1": ros_range("RB", 60, 55, 65)})["moves"][0]
    assert (weakest_starter["drop"]["player_id"], weakest_starter["drop"]["position"]) == ("rb-5", "RB")
    assert (move["decision"], move["drop"]["player_id"], move["drop"]["position"]) == ("ADD_DROP", "wr-4", "WR")
    assert result["ros_value"]["drop_status"]["rb-1"]["state"] == "PROTECTED" and all(option["player_id"] != "wr-5" for option in move["cross_position"]["options"])


def test_player_whose_game_has_kicked_off_is_never_released_across_positions():
    result = surplus_league(locked_games=(("ARI", "MIN"),))
    move = result["moves"][0]
    assert (move["decision"], move["drop"]["player_id"]) == ("ADD_DROP", "rb-4")
    assert result["ros_value"]["drop_status"]["rb-5"] == {"state": "PROTECTED", "reason": "His game has already kicked off this week, so his roster spot is locked."}


def test_stale_rest_of_season_evidence_never_authorizes_a_cross_position_release():
    stale = {key: {**value, "source_age_seconds": 752400, "source_date": "2026-11-07"} for key, value in SURPLUS_ROS.items()}
    result = surplus_league(rest=stale)
    move = result["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"], "cross_position" in move) == ("MONITOR", None, "ROS_VALUE_UNAVAILABLE", False)
    assert {entry["state"] for entry in result["drop_candidates"]["players"]} == {"UNVERIFIED"}
    plan = build_manager_plan(result)
    assert plan["best_move"] is None and plan["headline"].startswith("MONITOR te-free") and plan["drop_candidates"] == []


def test_unverified_ownership_blocks_the_plan_and_every_release():
    result = surplus_league(pool_allowed=False, pool_blockers=["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"])
    plan = build_manager_plan(result)
    assert (result["verdict"]["state"], result["moves"], result["drop_candidates"]["players"]) == ("BLOCKED", [], [])
    assert (plan["state"], plan["best_move"], plan["blockers"]) == ("BLOCKED", None, ["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"])


def test_unranked_bench_player_is_not_treated_as_the_weakest_release():
    rest = {key: value for key, value in SURPLUS_ROS.items() if key != "rb-5"}
    result = decide(starters_core() + surplus_bench(), FREE_AGENTS, this_week=SURPLUS_WEEK, rest_of_season=rest, slots=FULL_SLOTS)
    assert result["moves"][0]["drop"]["player_id"] == "rb-4"
    entry = next(item for item in result["drop_candidates"]["players"] if item["player_id"] == "rb-5")
    assert entry["state"] == "UNVERIFIED" and entry["reasons"] == ["Not ranked here: no fresh rest-of-season rank (unranked); an unranked player is not treated as worse."]


def test_contradictory_team_needs_fail_closed_for_cross_position_releases():
    roster = starters_core() + surplus_bench()
    settings = league_settings_contract({"roster_positions": [*FULL_SLOTS, "BN", "BN"], "scoring_settings": {"rec": 1}})
    page_needs = team_needs_contract([*({"position": item["position"]} for item in roster), {"position": "RB"}], settings)
    result = surplus_league(team_needs=page_needs)
    move = result["moves"][0]
    assert result["team_needs"]["state"] == "CONTRADICTORY"
    assert (move["decision"], move["drop"], move["drop_blocker"]) == ("MONITOR", None, "ROS_EDGE_NOT_MATERIAL")
    assert "A release at a different position is not evaluated: The page's team-needs result disagrees with your active roster at RB, FLEX" in move["monitor_detail"]
    assert surplus_league(team_needs=team_needs_contract(roster, settings))["team_needs"]["state"] == "AVAILABLE"


def test_contingent_claims_are_verified_one_by_one_and_shared_with_the_move_checker():
    result = surplus_league()
    move = result["moves"][0]
    assert [(backup["player_id"], backup["claim"]["state"], (backup["claim"]["drop"] or {}).get("player_id")) for backup in move["fallbacks"]] == [("te-alt", "ADD_DROP", "rb-5")]
    checker = selected_player_priority(result, "te-1")
    assert (checker["state"], checker["role"], checker["move"]["add"]["player_id"], checker["move"]["drop"]["player_id"]) == ("IN_PRIORITY_MOVE", "REPLACED", "te-free", "rb-5")
    assert [(option["add_id"], option["state"], option["drop"]) for option in checker["options"]] == [("te-free", "ADD_DROP", "rb-5"), ("te-alt", "ADD_DROP", "rb-5")]
    assert selected_player_priority(result, "rb-5")["role"] == "DROP"
    unrelated = selected_player_priority(result, "wr-4")
    assert (unrelated["state"], unrelated["drop_candidate"]["state"]) == ("NO_PRIORITY_MOVE", "KEEP")


def test_drop_candidates_and_manager_plan_restate_the_shared_decision():
    result = surplus_league()
    order = [(entry["player_id"], entry["state"]) for entry in result["drop_candidates"]["players"]]
    assert order == [("rb-5", "VERIFIED_DROP"), ("rb-4", "RELEASABLE"), ("wr-5", "RELEASABLE"), ("rb-3", "KEEP"), ("wr-4", "KEEP")]
    assert result["team_needs"]["positions"]["TE"]["depth_status"] == "BELOW_TARGET"
    market = {"state": "AVAILABLE", "label": "MARKET HISTORY AVAILABLE", "scope_text": "Weeks 1–10",
              "budget_context": {"state": "AVAILABLE", "total": 10, "distribution": {"n": 10, "median_remaining": 81}},
              "position_summaries": {"TE": {"text": "TE (Weeks 1–10): 10 completed claims.", "contested_bids": {"text": "$9 (N=1, single observation)"},
                                            "uncontested_bids": {"text": "$0–$11, median $3 (N=9)"}}}}
    result["moves"][0]["market"] = {"lines": ["Player history: NO LEAGUE CLAIM HISTORY for te-free in Weeks 1–10.", "TE (Weeks 1–10): 10 completed claims."]}
    plan = build_manager_plan(result, market=market)
    assert (plan["state"], plan["headline"], plan["best_move"]["drop"]["basis"]) == ("ACT", "ADD te-free · DROP rb-5", "cross_position")
    assert [(claim["add"], claim["state"], claim["drop"]) for claim in plan["backup_claims"]] == [("te-alt", "ADD_DROP", "rb-5")]
    assert [entry["player_id"] for entry in plan["drop_candidates"]] == ["rb-5", "rb-4", "wr-5"]
    labels = {row["position"]: row["label"] for row in plan["positions"]}
    assert labels == {"QB": "HOLD", "RB": "SURPLUS", "WR": "SURPLUS", "TE": "UPGRADE", "K": "HOLD", "DEF": "HOLD"}
    faab = plan["faab"]
    assert (faab["remaining"], faab["league_median_remaining"], faab["value_bid"], faab["guardrail"]) == (41, 81, "VALUE-BASED BID UNAVAILABLE", None)
    assert faab["player_history"] == "Player history: NO LEAGUE CLAIM HISTORY for te-free in Weeks 1–10." and plan["submits_transactions"] is False


def test_cross_position_release_needs_strong_waiver_replacement_depth_at_the_released_position():
    result = surplus_league(candidates=[candidate("te-free", "TE", "WAS"), candidate("te-alt", "TE", "ATL"), candidate("rb-fa-1", "RB", "DET")])
    move = result["moves"][0]
    assert (move["decision"], move["drop"], move["drop_blocker"]) == ("MONITOR", None, "ROS_EDGE_NOT_MATERIAL")
    assert [(option["player_id"], option["blocker"]) for option in move["cross_position"]["options"]] == [("rb-5", "REPLACEMENT_NOT_STRONG"), ("wr-5", "REPLACEMENT_NOT_STRONG")]
    assert "A release at a different position was checked: rb-5 (RB) — replacement depth limited on waivers" in move["monitor_detail"]


# Manager-facing restatements of the shared decision: display only; the decision fields they read are unchanged.

def released_bench_league(bench_ros):
    """#1 is a current-week WR upgrade that releases w, the weakest bench WR; #2 is a rest-of-season depth add (y) whose intent named w first."""
    bench = {"w": 50, **bench_ros}
    roster = [player("s", "WR", "KC", index=0), *(player(player_id, "WR", "BUF", starter=False) for player_id in bench)]
    return decide(roster, [candidate("x", "WR", "DEN"), candidate("y", "WR", "LV")], this_week={"s": rank("WR", 30), "x": rank("WR", 10), "y": rank("WR", 45)},
                  rest_of_season={"s": ros("WR", 10), "x": ros("WR", 25), "y": ros("WR", 40), **{player_id: ros("WR", ecr) for player_id, ecr in bench.items()}})


@pytest.mark.parametrize("bench_ros,decision,drop,over,separation,reason,why,impact", [
    ({"w2": 45}, "ADD_DROP", "w2", "w2", "UNANIMOUS", None, "Rest-of-season WR consensus rank 40.0 vs 45.0 for your weakest bench WR (lower is better).",
     "Rest-of-season depth upgrade (bench); your current-week lineup is unchanged"),
    ({"w2": 30, "w3": 20}, "MONITOR", None, "w2", None, "NO LONGER AN UPGRADE AFTER THE HIGHER-PRIORITY MOVES.",
     "Rest-of-season WR consensus rank 40.0 vs 30.0 for your weakest bench WR (lower is better).",
     "Rest-of-season bench add, not a clear upgrade over w2; your current-week lineup is unchanged"),
    ({}, "MONITOR", None, None, None, NO_SAFE_DROP_REASON,
     "Rest-of-season WR consensus rank 40.0 (lower is better); no ranked bench WR is left to compare after the higher-priority moves.",
     "Rest-of-season WR bench add; no ranked bench WR is left to compare after the higher-priority moves; your current-week lineup is unchanged"),
])
def test_depth_move_after_a_higher_priority_release_compares_with_the_bench_player_still_on_the_roster(bench_ros, decision, drop, over, separation, reason, why, impact):
    result = released_bench_league(bench_ros)
    first, second = result["moves"]
    assert (first["decision"], first["drop"]["player_id"]) == ("ADD_DROP", "w")
    assert (second["kind"], second["add"]["player_id"], second["decision"], (second["drop"] or {}).get("player_id")) == ("DEPTH_UPGRADE", "y", decision, drop)
    assert ((second["over"] or {}).get("player_id"), (second["materiality"] or {}).get("state"), second["reason"]) == (over, separation, reason)
    assert (second["why"], second["impact"]) == (why, impact) and " w (" not in (second["materiality_text"] or "")
    assert ("w is already released by a higher-priority move, so " + ("this compares against your weakest bench WR still on the roster." if over
                                                                      else "no ranked bench WR is left to compare.")) in second["disclosures"]
    wr_row = next(row for row in build_manager_plan(result)["positions"] if row["position"] == "WR")["detail"]
    assert " over w ·" not in wr_row and "w released by #1" in wr_row
    released = selected_player_priority(result, "w")
    assert (released["role"], released["move"]["priority"]) == ("DROP", 1) and second["released_over"]["player_id"] == "w"
    # The re-pointed comparison is display only: the Move Checker links that bench player only to a move that releases him.
    if over:
        compared = selected_player_priority(result, over)
        assert (compared["role"], (compared["move"] or {}).get("priority")) == (("DROP", 2) if drop else (None, None))


def test_a_move_without_a_supported_add_is_never_restated_as_an_empty_add():
    roster = [player("k", "K", "JAX", index=0), player("wr", "WR", "KC", index=1)]
    result = decide(roster, [candidate("wr-free", "WR", "DEN")], slots=("K", "WR"), byes=("JAX",), this_week={"wr": rank("WR", 10), "wr-free": rank("WR", 40)})
    [move] = result["moves"]
    assert (move["kind"], move["decision"], move["add"], move["state_label"]) == ("MUST_FILL", "MONITOR", None, "MONITOR — NO VERIFIED REPLACEMENT")
    checker = selected_player_priority(result, "k")
    assert (checker["role"], checker["move"]["add_line"], checker["options"]) == ("SLOT", "NO ADD RECOMMENDED", [])
    plan = build_manager_plan(result)
    assert plan["monitor"][0]["add_line"] == "NO ADD RECOMMENDED"
    assert next(row for row in plan["positions"] if row["position"] == "K")["detail"].endswith("#1 MONITOR — NO VERIFIED REPLACEMENT: no add recommended")
    # A supported add keeps the Priority Moves wording: ADD when executable, CANDIDATE while monitored.
    executable = one_wr_starter(this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)})
    monitored = decide([player("wr-start", "WR", "KC", index=0), player("rb-bench", "RB", "BUF", starter=False)], [candidate("wr-free", "WR", "DEN")],
                       this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)})
    assert [selected_player_priority(item, "wr-start")["move"]["add_line"] for item in (executable, monitored)] == ["ADD wr-free", "CANDIDATE wr-free"]


def test_lookup_drop_status_is_protected_only_under_a_protection_rule():
    def shown(result, player_id):
        status = roster_player_status(result, player_id)
        return status["drop_status"]["label"], (status["roster_spot"] or {}).get("state")

    surplus = surplus_league()
    assert (surplus["ros_value"]["drop_status"]["rb-4"]["state"], "rb-4" in surplus["ros_value"]["protected"]) == ("PROTECTED", False)
    assert [shown(surplus, player_id) for player_id in ("rb-5", "rb-4", "rb-3", "te-1")] == [
        ("VERIFIED DROP", "VERIFIED_DROP"), ("NO SAME-POSITION UPGRADE", "RELEASABLE"), ("NO SAME-POSITION UPGRADE", "KEEP"), ("PROTECTED", None)]
    locked = surplus_league(locked_games=(("ARI", "MIN"),))
    unranked = decide(starters_core() + surplus_bench(), FREE_AGENTS, this_week=SURPLUS_WEEK, slots=FULL_SLOTS,
                      rest_of_season={key: value for key, value in SURPLUS_ROS.items() if key != "rb-5"})
    backup = decide([player("rb-start", "RB", "KC", index=0, health="QUESTIONABLE"), player("rb-backup", "RB", "BUF", starter=False)],
                    [candidate("rb-free", "RB", "DEN")], slots=("RB",), this_week={"rb-start": rank("RB", 20), "rb-backup": rank("RB", 35), "rb-free": rank("RB", 25)},
                    rest_of_season={"rb-start": ros("RB", 10), "rb-backup": ros("RB", 70), "rb-free": ros("RB", 30)})
    same_position_args = ([player("wr-a", "WR", "KC", index=0), {**player("wr-b", "WR", "BUF", index=1), "health_freshness_state": "STALE"},
                           player("wr-c", "WR", "CIN", starter=False)], [candidate("wr-s1", "WR", "DEN"), candidate("wr-s2", "WR", "LAR")])
    same_position_kwargs = dict(slots=("WR", "WR"), capacity=4,
                                this_week={"wr-a": rank("WR", 10), "wr-b": rank("WR", 20), "wr-c": rank("WR", 50), "wr-s1": rank("WR", 60), "wr-s2": rank("WR", 70)},
                                rest_of_season={"wr-a": ros("WR", 5), "wr-b": ros("WR", 8), "wr-c": ros("WR", 50), "wr-s1": ros("WR", 10), "wr-s2": ros("WR", 15)})
    same_position = decide(*same_position_args, **same_position_kwargs)
    assert shown(locked, "rb-5") == ("PROTECTED", "KEEP") and shown(unranked, "rb-5") == ("UNVERIFIED", "UNVERIFIED")
    assert shown(backup, "rb-backup") == ("PROTECTED", "KEEP") and shown(same_position, "wr-c")[0] == "RELEASABLE FOR A SAME-POSITION UPGRADE"
    # With both clearly better WRs on bye, wr-c is kept by the post-move lineup check, not by value: still PROTECTED.
    coverage = decide(*same_position_args, byes=("DEN", "LAR"), **same_position_kwargs)
    assert coverage["ros_value"]["drop_status"]["wr-c"]["state"] == "PROTECTED" and shown(coverage, "wr-c") == ("PROTECTED", "KEEP")
    for result in (surplus, locked, unranked, backup, same_position, coverage):
        for entry in result["drop_candidates"]["players"]:
            label, spot = shown(result, entry["player_id"])
            assert (label == "VERIFIED DROP") == (spot == "VERIFIED_DROP") and not (label == "PROTECTED" and spot != "KEEP")


def test_priority_drop_lines_state_what_each_claim_does_with_the_roster():
    def lines(result):
        return {player_id: entry["drop_line"]["text"] for player_id, entry in priority_by_player(result).items()}

    assert lines(surplus_league()) == {"te-free": "rb-5 (RB) — verified by Priority Move #1", "te-alt": "rb-5 (RB) — verified backup claim for Priority Move #1"}
    assert lines(one_wr_starter(this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)})) == {"wr-free": "Not needed — open roster spot (Priority Move #1)"}
    monitored = decide([player("wr-start", "WR", "KC", index=0), player("rb-bench", "RB", "BUF", starter=False)], [candidate("wr-free", "WR", "DEN")],
                       this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 10)})
    assert lines(monitored) == {"wr-free": "None verified (MONITOR — ROS VALUE UNAVAILABLE, Priority Move #1)"}
    questionable = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-q", "WR", "DEN", health="QUESTIONABLE")],
                          this_week={"wr-start": rank("WR", 30), "wr-q": rank("WR", 10)}, capacity=2)
    assert lines(questionable) == {"wr-q": "Not evaluated — no supported ADD exists yet (Priority Move #1)"}
    assert lines(surplus_league(pool_allowed=False, pool_blockers=["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"])) == {}


# --- waiver.low_cost_drop.v1 ------------------------------------------------------------------------------------------------------------

def bench_with(player_id, **changes):
    return [({**item, **changes} if item["player_id"] == player_id else item) for item in surplus_bench()]


DEF_UPGRADE_WEEK = {"def": rank("DEF", 14, expert_best_rank=8, expert_worst_rank=20), "def-free": rank("DEF", 8, expert_best_rank=4, expert_worst_rank=15)}
DEF_UPGRADE_ROS = {"def-free": ros_range("DEF", 10, 6, 15), "def": ros_range("DEF", 12, 8, 16)}


DEF_MATERIAL_WEEK = {"def": rank("DEF", 14, expert_best_rank=8, expert_worst_rank=20), "def-free": rank("DEF", 3, expert_best_rank=2, expert_worst_rank=4)}
WR_POOL = [candidate("wr-fa-1", "WR", "NO"), candidate("wr-fa-2", "WR", "CLE")]


def def_upgrade(bench=None, *, week=DEF_UPGRADE_WEEK, rest=None, candidates=None, **overrides):
    return surplus_league(starters_core() + (bench if bench is not None else bench_with("wr-5", health_state="OUT")),
                          candidates=[candidate("def-free", "DEF", "NO")] + list(candidates or []), week=week, rest={**DEF_UPGRADE_ROS, **(rest or {})}, **overrides)


SAME_WEEK = {"wr-hot": rank("WR", 9, expert_best_rank=5, expert_worst_rank=14)}
SAME_ROS = {"wr-hot": ros_range("WR", 22, 18, 26)}


def wr_upgrade(bench=None, *, candidates=None, **overrides):
    """OPTIONAL same-position upgrade: wr-hot over the FLEX wr-3 (overlapping week ranges). No bench WR is clearly beaten for the rest of the
    season, the replaced starter is stronger, and no cross-position basis exists, so only the low-cost fallback can release anyone."""
    return surplus_league(starters_core() + (bench if bench is not None else bench_with("wr-5", health_state="OUT")),
                          candidates=[candidate("wr-hot", "WR", "NO")] + (WR_POOL if candidates is None else list(candidates)),
                          week=SAME_WEEK, rest=SAME_ROS, **overrides)


def released(result, player_id="wr-5"):
    return any((move.get("drop") or {}).get("player_id") == player_id for move in result["moves"])


def test_clearly_beaten_replaced_defense_is_released_before_any_low_cost_release():
    # QA P1: an existing verified release (the replaced starter is clearly behind for the rest of the season) wins over the Out bench WR.
    result = def_upgrade(rest={"def-free": ros_range("DEF", 10, 6, 13), "def": ros_range("DEF", 25, 22, 28)})
    [move] = result["moves"]
    assert (move["decision"], move["drop"]["player_id"], move["drop"]["basis"], move["drop"]["role"]) == ("ADD_DROP", "def", "rest_of_season", "REPLACED_STARTER")
    assert not released(result)


@pytest.mark.parametrize("wr5_ros,pool", [(ros_range("WR", 2, 1, 3), WR_POOL), (ros_range("WR", 28, 26, 30), WR_POOL), (ros_range("WR", 28, 26, 30), [])])
def test_optional_cross_position_upgrade_never_releases_an_out_bench_player(wr5_ros, pool):
    # Guardian repro: an OPTIONAL (overlapping ranges) DEF upgrade is neither REQUIRED/MATERIAL nor at WR, so the Out WR is kept, whatever his
    # rest-of-season rank (WR2) or how replaceable he is.
    result = def_upgrade(rest={"wr-5": wr5_ros}, candidates=pool)
    [move] = [move for move in result["moves"] if move["position"] == "DEF"]
    assert move["urgency"] == "OPTIONAL" and move["decision"] == "MONITOR" and move["drop"] is None and not released(result)


def test_material_upgrade_releases_the_out_surplus_wr_when_wr_replacement_is_strong():
    result = def_upgrade(week=DEF_MATERIAL_WEEK, candidates=WR_POOL)
    [move] = [move for move in result["moves"] if move["position"] == "DEF"]
    assert move["urgency"] == "MATERIAL" and move["decision"] == "ADD_DROP" and move["drop"]["player_id"] == "wr-5"
    # The existing cross-position release reaches the same surplus WR first; low-cost is only the fallback.
    assert move["drop"]["basis"] == "cross_position"


def test_material_upgrade_without_strong_replacement_releases_only_in_the_final_week():
    earlier = def_upgrade(week=DEF_MATERIAL_WEEK, final_week=WEEK + 1)
    assert not released(earlier)
    final = def_upgrade(week=DEF_MATERIAL_WEEK, final_week=WEEK)
    [move] = final["moves"]
    assert (move["decision"], move["state_label"]) == ("ADD_DROP", "ADD + DROP — PLAYER WHO CANNOT PLAY THIS WEEK")
    assert (move["drop"]["player_id"], move["drop"]["basis"]) == ("wr-5", "low_week_cost")
    assert move["drop"]["reason"].startswith("Out this week; WR depth stays at 4 of 4 after the release. This is the league's final fantasy week")
    assert move["drop"]["surplus"] == {"position": "WR", "count": 5, "count_after": 4, "depth_target": 4}
    assert move["value_combination"] == "LOW_COST_RELEASE" and "def, who stays on your roster" in move["impact"]
    assert any(text.startswith("Low-cost release: wr-5 cannot play this week") for text in move["disclosures"])
    assert {entry["player_id"]: entry["state"] for entry in final["drop_candidates"]["players"]}["wr-5"] == "VERIFIED_DROP"
    view = player_value_context(final, final["ros_value"]["roster"]["wr-5"], "wr-5", rostered=True)
    assert view["materiality"]["label"] == "LOW-COST RELEASE"


@pytest.mark.parametrize("health,why", [("OUT", "Out this week"), ("IR", "On IR this week")])
def test_same_position_optional_upgrade_releases_an_out_or_ir_bench_wr_with_strong_replacement(health, why):
    result = wr_upgrade(bench_with("wr-5", health_state=health))
    [move] = [move for move in result["moves"] if move["kind"] == "CURRENT_WEEK_UPGRADE"]
    assert (move["urgency"], move["decision"], move["drop"]["player_id"], move["drop"]["basis"]) == ("OPTIONAL", "ADD_DROP", "wr-5", "low_week_cost")
    assert move["drop"]["reason"].startswith(f"{why}; WR depth stays at 5 of 4 after the release.")
    assert "REPLACEMENT DEPTH STRONG" in move["drop"]["reason"] and move["drop"]["replacement"]["state"] == "STRONG"
    assert "Ranks are not compared across positions." not in move["drop"]["reason"]


def test_same_position_low_cost_release_needs_strong_replacement_outside_the_final_week():
    assert not released(wr_upgrade(candidates=[], final_week=WEEK + 1))
    assert released(wr_upgrade(candidates=[], final_week=WEEK))


def test_low_cost_release_names_the_later_weeks_given_up():
    move = [move for move in wr_upgrade(final_week=WEEK + 1)["moves"] if move["kind"] == "CURRENT_WEEK_UPGRADE"][0]
    assert f"Releasing him gives up whatever he could score in Week {WEEK + 1} (WR ROS ECR 28.0)." in move["drop"]["reason"]


def test_without_a_low_cost_release_the_current_defense_rule_stands():
    result = surplus_league(candidates=[candidate("def-free", "DEF", "NO")], week=DEF_UPGRADE_WEEK, rest=DEF_UPGRADE_ROS)
    [move] = result["moves"]
    assert move["decision"] == "MONITOR" and move["drop"] is None


def test_out_bench_player_at_a_position_at_its_depth_target_is_not_released():
    # Only four WRs (at the target of 4): a cross-position release would drop WR below target, even in the final week.
    bench = [item for item in bench_with("wr-5", health_state="OUT") if item["player_id"] != "wr-4"]
    assert not released(def_upgrade(bench, week=DEF_MATERIAL_WEEK, final_week=WEEK))


@pytest.mark.parametrize("changes", [{"health_state": "QUESTIONABLE"}, {"health_state": "OUT", "health_freshness_state": "STALE"}])
def test_questionable_or_stale_out_bench_player_keeps_the_current_rule(changes):
    assert not released(wr_upgrade(bench_with("wr-5", **changes)))
    assert not released(def_upgrade(bench_with("wr-5", **changes), week=DEF_MATERIAL_WEEK, final_week=WEEK))


def test_low_cost_release_falls_back_when_post_move_lineup_safety_fails(monkeypatch):
    import services.waiver_roster_decision as engine
    original = engine._post_move_safety

    def unsafe_for_wr5(add, member, context):
        if member["id"] == "wr-5":
            return {"state": "UNSAFE", "reason": "test: lineup would break"}
        return original(add, member, context)
    monkeypatch.setattr(engine, "_post_move_safety", unsafe_for_wr5)
    assert not released(wr_upgrade())
    [move] = def_upgrade(week=DEF_MATERIAL_WEEK, final_week=WEEK)["moves"]
    assert move["drop"] is None or move["drop"]["player_id"] != "wr-5"


def test_protected_out_bench_player_is_never_a_low_cost_release(monkeypatch):
    import services.waiver_roster_decision as engine
    original = engine._drop_hold

    def protect_wr5(member, context):
        if member["id"] == "wr-5":
            return "PROTECTED", "wr-5 is protected: test protection"
        return original(member, context)
    monkeypatch.setattr(engine, "_drop_hold", protect_wr5)
    assert not released(wr_upgrade()) and not released(def_upgrade(week=DEF_MATERIAL_WEEK, final_week=WEEK))


def test_locked_or_lock_unverified_out_bench_player_is_never_a_low_cost_release():
    # wr-5 plays for SF. Locked: SF's game kicked off. Unverified: SF has no game row at all (not a verified bye either).
    locked = ("SF", "SEA")
    roster_teams = [item for item in starters_core() if item["team"] in locked]
    assert not roster_teams or all(item["player_id"] != "wr-5" for item in roster_teams)
    assert not released(wr_upgrade(locked_games=(locked,)))
    schedule, bye_rows = week_evidence()
    unverified = [row for row in schedule if "SF" not in (row["home_team"], row["away_team"])]
    result = wr_upgrade(schedule_rows=unverified)
    assert result["ros_value"]["roster"]["wr-5"] and not released(result)


def test_contradictory_team_needs_never_allow_a_low_cost_release():
    roster = starters_core() + bench_with("wr-5", health_state="OUT")
    settings = league_settings_contract({"roster_positions": [*FULL_SLOTS, "BN", "BN"], "scoring_settings": {"rec": 1}})
    page_needs = team_needs_contract([*({"position": item["position"]} for item in roster), {"position": "RB"}], settings)
    result = wr_upgrade(team_needs=page_needs)
    assert result["team_needs"]["state"] == "CONTRADICTORY" and not released(result)
    assert not released(def_upgrade(week=DEF_MATERIAL_WEEK, final_week=WEEK, team_needs=page_needs))


def test_reserve_slot_out_player_is_never_a_low_cost_release():
    bench = [item for item in surplus_bench() if item["player_id"] != "wr-5"] + [{**player("wr-5", "WR", "SF", starter=False, reserve=True), "health_state": "OUT"}]
    assert not released(wr_upgrade(bench)) and not released(def_upgrade(bench, week=DEF_MATERIAL_WEEK, final_week=WEEK))


def test_final_week_bye_bench_player_is_a_low_cost_release_only_in_the_final_week():
    roster = surplus_bench()  # wr-5 plays for SF
    final = def_upgrade(roster, week=DEF_MATERIAL_WEEK, byes=("SF",), final_week=WEEK)["moves"][0]
    assert (final["drop"]["player_id"], final["drop"]["basis"]) == ("wr-5", "low_week_cost")
    assert final["drop"]["reason"].startswith("On a verified bye in the league's final fantasy week; WR depth stays at 4 of 4")
    earlier = def_upgrade(roster, week=DEF_MATERIAL_WEEK, byes=("SF",), final_week=WEEK + 1)["moves"][0]
    assert (earlier.get("drop") or {}).get("basis") != "low_week_cost"


# --- One drop judgement -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scenario", ["surplus", "out", "questionable", "rb_need"])
def test_no_player_is_both_protected_and_releasable(scenario):
    if scenario == "surplus":
        result = surplus_league()
    elif scenario == "out":
        result = surplus_league(starters_core() + bench_with("wr-5", health_state="OUT"), candidates=[candidate("def-free", "DEF", "NO")],
                                week=DEF_UPGRADE_WEEK, rest=DEF_UPGRADE_ROS)
    elif scenario == "questionable":
        questionable = player("wr-1", "WR", "DAL", index=3, health="QUESTIONABLE")
        roster = [questionable if item["player_id"] == "wr-1" else item for item in starters_core()] + surplus_bench()
        result = surplus_league(roster)
    else:
        result = rb_need_league()
    status, value_holds = result["ros_value"]["drop_status"], set(result["ros_value"]["no_same_position_upgrade"])
    released = {(move.get("drop") or {}).get("player_id") for move in result["moves"]} - {None}
    for entry in result["drop_candidates"]["players"]:
        hard = (status.get(entry["player_id"]) or {}).get("state") == "PROTECTED" and entry["player_id"] not in value_holds
        assert not (hard and entry["state"] == "RELEASABLE"), entry
        if entry["player_id"] in released:
            assert entry["state"] == "VERIFIED_DROP"
    for pid in released:
        assert pid not in result["ros_value"]["protected"]


# --- Batch W1: FAAB budget context (factual lines; never a bid number without a basis) ---------------------------------
def _faab_plan(final_week, week=16, remaining=37, guardrail=None):
    from services.waiver_roster_decision import VALUE_BID_UNAVAILABLE, _plan_faab
    decision = {"week": week, "final_week": final_week, "faab": {"state": "AVAILABLE", "remaining": remaining, "budget": 100}}
    market = {"state": "AVAILABLE", "budget_context": {"state": "AVAILABLE", "total": 6, "distribution": {"n": 6, "median_remaining": 22}}}
    move = {"position": "WR", "faab": guardrail or {}}
    return _plan_faab(decision, move, market), VALUE_BID_UNAVAILABLE


def test_faab_budget_line_states_remaining_versus_league_median_without_a_bid():
    faab, unavailable = _faab_plan(final_week=17)
    assert faab["budget_lines"] == ["You have $37 of $100 FAAB remaining; the league median remaining is $22 (6/6 teams verified)."]
    assert faab["value_bid"] == unavailable and faab["guardrail"] is None
    assert not any("bid $" in line.lower() for line in faab["budget_lines"])


def test_faab_final_week_line_only_in_the_leagues_final_fantasy_week():
    final, _ = _faab_plan(final_week=16, week=16)
    assert final["budget_lines"][-1] == "This is the league's final fantasy week: unspent FAAB has no value after this week."
    for final_week in (17, None, "16"):
        other, _ = _faab_plan(final_week=final_week, week=16)
        assert not any("final fantasy week" in line for line in other["budget_lines"])


def test_faab_unverified_balance_gives_no_budget_line_and_no_bid():
    from services.waiver_roster_decision import _plan_faab
    faab = _plan_faab({"week": 16, "final_week": 16, "faab": {"state": "UNAVAILABLE"}}, {"position": "WR"}, {})
    assert faab["budget_lines"] == ["This is the league's final fantasy week: unspent FAAB has no value after this week."]
    assert faab["league_median_remaining"] is None and faab["guardrail"] is None


def test_clear_ros_release_with_overlapping_week_ranges_says_this_week_is_a_close_call():
    # wr-free 28 (27-29) vs wr-start 30 (29-31): the week ranges overlap (SPLIT), so the move is OPTIONAL and the impact must not claim a current-week upgrade.
    result = decide(full_wr_roster(player("rb-bench", "RB", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")],
                    this_week={"wr-start": rank("WR", 30), "wr-free": rank("WR", 28)},
                    rest_of_season={"wr-start": ros("WR", 45), "wr-free": ros("WR", 30), "rb-bench": ros("RB", 90)})
    move = result["moves"][0]
    assert (move["decision"], move["drop"]["player_id"], move["urgency"]) == ("ADD_DROP", "wr-start", "OPTIONAL")
    assert move["impact"] == "Clear rest-of-season upgrade over wr-start; this week is a close call"


def test_move_checker_restates_the_priority_move_when_the_selected_player_is_its_drop():
    import re
    from pathlib import Path
    from jinja2 import Environment
    from services.waiver_roster_decision import selected_player_priority
    result = decide(full_wr_roster(player("rb-bench", "RB", "BUF", starter=False)), [candidate("wr-free", "WR", "DEN")], this_week=WR_UPGRADE,
                    rest_of_season={"wr-start": ros("WR", 45), "wr-free": ros("WR", 30), "rb-bench": ros("RB", 90)})
    assert (result["moves"][0]["decision"], result["moves"][0]["drop"]["player_id"]) == ("ADD_DROP", "wr-start")
    shared = selected_player_priority(result, "wr-start")
    assert (shared["releases_selected"], shared["priority"], shared["add"], shared["selected_week_ecr"]) == (True, 1, "wr-free", 30.0)
    source = (Path(__file__).resolve().parents[1] / "templates" / "waivers.html").read_text()
    start = source.index('<article class="wda-suggestion" id="selected-waiver-primary">')
    end = source.index("</article>", start) + len("</article>")
    template = Environment().from_string(source[start:end])

    def render(shared_view):
        html = template.render(shared=shared_view, selected_player={"player": "wr-start", "position": "WR"}, selected_result={}, selected_comparisons=[],
                               primary=None, selected_decision="NO_ACTIONABLE_UPGRADE", selected_secondary={}, selected_drop={}, production_label="")
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))

    text = render(shared)
    assert "Priority Move #1: ADD wr-free → DROP this player" in text and "NO ACTIONABLE UPGRADE" not in text
    assert "wr-start — released by Priority Move #1 (ADD wr-free)." in text and "No drop suggested" not in text
    assert "This-week consensus ECR 30.0" in text and "Current-horizon consensus rank unavailable" not in text
    # A player no move releases keeps the informational no-upgrade text.
    other = render(selected_player_priority(result, "rb-bench"))
    assert "NO ACTIONABLE UPGRADE" in other and "DROP this player" not in other


def test_move_checker_never_labels_a_cross_position_drops_ros_ecr_as_this_week():
    import re
    from pathlib import Path
    from jinja2 import Environment
    from services.waiver_roster_decision import selected_player_priority
    result = surplus_league(week={"rb-5": rank("RB", 55)})
    move = result["moves"][0]
    assert (move["decision"], move["drop"]["player_id"], move["drop"]["basis"], move["drop"]["drop_ecr"]) == ("ADD_DROP", "rb-5", "cross_position", 42.0)
    shared = selected_player_priority(result, "rb-5")
    assert (shared["role"], shared["releases_selected"], shared["selected_week_ecr"]) == ("DROP", True, 55.0)
    source = (Path(__file__).resolve().parents[1] / "templates" / "waivers.html").read_text()
    start = source.index('<article class="wda-suggestion" id="selected-waiver-primary">')
    template = Environment().from_string(source[start:source.index("</article>", start) + len("</article>")])

    def render(view):
        html = template.render(shared=view, selected_player={"player": "rb-5", "position": "RB"}, selected_result={}, selected_comparisons=[],
                               primary=None, selected_decision="NO_ACTIONABLE_UPGRADE", selected_secondary={}, selected_drop={}, production_label="")
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))

    text = render(shared)
    assert "This-week consensus ECR 55.0" in text and "This-week consensus ECR 42" not in text
    # Without a this-week rank on the drop-candidate row the value is None, never the ROS number.
    result["drop_candidates"]["players"] = [{**item, "week_ecr": None} if item["player_id"] == "rb-5" else item
                                            for item in result["drop_candidates"]["players"]]
    unranked = selected_player_priority(result, "rb-5")
    assert unranked["selected_week_ecr"] is None and "This-week consensus ECR" not in render(unranked)


def test_move_checker_restates_the_move_for_a_kept_starter_and_scopes_the_production_check():
    import re
    from pathlib import Path
    from jinja2 import ChainableUndefined, Environment
    from services.waiver_roster_decision import selected_player_priority
    from tests.test_waiver_playoff_push import candidate, decide, player, rank, ros  # the playoff-push DEF fixtures (same roster engine)
    # Priority Move #1 adds PIT by releasing the bench DAL; the starter CIN is kept and his DEF slot is upgraded.
    roster = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    result = decide(roster, [candidate("PIT", "DEF", "PIT"), candidate("NO", "DEF", "NO")], slots=("DEF",),
                    this_week={"CIN": rank("DEF", 20), "DAL": rank("DEF", 25), "PIT": rank("DEF", 2), "NO": rank("DEF", 30)},
                    rest_of_season={"CIN": ros("DEF", 12), "DAL": ros("DEF", 30), "PIT": ros("DEF", 5), "NO": ros("DEF", 3)})
    assert [(m["decision"], m["add"]["player"], m["drop"]["player"]) for m in result["moves"] if m["decision"] == "ADD_DROP"] == [("ADD_DROP", "PIT", "DAL")]
    source = (Path(__file__).resolve().parents[1] / "templates" / "waivers.html").read_text()
    start = source.index("{% set primary = selected_comparisons[0] if selected_comparisons else none %}")
    end = source.index("\n", source.index("<p><strong>What would change this:</strong>", start))
    template = Environment(undefined=ChainableUndefined).from_string(source[start:end] + "</article></section>")
    fallback = {"decision": "NO_ACTIONABLE_UPGRADE", "evidence_level": "INSUFFICIENT",
                "roster_effect": "No available player has enough current candidate-specific evidence to support an upgrade over the selected player.",
                "reasons": ["Available candidates have screening-only or insufficient evidence; none distinguishes a supported upgrade."],
                "concerns": ["Identity, ownership, eligibility, or roster coverage evidence may be incomplete."],
                "suggested_drop": {"reason": "No selected-player drop is supported."}}

    def render(pid):
        html = template.render(selected_priority=selected_player_priority(result, pid), selected_player={"player": pid, "position": "DEF", "player_id": pid},
                               selected_result=fallback, decision=result, selected_comparisons=[])
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))

    denial = re.compile(r"NO ACTIONABLE UPGRADE|none distinguishes a supported upgrade|no candidate is a verified upgrade|No selected-player drop")
    kept = render("CIN")
    assert "Priority Move #1: ADD PIT upgrades this player's DEF slot; this player stays on your roster (the move releases DAL)" in kept
    assert "Suggested drop: Not this player — Priority Move #1 releases DAL." in kept and "DROP this player" not in kept
    assert "Production check (informational; does not override Priority Moves):" in kept and not denial.search(kept)
    released = render("DAL")
    assert "Priority Move #1: ADD PIT → DROP this player" in released and not denial.search(released)
    why = released[released.index("Why:"):released.index("Concern:")]
    assert why.startswith("Why: Priority Move #1")


# --- waiver.final_week_drop.v1 (DESIGN F1–F10) -------------------------------------------------------------------------------------------

FINAL_ROSTER = (("qb1", "QB", "KC", 0), ("wr1", "WR", "BUF", 1), ("wr2", "WR", "CIN", 2))


def final_league(final_week=WEEK, *, week=None, rest=None, roster=None, health=None, **overrides):
    """Slots QB/WR/WR; starter wr2 week 30 (25–40), ROS 15; bench wr3 week 60 (55–65), ROS 35; wr-free week 20 (10–28), ROS 40."""
    health = health or {}
    roster = roster or ([player(pid, pos, team, index=index, health=health.get(pid, "HEALTHY")) for pid, pos, team, index in FINAL_ROSTER]
                        + [player("wr3", "WR", "LAR", starter=False, health=health.get("wr3", "HEALTHY"))])
    this_week = {"qb1": rank("QB", 5), "wr1": rank("WR", 5), "wr2": rank("WR", 30, expert_best_rank=25, expert_worst_rank=40),
                 "wr3": rank("WR", 60, expert_best_rank=55, expert_worst_rank=65), "wr-free": rank("WR", 20, expert_best_rank=10, expert_worst_rank=28)}
    this_week = {key: value for key, value in {**this_week, **(week or {})}.items() if value is not None}
    rest_of_season = {"qb1": ros("QB", 5), "wr1": ros("WR", 5), "wr2": ros("WR", 15), "wr3": ros("WR", 35), "wr-free": ros("WR", 40), **(rest or {})}
    return decide(roster, [candidate("wr-free", "WR", "DEN")], this_week=this_week, rest_of_season=rest_of_season, slots=("QB", "WR", "WR"),
                  final_week=final_week, **overrides)


def drop_summary(result):
    return [(move["decision"], (move.get("drop") or {}).get("player_id"), (move.get("drop") or {}).get("basis"), move.get("confidence"), move.get("drop_blocker"))
            for move in result["moves"]]


def test_f1_final_week_releases_the_worst_this_week_bench_player_as_preliminary_when_ranges_overlap():
    result = final_league()
    [move] = result["moves"]
    assert (move["decision"], move["kind"], move["state_label"], move["value_combination"]) == (
        "ADD_DROP", "CURRENT_WEEK_UPGRADE", "ADD + DROP — CHAMPIONSHIP WEEK", "FINAL_WEEK")
    assert (move["drop"]["player_id"], move["drop"]["basis"], move["drop"]["role"], move["drop"]["rule_id"]) == ("wr3", "final_week", "BENCH", "waiver.final_week_drop.v1")
    assert move["confidence"] == "PRELIMINARY" and any(text.startswith("PRELIMINARY: expert ranges overlap") for text in move["disclosures"])
    assert any("waiver.final_week_drop.v1" in text for text in move["disclosures"])
    # ROS is not consulted: wr3 (ROS 35) is ahead of wr-free (ROS 40) for the rest of the season and is still released.
    assert "no later fantasy week exists" in move["impact"]
    assert result["verdict"]["save_faab"] is False and result["verdict"]["final_week_text"] is None


def test_f2_non_overlapping_final_week_ranges_are_established_and_material():
    result = final_league(week={"wr-free": rank("WR", 5, expert_best_rank=4, expert_worst_rank=6)})
    [move] = result["moves"]
    assert (move["decision"], move["drop"]["player_id"], move["confidence"], move["urgency"]) == ("ADD_DROP", "wr3", "ESTABLISHED", "MATERIAL")
    assert result["verdict"]["state"] == "ACT"


def test_f3_bench_player_without_a_this_week_rank_is_never_treated_as_worse():
    # Negative: ROS-only evidence for wr3 never releases him in the final week; the replaced starter (ranked) is the next eligible player.
    result = final_league(week={"wr3": None})
    [move] = result["moves"]
    assert move["drop"]["player_id"] != "wr3"
    assert (move["drop"]["player_id"], move["drop"]["role"], move["confidence"]) == ("wr2", "REPLACED_STARTER", "PRELIMINARY")


def test_f4_final_week_with_only_rest_of_season_evidence_releases_nobody_and_never_says_save_faab():
    roster = [player(pid, pos, team, index=index) for pid, pos, team, index in FINAL_ROSTER] + [player("wr3", "WR", "LAR", starter=False)]
    rest = {"qb1": ros("QB", 5), "wr1": ros("WR", 5), "wr2": ros("WR", 15), "wr3": ros("WR", 35), "wr-free": ros("WR", 4)}
    final = decide(roster, [candidate("wr-free", "WR", "DEN")], rest_of_season=rest, slots=("QB", "WR", "WR"), final_week=WEEK)
    assert final["moves"] == [] and final["verdict"]["save_faab"] is False
    # R1 (Guardian G3): without this-week ranks the verdict is INSUFFICIENT_EVIDENCE, so the line says the evidence is incomplete.
    assert final["verdict"]["state"] == "INSUFFICIENT_EVIDENCE"
    assert final["verdict"]["final_week_text"] == ("No supported add yet — this week's evidence is incomplete, so check again before kickoff; this is the last "
                                                   "fantasy week, so unspent FAAB has no later use in this season")
    # The same evidence in a non-final week keeps the existing ROS depth move (suppressed only in the final week).
    semifinal = decide(roster, [candidate("wr-free", "WR", "DEN")], rest_of_season=rest, slots=("QB", "WR", "WR"), final_week=WEEK + 1)
    assert [(move["kind"], move["drop"]["player_id"]) for move in semifinal["moves"]] == [("DEPTH_UPGRADE", "wr3")]
    assert semifinal["verdict"]["final_week_text"] is None


@pytest.mark.parametrize("week", [{"wr-free": rank("WR", 20, expert_best_rank=None, expert_worst_rank=None)},
                                  {"wr3": rank("WR", 60, expert_best_rank=None, expert_worst_rank=None),
                                   "wr2": rank("WR", 30, expert_best_rank=None, expert_worst_rank=None)}])
def test_f5_missing_expert_ranges_release_nobody(week):
    [move] = final_league(week=week)["moves"]
    assert (move["decision"], move["drop"], move["drop_blocker"]) == ("MONITOR", None, "FINAL_WEEK_SEPARATION_UNVERIFIED")


def test_f6_locked_bench_player_is_never_released_and_a_locked_candidate_is_never_added():
    [move] = final_league(locked_games=(("LAR", "SEA"),))["moves"]
    assert move["drop"]["player_id"] == "wr2"  # wr3's game has kicked off, so only the replaced starter is eligible
    locked_candidate = final_league(locked_games=(("DEN", "SEA"),))
    assert locked_candidate["moves"] == []


def test_f7_protected_health_risk_backup_is_never_released():
    result = final_league(health={"wr1": "QUESTIONABLE"})
    assert any(entry["player_id"] == "wr3" for entry in result["protect"])
    [move] = result["moves"]
    assert move["drop"]["player_id"] == "wr2" and not released(result, "wr3")


def test_f8_final_week_release_that_breaks_lineup_coverage_is_blocked(monkeypatch):
    import services.waiver_roster_decision as engine
    monkeypatch.setattr(engine, "_post_move_safety", lambda add, member, context: {"state": "UNSAFE", "reason": "The QB slot could not be filled."})
    [move] = final_league()["moves"]
    assert (move["decision"], move["drop"]) == ("MONITOR", None)
    assert move["drop_blocker"] == "LINEUP_COVERAGE"


@pytest.mark.parametrize("final_week", [WEEK + 1, None])
def test_f9_f10_non_final_weeks_are_unchanged(final_week):
    result = final_league(final_week)
    [move] = result["moves"]
    assert (move["decision"], move["drop"], move["drop_blocker"], move["value_combination"], move["state_label"]) == (
        "MONITOR", None, "ROSTER_ROS_STRONGER", "B_SHORT_TERM", "MONITOR — NO SAFE DROP VERIFIED")
    assert "confidence" not in move and result["verdict"]["final_week_text"] is None
    other = final_league(None if final_week else WEEK + 1)
    assert (other["moves"], other["verdict"]) == (result["moves"], result["verdict"])


def test_final_week_releases_an_out_bench_player_before_a_playable_one():
    # An Out bench player gives up nothing in the final week, so the existing low-cost release runs before the week-rank release.
    roster = ([player(pid, pos, team, index=index) for pid, pos, team, index in FINAL_ROSTER]
              + [player("wr3", "WR", "LAR", starter=False), player("wr4", "WR", "MIA", starter=False, health="OUT")])
    result = final_league(roster=roster, rest={"wr4": ros("WR", 20)})
    [move] = result["moves"]
    assert move["drop"]["player_id"] == "wr4" and move["drop"]["basis"] == "low_week_cost"


# --- waiver.final_week_cross_position_drop.v1 -------------------------------------------------------------------------------------------

FINAL_CROSS_RULE = "waiver.final_week_cross_position_drop.v1"


def te_hole(final_week=WEEK, *, week=None, rest=False, candidates=None, roster=None, **overrides):
    """Full 13-player roster with an empty TE slot and no TE: five RBs and five WRs (each one above its depth target of 4)."""
    roster = roster or [item for item in starters_core() if item["player_id"] != "te-1"] + surplus_bench()
    this_week = {key: value for key, value in {**SURPLUS_WEEK, **(week or {})}.items() if value is not None}
    return decide(roster, FREE_AGENTS if candidates is None else candidates, this_week=this_week, rest_of_season=SURPLUS_ROS if rest else None,
                  slots=FULL_SLOTS, empty_slots=("TE",), final_week=final_week, **overrides)


def te_move(result):
    return next(move for move in result["moves"] if move["position"] == "TE")


def unsafe_for(monkeypatch, *ids):
    """Make the post-move lineup check fail only for the named releases (the real check runs for everyone else)."""
    import services.waiver_roster_decision as engine
    real = engine._post_move_safety

    def patched(add, member, context):
        return {"state": "UNSAFE", "reason": "A starting slot could not be filled."} if member["id"] in ids else real(add, member, context)
    monkeypatch.setattr(engine, "_post_move_safety", patched)


def test_final_week_must_fill_releases_a_surplus_bench_player_at_another_position_without_rest_of_season_evidence():
    result = te_hole()
    move = te_move(result)
    assert (move["kind"], move["decision"], move["state_label"], move["value_combination"]) == ("MUST_FILL", "ADD_DROP", "ADD + DROP — CHAMPIONSHIP WEEK", "FINAL_WEEK")
    drop = move["drop"]
    # Worst this-week RB on the bench; RB and WR both have one spare, so POSITIONS order (RB before WR) decides — no cross-position rank comparison.
    assert (move["add"]["player_id"], drop["player_id"], drop["basis"], drop["role"], drop["rule_id"]) == ("te-free", "rb-5", "final_week", "CROSS_POSITION_BENCH", FINAL_CROSS_RULE)
    assert drop["cross_position_release"] is True and drop["add_ecr"] is None and drop["surplus"] == {"position": "RB", "count": 5, "count_after": 4, "depth_target": 4}
    assert move["confidence"] == "ESTABLISHED" and drop["reason"].endswith("Ranks are not compared across positions.")
    assert [(option["player_id"], option["blocker"]) for option in drop["cross_position"]["options"]] == [("rb-5", None), ("wr-4", None)]
    assert any(text.startswith("Championship-week cross-position release") for text in move["disclosures"])
    assert not any("still gated on rest-of-season" in text for text in move["disclosures"])
    assert result["verdict"]["state"] == "ACT" and result["ros_value"]["drop_status"]["rb-5"]["state"] == "SAFE"
    plan = build_manager_plan(result)
    assert plan["submits_transactions"] is False and plan["best_move"]["drop"]["player_id"] == "rb-5"


@pytest.mark.parametrize("final_week", [WEEK + 1, None])
def test_final_week_cross_position_rule_never_applies_outside_the_final_week(final_week):
    move = te_move(te_hole(final_week))
    assert move["decision"] == "MONITOR" and move["drop"] is None and move["drop_blocker"] == "ROS_VALUE_UNAVAILABLE"
    assert FINAL_CROSS_RULE not in json.dumps(move)


def test_final_week_unranked_slot_fill_is_preliminary_and_says_why():
    move = te_move(te_hole(week={"te-free": None}, candidates=[item for item in FREE_AGENTS if item["player_id"] != "te-alt"]))
    assert (move["decision"], move["drop"]["rule_id"], move["confidence"]) == ("ADD_DROP", FINAL_CROSS_RULE, "PRELIMINARY")
    assert any(text.startswith("PRELIMINARY: te-free has no current-week consensus rank") for text in move["disclosures"])


def test_final_week_cross_position_release_skips_locked_and_protected_players(monkeypatch):
    # Every bench RB's game has kicked off: none is released, and the WR surplus is used instead.
    locked = te_move(te_hole(locked_games=(("ARI", "PIT"), ("MIA", "CAR"))))
    assert locked["drop"]["player_id"] == "wr-4"
    rb = {option["position"]: option for option in locked["drop"]["cross_position"]["options"]}["RB"]
    assert rb["blocker"] == "PROTECTED" and "kicked off" in rb["reason"]
    import services.waiver_roster_decision as engine
    real = engine._drop_hold
    monkeypatch.setattr(engine, "_drop_hold", lambda member, context: ("PROTECTED", "protected") if member["id"] == "rb-5" else real(member, context))
    protected = te_move(te_hole())
    assert protected["drop"]["player_id"] == "rb-4"  # the next-worst RB; rb-5 is never released


def test_final_week_cross_position_release_keeps_every_starting_slot_fillable(monkeypatch):
    unsafe_for(monkeypatch, "rb-3", "rb-4", "rb-5", "wr-4", "wr-5")
    move = te_move(te_hole())
    assert (move["decision"], move["drop"]) == ("MONITOR", None)
    assert {option["blocker"] for option in move["cross_position"]["options"]} == {"LINEUP_COVERAGE"}
    assert "A championship-week release at a different position was checked" in move["monitor_detail"]


@pytest.mark.parametrize("week,kept,blocker", [
    ({"rb-5": None}, "rb-5", None),  # unranked bench player is never treated as expendable
    ({"rb-1": None}, None, "FINAL_WEEK_STARTER_UNRANKED"),  # an unranked RB starter: no RB can be verified as a non-starter
    ({"rb-2": rank("RB", 50)}, None, "FINAL_WEEK_ROSTER_AHEAD_THIS_WEEK"),  # every bench RB outranks a starting RB this week
])
def test_final_week_cross_position_release_needs_a_ranked_non_starter(week, kept, blocker):
    move = te_move(te_hole(week=week))
    assert move["decision"] == "ADD_DROP" and move["drop"]["player_id"] != kept
    if blocker:
        assert move["drop"]["position"] == "WR"
        assert {option["position"]: option["blocker"] for option in move["drop"]["cross_position"]["options"]}["RB"] == blocker
    else:
        assert move["drop"]["player_id"] == "rb-4"


def test_final_week_cross_position_release_keeps_depth_targets():
    roster = [item for item in starters_core() if item["player_id"] != "te-1"] + [player("rb-3", "RB", "MIA", starter=False), player("rb-4", "RB", "PIT", starter=False),
                                                                                 player("wr-4", "WR", "NE", starter=False)]
    move = te_move(te_hole(roster=roster))
    assert move["decision"] == "MONITOR" and {option["blocker"] for option in move["cross_position"]["options"]} == {"DEPTH_BELOW_TARGET"}


def test_final_week_missing_ownership_or_identity_blocks_the_add():
    unverified = [{**item, "ownership_state": "UNVERIFIED"} if item["position"] == "TE" else item for item in FREE_AGENTS]
    unresolved = [{**item, "identity_state": "UNRESOLVED"} if item["position"] == "TE" else item for item in FREE_AGENTS]
    for pool in (unverified, unresolved):
        result = te_hole(candidates=pool)
        assert not any(move["decision"] in ("ADD", "ADD_DROP") and move["position"] == "TE" for move in result["moves"])


@pytest.mark.parametrize("te_free,confidence", [(rank("TE", 10, expert_best_rank=9, expert_worst_rank=11), "ESTABLISHED"),
                                                (rank("TE", 20, expert_best_rank=15, expert_worst_rank=25), "PRELIMINARY")])
def test_final_week_upgrade_uses_a_cross_position_release_when_the_replaced_starter_cannot_go(monkeypatch, te_free, confidence):
    # Ordinary disagreement (overlapping expert ranges) still gives a PRELIMINARY move instead of a block.
    unsafe_for(monkeypatch, "te-1")
    result = surplus_league(final_week=WEEK, rest=False, week={"te-free": te_free}, candidates=[item for item in FREE_AGENTS if item["player_id"] != "te-alt"])
    move = te_move(result)
    assert (move["kind"], move["decision"], move["drop"]["rule_id"], move["drop"]["player_id"], move["confidence"]) == (
        "CURRENT_WEEK_UPGRADE", "ADD_DROP", FINAL_CROSS_RULE, "rb-5", confidence)
    assert move["impact"].startswith("Championship-week upgrade over te-1, who stays on your roster")
    if confidence == "PRELIMINARY":
        assert any(text.startswith("PRELIMINARY: expert ranges for te-free and te-1 overlap") for text in move["disclosures"])


def test_final_week_upgrade_without_expert_ranges_releases_nobody(monkeypatch):
    unsafe_for(monkeypatch, "te-1")
    week = {"te-free": rank("TE", 10, expert_best_rank=None, expert_worst_rank=None)}
    move = te_move(surplus_league(final_week=WEEK, rest=False, week=week, candidates=[item for item in FREE_AGENTS if item["player_id"] != "te-alt"]))
    assert (move["decision"], move["drop"]) == ("MONITOR", None) and move["cross_position"]["state"] == "NOT_SUPPORTED"


def test_final_week_protected_starter_text_never_promises_a_rest_of_season_release():
    status = final_league(week={"wr-free": rank("WR", 50)})["ros_value"]["drop_status"]
    assert "final fantasy week" in status["wr2"]["reason"] and "rest of the season" not in status["wr2"]["reason"]


# --- waiver.depth_insurance.provisional.v1 (DESIGN Q1–Q12) ---------------------------------------------------------------------------

QB_WEEK = {"qb-free": rank("QB", 14, expert_best_rank=12, expert_worst_rank=16), "qb-late": rank("QB", 15, expert_best_rank=13, expert_worst_rank=17),
           "qb-early": rank("QB", 14, expert_best_rank=12, expert_worst_rank=16)}
QB_ROS = {"qb-free": ros_range("QB", 20, 18, 22), "qb-late": ros_range("QB", 21, 19, 23), "qb-early": ros_range("QB", 20, 18, 22)}
NO_TE_POOL = [item for item in FREE_AGENTS if item["position"] != "TE"]


def thin_qb(roster=None, *, qb_candidates=None, pool=None, health="HEALTHY", **overrides):
    """Q1 shape: one QB (target 2) and every other position exactly at its depth target, so nothing is releasable."""
    roster = roster or [{**player("qb", "QB", "CIN", index=0), "health_state": health}, *starters_core()[1:], player("rb-3", "RB", "MIA", starter=False),
                        player("wr-4", "WR", "NE", starter=False), player("te-2", "TE", "KC", starter=False)]
    candidates = list(qb_candidates if qb_candidates is not None else [candidate("qb-free", "QB", "DEN")]) + list(pool or [])
    return decide(roster, candidates, this_week={**SURPLUS_WEEK, **QB_WEEK, "te-2": rank("TE", 30)}, rest_of_season={**SURPLUS_ROS, **QB_ROS, "te-2": ros("TE", 30)},
                  slots=FULL_SLOTS, **overrides)


def insured(roster=None, *, candidates=None, **overrides):
    """Q2 shape: the 14-player surplus roster (one QB) with releasable surplus RB/WR depth and a QB on waivers."""
    return surplus_league(roster, candidates=[candidate("qb-free", "QB", "DEN")] + NO_TE_POOL if candidates is None else candidates,
                          week={**QB_WEEK, **overrides.pop("week", {})}, rest={**QB_ROS, **overrides.pop("rest", {})}, **overrides)


def qb_item(result):
    [item] = result["insurance"]["items"]
    return item


def test_q1_insurance_without_a_releasable_player_hides_save_faab_and_says_no_verified_release():
    result = thin_qb(final_week=WEEK + 1)
    item = qb_item(result)
    assert result["moves"] == [] and result["verdict"]["state"] == "PASS"
    assert (item["state"], item["options"], [cand["player_id"] for cand in item["candidates"]]) == ("CANDIDATE_NO_RELEASE", [], ["qb-free"])
    assert item["reason"].startswith("No verified release available")
    assert result["verdict"]["save_faab"] is False and result["verdict"]["save_faab_text"] is None
    plan = build_manager_plan(result)
    assert plan["save_faab"]["answer"] == "No" and plan["backup_option"]["state"] == "INSURANCE"
    assert "no verified release available" in " ".join(plan["who_to_drop"]["insurance"])


def test_q2_insurance_lists_releasable_options_with_consequences_and_never_enters_priority_moves():
    result = insured(starters_core() + bench_with("wr-5", health_state="OUT"), final_week=WEEK + 1)
    item = qb_item(result)
    assert (item["state"], item["confidence"], item["urgency"], item["material"]) == ("AVAILABLE_WITH_RELEASE", "PRELIMINARY", "OPTIONAL", False)
    assert result["insurance"]["enters_priority_moves"] is False and not any(move["position"] == "QB" for move in result["moves"])
    wr5 = next(option for option in item["options"] if option["player_id"] == "wr-5")
    assert (wr5["depth_before"], wr5["depth_after"], wr5["depth_target"], wr5["safety"]["state"]) == (5, 4, 4, "SAFE")
    assert "Out this week" in wr5["consequence"] and "gives up Week 12 availability" in wr5["consequence"]
    assert item["options_label"] == "alternatives — choose one, not cumulative"
    # R1: trigger first, then the candidates; no "optional insurance" sentence that reads as a standing move.
    assert item["trigger"].startswith("ONLY IF qb is ruled out before ") and ": add qb-free" in item["trigger"] and "If qb is active: no move." in item["trigger"]
    assert "optional insurance" not in item["trigger"]


def test_q3_options_follow_the_engine_drop_order_and_name_no_default_drop():
    result = insured(final_week=WEEK + 1)
    item = qb_item(result)
    releasable = [entry["player_id"] for entry in result["drop_candidates"]["players"] if entry["state"] == "RELEASABLE"]
    assert [option["player_id"] for option in item["options"]] == releasable and len(releasable) >= 2
    assert [option["first_in_order"] for option in item["options"]] == [True] + [False] * (len(releasable) - 1)
    assert not any(word in json.dumps(item).lower() for word in ("recommended drop", "suggested drop", "best drop"))


def test_insurance_release_order_follows_the_engine_not_a_named_player():
    # "Evans is never hard-coded": an Out bench player is offered in the engine's order, not promoted to first.
    item = qb_item(insured(starters_core() + bench_with("wr-5", health_state="OUT"), final_week=WEEK + 1))
    order = [option["player_id"] for option in item["options"]]
    assert "wr-5" in order and order[0] != "wr-5"


def test_q4_candidate_on_bye_is_excluded_and_save_faab_may_show():
    result = thin_qb(byes=("DEN",))
    assert qb_item(result)["state"] == "NO_CANDIDATE"
    assert result["verdict"]["save_faab"] is True


def test_q5_locked_candidate_is_excluded():
    assert qb_item(thin_qb(locked_games=(("DEN", "SEA"),)))["state"] == "NO_CANDIDATE"


def test_q6_locked_starter_needs_no_insurance():
    # R1 (Analyst 1): before the final week a locked starter leaves an informational next-week line, never a move or a Save-FAAB blocker.
    item = qb_item(thin_qb(locked_games=(("CIN", "SEA"),)))
    assert item["state"] == "NEXT_WEEK_INFO" and item["urgency"] == "INFORMATIONAL" and "Informational, not a move." in item["trigger"]
    assert all(cand["kickoff_state"] == "OWN_WINDOW" and "addable until his own kickoff" in cand["kickoff_text"] for cand in item["candidates"])
    final = qb_item(thin_qb(locked_games=(("CIN", "SEA"),), final_week=WEEK))
    assert final["state"] == "NOT_APPLICABLE" and final["reason"] == "Insurance no longer actionable — qb's game is locked."


def test_q7_out_starter_is_left_to_the_must_fill_check():
    assert qb_item(thin_qb(health="OUT"))["state"] == "NOT_APPLICABLE"


def test_q8_questionable_starter_is_at_risk_and_a_later_kickoff_is_listed_first():
    schedule, bye_rows = week_evidence()
    kickoffs = {"DEN": NOW + timedelta(hours=20), "CIN": NOW + timedelta(days=1), "LAC": NOW + timedelta(days=2)}
    for row in schedule:
        for team, kickoff in kickoffs.items():
            if team in (row["home_team"], row["away_team"]):
                row["game_time_utc"] = kickoff.isoformat()
    assert len({row["game_time_utc"] for row in schedule if {row["home_team"], row["away_team"]} & set(kickoffs)}) == 3
    result = thin_qb(health="QUESTIONABLE", qb_candidates=[candidate("qb-early", "QB", "DEN"), candidate("qb-late", "QB", "LAC")],
                     schedule_rows=schedule, bye_rows=bye_rows)
    item = qb_item(result)
    assert item["label"] == "INSURANCE — STARTER AT RISK (Questionable)"
    assert [(cand["player_id"], cand["kickoff_state"]) for cand in item["candidates"]] == [("qb-late", "LATE_SWAP_COVER"), ("qb-early", "EARLY_KICKOFF")]
    assert item["candidates"][0]["kickoff_text"] == "late-swap cover"
    assert item["candidates"][1]["kickoff_text"].startswith("covers only news known before his kickoff")
    assert result["moves"] == [] and item["material"] is False


def test_q9_two_quarterbacks_need_no_insurance():
    roster = starters_core() + surplus_bench()[:-1] + [player("qb-2", "QB", "MIN", starter=False)]
    assert qb_item(insured(roster))["state"] == "NOT_APPLICABLE"


def test_q10_contradictory_team_needs_offer_no_insurance():
    item = qb_item(thin_qb(team_needs={"QB": {"state": "AVAILABLE", "rostered_or_eligible": 99}}))
    assert (item["state"], item["options"], item["candidates"]) == ("UNAVAILABLE", [], [])


def test_q11_open_roster_spot_needs_no_release():
    roster = [player("qb", "QB", "CIN", index=0), *starters_core()[1:], player("rb-3", "RB", "MIA", starter=False), player("wr-4", "WR", "NE", starter=False),
              player("te-2", "TE", "KC", starter=False)]
    item = qb_item(thin_qb(roster, capacity=len(roster) + 1))
    assert (item["state"], item["options"]) == ("AVAILABLE_OPEN_SPOT", [])


def test_q12_a_release_already_used_by_an_executable_move_is_not_offered():
    result = insured(candidates=[candidate("qb-free", "QB", "DEN")] + FREE_AGENTS)
    used = {move["drop"]["player_id"] for move in result["moves"] if move["decision"] in ("ADD", "ADD_DROP") and move.get("drop")}
    assert used and not used & {option["player_id"] for option in qb_item(result)["options"]}


def test_manager_plan_action_rows_restate_insurance_and_kickoffs_without_bids_or_probabilities():
    result = insured(candidates=[candidate("qb-free", "QB", "DEN")] + FREE_AGENTS, final_week=WEEK + 1)
    plan = build_manager_plan(result)
    assert plan["backup_option"]["state"] == "INSURANCE" and "alternatives — choose one, not cumulative" in " ".join(plan["who_to_drop"]["insurance"])
    # The Save FAAB row separates "a move is recommended" from "FAAB is required" and "a supported bid amount exists" (none is claimed).
    assert plan["save_faab"]["answer"] == "Move recommended — bid not determined"
    assert plan["save_faab"]["reason"].startswith("Priority Move #1 is recommended. Whether it needs a FAAB bid is not verified")
    assert "Spend on" not in plan["save_faab"]["reason"] and ": yes" not in plan["save_faab"]["reason"]
    # R1 (UX B2): numbered deadlines in time order; the insured starter's kickoff is one of them.
    assert [line.split(".")[0] for line in plan["before_kickoff"]] == [str(index) for index in range(1, len(plan["before_kickoff"]) + 1)]
    assert any("qb (QB) kicks off" in line for line in plan["before_kickoff"]) and not any("Earliest relevant lock" in line for line in plan["before_kickoff"])
    text = json.dumps({key: plan[key] for key in ("backup_option", "who_to_drop", "save_faab", "before_kickoff")})
    assert "%" not in text and "$" not in text
    no_insurance = build_manager_plan(thin_qb(byes=("DEN",)))
    assert no_insurance["backup_option"] == {"state": "NONE", "text": "None needed"} and no_insurance["save_faab"]["answer"] == "Yes"


# --- REPAIR ROUND R1 ------------------------------------------------------------------------------------------------------------------

def must_fill_cannot_play(final_week, *, health="OUT", byes=(), freshness="FRESH", **overrides):
    """Guardian G1 shape: QB/WR slots; the WR starter cannot play and no bench WR exists, so the slot is a MUST_FILL on a full roster."""
    roster = [player("qb1", "QB", "KC", index=0), {**player("wr1", "WR", "BUF", index=1, health=health), "health_freshness_state": freshness},
              player("rb9", "RB", "LAR", starter=False), player("te9", "TE", "SEA", starter=False)]
    return decide(roster, [candidate("wr-free", "WR", "DEN")], this_week={"qb1": rank("QB", 5), "wr-free": rank("WR", 20)},
                  rest_of_season={"qb1": ros("QB", 5), "wr1": ros("WR", 60), "wr-free": ros("WR", 30), "rb9": ros("RB", 50), "te9": ros("TE", 30)},
                  slots=("QB", "WR"), byes=byes, final_week=final_week, **overrides)


def wr_move(result):
    return next(move for move in result["moves"] if move["position"] == "WR")


@pytest.mark.parametrize("health,byes", [("OUT", ()), ("HEALTHY", ("BUF", "NYJ"))])
def test_r1_g1_final_week_must_fill_releases_the_slot_occupant_who_cannot_play(health, byes):
    move = wr_move(must_fill_cannot_play(WEEK, health=health, byes=byes))
    assert (move["decision"], move["drop"]["player_id"], move["drop"]["role"], move["drop"]["basis"]) == ("ADD_DROP", "wr1", "SLOT_OCCUPANT", "final_week")
    assert move["drop"]["cannot_play"]


def test_r1_g1_protected_slot_occupant_is_never_released(monkeypatch):
    import services.waiver_roster_decision as engine
    original = engine._drop_hold
    monkeypatch.setattr(engine, "_drop_hold", lambda member, context: ("PROTECTED", "wr1 is protected: test") if member["id"] == "wr1" else original(member, context))
    assert not released(must_fill_cannot_play(WEEK), "wr1")


def test_r1_g1_locked_or_stale_slot_occupant_is_never_released():
    assert not released(must_fill_cannot_play(WEEK, locked_games=(("BUF", "NYJ"),)), "wr1")
    assert not released(must_fill_cannot_play(WEEK, freshness="STALE"), "wr1")


def test_r1_g1_non_final_week_is_unchanged_by_the_cannot_play_release():
    move = wr_move(must_fill_cannot_play(WEEK + 1))
    assert (move.get("drop") or {}).get("basis") != "final_week"


def test_r1_final_week_protect_text_never_cites_rest_of_season_value():
    for result in (surplus_league(final_week=WEEK), final_league()):
        for status in result["ros_value"]["drop_status"].values():
            assert "rest-of-season" not in status["reason"].lower() and "rest of the season" not in status["reason"].lower()


def test_r1_final_week_releasable_order_uses_this_week_rank_not_rest_of_season():
    # wr-4 is WR 17 this week (ROS 15); wr-5 is WR 16 this week (ROS 28): by this week wr-4 is the weaker, so he is listed first.
    order = [entry["player_id"] for entry in surplus_league(final_week=WEEK)["drop_candidates"]["players"] if entry["state"] == "RELEASABLE"]
    assert order.index("wr-4") < order.index("wr-5")
    assert "final fantasy week" not in surplus_league(final_week=WEEK + 1)["drop_candidates"]["rule"]


def test_r1_who_to_drop_names_the_move_drop_first_and_insurance_only_behind_the_trigger():
    result = insured(starters_core() + bench_with("wr-5", health_state="OUT"), final_week=WEEK + 1)
    plan = build_manager_plan(result)
    lines = plan["who_to_drop"]["insurance"]
    assert all(line.startswith("Only if you add QB insurance: release ONE of ") for line in lines)
    assert "wr-5 (WR; Out this week; you lose him for Week 12)" in " ".join(lines)
    if plan["best_move"]:
        assert plan["who_to_drop"]["text"].endswith(f"part of Priority Move #{plan['best_move']['priority']}.") and "wr-5" not in plan["who_to_drop"]["text"]
    assert plan["backup_option"]["text"].startswith("ONLY IF qb is ruled out before ")


def test_r1_before_kickoff_lists_the_insured_starter_first_when_his_game_is_earliest():
    schedule, bye_rows = week_evidence()
    for row in schedule:
        if "CIN" in (row["home_team"], row["away_team"]):
            row["game_time_utc"] = (NOW + timedelta(hours=2)).isoformat()
    plan = build_manager_plan(insured(final_week=WEEK + 1, schedule_rows=schedule, bye_rows=bye_rows))
    assert plan["before_kickoff"][0].startswith("1. ") and "qb (QB) kicks off" in plan["before_kickoff"][0]
    assert all("Saints's" not in line and "s's " not in line for line in plan["before_kickoff"])


def test_r1_plan_protect_and_monitor_come_from_the_shared_watchlist():
    result = insured(starters_core() + bench_with("wr-5", health_state="OUT"), final_week=WEEK + 1)
    plan = build_manager_plan(result)
    watch = result["watchlist"]
    assert plan["monitor_rows"] == [entry["text"] for entry in watch["monitor"]]
    assert any(entry["kind"] == "INSURANCE_TRIGGER" and "(insurance trigger)" in entry["text"] for entry in watch["monitor"])
    assert any(entry["kind"] == "OUT_NEXT_WEEK" and entry["player"] == "wr-5" for entry in watch["monitor"])
    assert all(".;" not in line and not line.endswith(".") for line in plan["protect"])


def test_r1_rank_validity_shows_expiry_or_an_explicit_insufficient_line():
    available = insured(final_week=WEEK + 1)["rank_validity"]
    assert available["state"] == "AVAILABLE" and available["text"].startswith(f"Week {WEEK} ranks valid until ")
    missing = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-free", "WR", "DEN")], capacity=2)["rank_validity"]
    assert missing["state"] == "INSUFFICIENT" and missing["text"].startswith("INSUFFICIENT:")


def test_r1_g3_final_week_no_add_text_only_for_pass_or_optional_states():
    final_pass = thin_qb(final_week=WEEK, byes=("DEN",))
    assert final_pass["verdict"]["state"] == "PASS" and final_pass["verdict"]["final_week_text"]
    insufficient = decide([player("wr-start", "WR", "KC", index=0)], [candidate("wr-free", "WR", "DEN")], capacity=2, final_week=WEEK)
    assert insufficient["verdict"]["state"] == "INSUFFICIENT_EVIDENCE"
    assert insufficient["verdict"]["final_week_text"].startswith("No supported add yet — this week's evidence is incomplete")
    act = must_fill_cannot_play(WEEK, locked_games=(("DEN", "SEA"),))
    assert (act["verdict"]["state"], act["verdict"]["counts"]["executable"], act["verdict"]["final_week_text"]) == ("ACT", 0, None)


def test_r1_d5_no_release_insurance_is_never_described_as_available():
    detail = thin_qb(final_week=WEEK + 1)["verdict"]["detail"]
    assert "no verified release is available" in detail and "insurance is available" not in detail


def test_r1_insurance_states_the_starter_health_retrieval_time_or_that_it_is_not_recorded():
    roster = [{**player("qb", "QB", "CIN", index=0), "injury_updated_at": "2026-11-14T18:30:00+00:00"}, *starters_core()[1:],
              player("rb-3", "RB", "MIA", starter=False), player("wr-4", "WR", "NE", starter=False), player("te-2", "TE", "KC", starter=False)]
    known = qb_item(thin_qb(roster, final_week=WEEK + 1))
    assert known["health_as_of_text"].startswith("Sleeper health status as of 2026-11-14 18:30 UTC (retrieval time, not report time)")
    assert qb_item(thin_qb(final_week=WEEK + 1))["health_as_of_text"].startswith("Sleeper health retrieval time is not recorded")


# R2 (batch C1): final-week Out starter with bench cover, final-week move-card wording, Save FAAB with insurance.
ROS_TEXT = re.compile(r"rest[- ]of[- ](the[- ])?season|\bROS ECR\b", re.I)


def test_r2_final_week_out_starter_with_bench_cover_is_released_ahead_of_the_bench():
    # wr2 (starter) is Out, bench wr3 covers his slot; wr-free ranks ahead of wr3 this week. wr2 scores nothing in the final week, so he goes.
    result = final_league(health={"wr2": "OUT"})
    [move] = [move for move in result["moves"] if move["decision"] == "ADD_DROP"]
    assert (move["add"]["player_id"], move["drop"]["player_id"], move["drop"]["basis"], move["drop"]["role"]) == ("wr-free", "wr2", "final_week", "CANNOT_PLAY_STARTER")
    assert move["drop"]["confidence"] == "ESTABLISHED" and move["drop"]["safety"]["state"] == "SAFE"
    assert result["ros_value"]["drop_status"]["wr2"]["state"] == "SAFE"


def test_r2_non_final_week_out_starter_with_bench_cover_is_unchanged():
    result = final_league(final_week=WEEK + 1, health={"wr2": "OUT"})
    assert not released(result, "wr2")
    for move in result["moves"]:
        assert (move.get("drop") or {}).get("basis") != "final_week" and move["value_combination"] != "FINAL_WEEK"
        assert "final_week" not in (move.get("rest_of_season") or {})


def test_r2_final_week_stale_out_starter_is_not_released_on_that_basis():
    roster = ([player(pid, pos, team, index=index) for pid, pos, team, index in FINAL_ROSTER if pid != "wr2"]
              + [{**player("wr2", "WR", "CIN", index=2, health="OUT"), "health_freshness_state": "STALE"}, player("wr3", "WR", "LAR", starter=False)])
    result = final_league(roster=roster)
    assert all((move.get("drop") or {}).get("role") != "CANNOT_PLAY_STARTER" for move in result["moves"])
    status = result["ros_value"]["drop_status"]["wr2"]
    assert not status["reason"].startswith("Cannot play this week")


def test_r2_final_week_protected_out_starter_is_never_released(monkeypatch):
    import services.waiver_roster_decision as engine
    original = engine._drop_hold
    monkeypatch.setattr(engine, "_drop_hold", lambda member, context: ("PROTECTED", "wr2 is protected: test") if member["id"] == "wr2" else original(member, context))
    assert not released(final_league(health={"wr2": "OUT"}), "wr2")


def test_r2_final_week_out_starter_status_never_promises_release_while_kept(monkeypatch):
    import services.waiver_roster_decision as engine
    monkeypatch.setattr(engine, "_post_move_safety", lambda add, member, context: {"state": "UNSAFE", "reason": "Test: lineup would not be covered."})
    status = final_league(health={"wr2": "OUT"})["ros_value"]["drop_status"]["wr2"]
    assert status["state"] == "UNVERIFIED" and status["reason"].startswith("Cannot play this week") and "if he cannot play" not in status["reason"]


@pytest.mark.parametrize("week,blocker_text", [
    ({"wr-free": rank("WR", 20, expert_best_rank=None, expert_worst_rank=None)}, "expert ranges for this week aren't available, so the edge can't be verified"),
    ({"wr3": rank("WR", 12), "wr2": rank("WR", 30, expert_best_rank=None, expert_worst_rank=None)}, None),
])
def test_r2_final_week_monitor_card_argues_this_week_only(week, blocker_text):
    result = final_league(week=week)
    [move] = result["moves"]
    assert move["decision"] == "MONITOR" and move["value_combination"] == "FINAL_WEEK"
    assert move["rest_of_season"]["final_week"] and move["rest_of_season"]["text"] == "Final fantasy week — no later weeks to protect."
    assert move["ros_materiality"] is None
    assert move["impact"].startswith("Championship-week upgrade over wr2 (WR ECR 20.0 vs 30.0 this week); not executable yet: ")
    if blocker_text:
        assert blocker_text in move["impact"]
    for key in ("impact", "monitor_detail", "why"):
        assert not ROS_TEXT.search(str(move.get(key) or "").replace("rest-of-season value is not weighed", "")), (key, move.get(key))
    # Same shape outside the final week keeps the rest-of-season framing.
    assert final_league(final_week=WEEK + 1, week=week)["moves"][0]["value_combination"] != "FINAL_WEEK"


def test_r2_final_week_no_move_save_faab_reason_mentions_the_optional_insurance():
    result = thin_qb(final_week=WEEK)
    plan = build_manager_plan(result)
    assert plan["backup_option"]["state"] == "INSURANCE" and not plan["best_move"]
    assert plan["save_faab"]["answer"] == "No" and "insurance" in plan["save_faab"]["reason"].lower()
    assert plan["save_faab"]["reason"].startswith("No supported add — this is the last fantasy week")


# R3 (batch C1): a final-week low-cost release shows the final-week REST OF SEASON line; a released starter carries its own role.
@pytest.mark.parametrize("out_id,role", [("wr-2", "CANNOT_PLAY_STARTER"), ("wr-5", "LOW_COST_BENCH")])
def test_r3_final_week_low_cost_release_card_hides_rest_of_season_rows(out_id, role):
    def league(final_week):
        roster = [{**item, **({"health_state": "OUT"} if item["player_id"] == out_id else {})} for item in starters_core() + surplus_bench()]
        return surplus_league(roster, candidates=[candidate("def-free", "DEF", "NO")], week=DEF_MATERIAL_WEEK, final_week=final_week)
    [move] = [move for move in league(WEEK)["moves"] if (move.get("drop") or {}).get("player_id") == out_id]
    assert (move["drop"]["basis"], move["drop"]["role"]) == ("low_week_cost", role)
    assert move["rest_of_season"]["final_week"] and move["rest_of_season"]["text"] == "Final fantasy week — no later weeks to protect."
    assert move["ros_materiality"] is None
    assert ("final fantasy week the same release also applies to a starter" in move["drop"]["rule"]) is (role == "CANNOT_PLAY_STARTER")
    # Outside the final week a low-cost release keeps its rest-of-season row and the bench role.
    for other in league(WEEK + 1)["moves"]:
        assert "final_week" not in (other.get("rest_of_season") or {}) and (other.get("drop") or {}).get("role") != "CANNOT_PLAY_STARTER"


# R3 / Guardian R2-1: final-week cross-position release of a STARTER who cannot play (waiver.low_cost_drop.v1 final-week extension).
def out_wr_starter(final_week=WEEK, *, health="OUT", stale=False, drop_ids=(), **overrides):
    """MATERIAL DEF upgrade (def-free) on the 14-player surplus roster; starter wr-2 (SEA, WR slot) has `health`; WR depth 5 vs target 4."""
    def change(item):
        if item["player_id"] != "wr-2":
            return item
        return {**item, "health_state": health, **({"health_freshness_state": "STALE"} if stale else {})}
    roster = [change(item) for item in starters_core() + surplus_bench() if item["player_id"] not in drop_ids]
    return surplus_league(roster, candidates=[candidate("def-free", "DEF", "NO")], week=DEF_MATERIAL_WEEK, final_week=final_week, **overrides)


def test_r3_final_week_cross_position_out_starter_is_released_with_a_lineup_instruction():
    result = out_wr_starter()
    [move] = [move for move in result["moves"] if released(result, "wr-2") and (move.get("drop") or {}).get("player_id") == "wr-2"]
    drop = move["drop"]
    assert (move["decision"], move["add"]["player_id"], drop["basis"], drop["role"], drop["cross_position_release"]) == (
        "ADD_DROP", "def-free", "low_week_cost", "CANNOT_PLAY_STARTER", True)
    cover = result["lineup_notes"][0]
    assert cover["replaces"] == "wr-2" and drop["lineup_change"] == f"Start {cover['player']} at {cover['slot']} after the move."
    assert drop["reason"].endswith(drop["lineup_change"])
    plan = build_manager_plan(result)
    assert plan["who_to_drop"]["text"].endswith(drop["lineup_change"])


def test_r3_lineup_instruction_never_invents_a_cover():
    from services.waiver_roster_decision import _starter_lineup_change
    member = {"id": "wr-2", "name": "wr-2", "position": "WR", "lineup_slot": "WR"}
    bench = {"id": "wr-9", "is_starter": False, "position": "WR", "health_fresh": True, "health_state": "HEALTHY",
             "context": {"lock_state": "OPEN", "bye_verified": True, "on_bye": False}}
    safe = {"state": "SAFE"}
    assert _starter_lineup_change({"name": "def-free", "position": "DEF"}, member, {"covers": {}, "active": [bench]}, safe) == "Start a bench WR in his WR slot after the move."
    assert _starter_lineup_change({"name": "wr-free", "position": "WR"}, member, {}) == "Start wr-free at WR in place of wr-2 after the move."


def test_r3_non_final_week_never_releases_the_out_starter_across_positions():
    result = out_wr_starter(final_week=WEEK + 1)
    assert not released(result, "wr-2")
    assert all((move.get("drop") or {}).get("role") != "CANNOT_PLAY_STARTER" and "lineup_change" not in (move.get("drop") or {}) for move in result["moves"])


@pytest.mark.parametrize("kwargs", [{"health": "QUESTIONABLE"}, {"health": "DOUBTFUL"}, {"stale": True}, {"locked_games": (("SEA", "ARI"),)}],
                         ids=["questionable", "doubtful", "stale", "locked"])
def test_r3_final_week_starter_release_excludes_playable_stale_or_locked_starters(kwargs):
    assert not released(out_wr_starter(**kwargs), "wr-2")


def test_r3_final_week_starter_release_respects_the_depth_target():
    # Without wr-4, WR depth is 4 = target: releasing wr-2 for a DEF would leave 3 of 4, so the gate blocks it.
    assert released(out_wr_starter(), "wr-2")
    assert not released(out_wr_starter(drop_ids=("wr-4",)), "wr-2")


def test_r3_final_week_starter_release_requires_a_safe_post_move_lineup(monkeypatch):
    import services.waiver_roster_decision as engine
    real = engine._post_move_safety
    monkeypatch.setattr(engine, "_post_move_safety", lambda add, member, context: {"state": "UNSAFE", "reason": "Test: the lineup would not fill."}
                        if member and member["id"] == "wr-2" else real(add, member, context))
    assert not released(out_wr_starter(), "wr-2")


# R4 / R3-D1: the generic "Start a bench <POS>" line only when a playable bench player at that position exists; else a lineup reset.
RESET_LINE = "Reset your lineup after the move so every starting slot is filled (the post-move lineup check passed with a different arrangement)."


@pytest.mark.parametrize("kwargs", [
    {"health": "OUT", "extra_out": ("wr-4", "wr-5")},
    {"health": "OUT", "locked_games": (("NE", "SF"),)},
], ids=["all_bench_wr_out", "bench_wrs_locked"])
def test_r4_generic_bench_line_needs_a_playable_bench_player(kwargs):
    extra_out = kwargs.pop("extra_out", ())
    roster = [{**item, **({"health_state": "OUT"} if item["player_id"] in ("wr-2", *extra_out) else {})} for item in starters_core() + surplus_bench()]
    result = surplus_league(roster, candidates=[candidate("def-free", "DEF", "NO")], week=DEF_MATERIAL_WEEK, final_week=WEEK,
                            **{key: value for key, value in kwargs.items() if key != "health"})
    lines = [move["drop"]["lineup_change"] for move in result["moves"] if (move.get("drop") or {}).get("lineup_change")]
    assert lines and not any(line.startswith("Start a bench WR") for line in lines), lines
    for move in result["moves"]:
        if (move.get("drop") or {}).get("lineup_change") == RESET_LINE:
            assert move["drop"]["safety"]["state"] == "SAFE"


def test_r4_lineup_change_never_claims_a_passed_check_without_one():
    from services.waiver_roster_decision import _starter_lineup_change
    member = {"id": "wr-2", "name": "wr-2", "position": "WR", "lineup_slot": "WR"}
    assert _starter_lineup_change({"name": "def-free", "position": "DEF"}, member, {"active": []}, {"state": "SAFE"}) == RESET_LINE
    assert _starter_lineup_change({"name": "def-free", "position": "DEF"}, member, {"active": []}, {"state": "UNSAFE"}) is None


def test_final_week_cross_position_release_prefers_the_larger_surplus_and_the_plan_tags_it():
    move_result = te_hole(roster=[item for item in starters_core() if item["player_id"] != "te-1"] + surplus_bench() + [player("wr-6", "WR", "CAR", starter=False)],
                          week={"wr-6": rank("WR", 80)})
    move = te_move(move_result)
    assert (move["drop"]["player_id"], move["drop"]["surplus"]["count_after"]) == ("wr-6", 5)  # WR 6→5 beats RB 5→4; ranks are not compared
    best = build_manager_plan(move_result)["best_move"]
    assert best["drop"]["cross_position_release"] is True and best["drop"]["basis"] == "final_week"


def test_final_week_upgrade_tied_with_the_starter_is_not_an_upgrade(monkeypatch):
    unsafe_for(monkeypatch, "te-1")
    move = next((move for move in surplus_league(final_week=WEEK, rest=False, week={"te-free": SURPLUS_WEEK["te-1"]},
                                                 candidates=[item for item in FREE_AGENTS if item["player_id"] != "te-alt"])["moves"]
                 if move["position"] == "TE"), None)
    assert move is None or (move["decision"] != "ADD_DROP" and move["drop"] is None)


def test_save_faab_row_names_only_a_provisional_guardrail_never_a_bid():
    result = te_hole()
    result["moves"][0]["faab"] = {"state": "PROVISIONAL", "low": 1, "high": 3}
    save = build_manager_plan(result)["save_faab"]
    assert save["answer"] == "Move recommended — bid not determined"
    assert "Only a provisional guardrail range exists" in save["reason"] and "not a projected winning bid" in save["reason"] and "$" not in save["reason"]
