"""Focused tests for the playoff push restatement (services/waiver_playoff_push.py, waiver.playoff_push.v1)."""
import copy
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

from services.team_codes import CANONICAL_TEAMS
from services.team_defense_evidence import POINTS_ALLOWED_MISSING, STAT_FIELDS
from services.waiver_playoff_push import (ACTION_STATES, DEFENSE_STATS_MISSING, _bracket_faab, _bracket_game, _hold_outcomes, build_playoff_push,
                                         push_candidate_facts, waiver_deadline)
from tests.test_waiver_roster_decision import WEEK, candidate, decide, player, rank, rollover_rankings, ros

LEAGUE = {"settings": {"playoff_week_start": WEEK + 1, "playoff_teams": 6, "playoff_round_type": 0}}
USERS = [{"user_id": "u1", "is_owner": True, "metadata": {"team_name": "Mine"}}, *({"user_id": f"u{index}", "display_name": f"Team {index}"} for index in range(2, 9))]
RECORDS = {1: (8, 2, 1500), 2: (10, 0, 1600), 3: (8, 2, 1400), 4: (7, 3, 1450), 5: (6, 4, 1300), 6: (5, 5, 1200), 7: (3, 7, 1100), 8: (1, 9, 1000)}
ROSTERS = [{"roster_id": rid, "owner_id": f"u{rid}", "players": [], "settings": {"wins": wins, "losses": losses, "ties": 0, "fpts": points, "fpts_decimal": 25}}
           for rid, (wins, losses, points) in RECORDS.items()]
MATCHUPS = [{"roster_id": rid, "matchup_id": matchup} for matchup, pair in enumerate(((1, 4), (2, 3), (5, 6), (7, 8)), 1) for rid in pair]
# Six-team bracket from Sleeper's shape: seeds 1-2 (rosters 2 and 1) wait in round 2; placement games carry "p".
BRACKET = [{"m": 1, "r": 1, "t1": 3, "t2": 6}, {"m": 2, "r": 1, "t1": 4, "t2": 5}, {"m": 3, "r": 2, "t1": 2, "t2": None, "t2_from": {"w": 1}},
           {"m": 4, "r": 2, "t1": 1, "t2": None, "t2_from": {"w": 2}}, {"m": 5, "r": 2, "p": 5, "t1": None, "t2": None, "t1_from": {"l": 1}, "t2_from": {"l": 2}},
           {"m": 6, "r": 3, "p": 1, "t1": None, "t2": None, "t1_from": {"w": 3}, "t2_from": {"w": 4}}]
TEAMS = sorted(CANONICAL_TEAMS)
SCHEDULE = [{"week": week, "home_team": home, "away_team": away} for week in range(WEEK, WEEK + 4) for home, away in zip(TEAMS[0::2], TEAMS[1::2])]


def facts(player_id, position, team, *, depth=None, health="HEALTHY"):
    return {"player_id": player_id, "player": player_id, "position": position, "team": team, "health_state": health, "depth_chart_order": depth}


# Observed per-game team statistics in STAT_FIELDS order (defense: sacks, INT, fumble recoveries, TDs; offense: sacks taken, INT, fumbles lost).
# The fixture schedule pairs CIN with CLE and PIT with SEA every week, and SEA's offense gives away far more than CLE's.
TEAM_STATS = {"CIN": (2, 1, 0, 0, 2, 1, 0), "PIT": (3, 1, 1, 0, 2, 1, 0), "CLE": (2, 1, 0, 0, 1, 0, 0), "SEA": (2, 1, 0, 0, 3, 1, 1)}


def defense_evidence(currency="CURRENT"):
    """A stored read of waiver.defense_matchup_evidence.v1 through Week 10, as read_team_defense returns it."""
    rows = [{"week": week, "team": team, "opponent": None, **dict(zip(STAT_FIELDS, values))} for week in range(1, WEEK) for team, values in TEAM_STATS.items()]
    reason = ("Completed games through Week 10 (every game final in the stored nflverse schedule)." if currency == "CURRENT"
              else "Retrieved Mon Dec 7 1:00 PM PST, older than the 24-hour opportunity.evidence.v1 limit, so it is not presented as current or compared.")
    return {"currency": currency, "rows": rows, "reason": reason, "verified_through_week": WEEK - 1, "completed_through_week": WEEK - 1,
            "source_recorded_at": "2026-12-08T21:19:35+00:00", "retrieved_at": "2026-12-08T22:05:38+00:00", "freshness_state": "FRESH",
            "threshold_id": "opportunity.evidence.v1", "reconciliation": {"team_games_checked": 40, "sack_differences": 1}}


def rollover_push(decision_rankings=None, **overrides):
    """Week 11 waiting for its consensus: a Questionable RB starter with bench cover, Cincinnati at DEF, and Pittsburgh clearly ahead for the rest of the season."""
    roster = [player("rb-q", "RB", "MIA", index=0, health="QUESTIONABLE"), player("rb-2", "RB", "TEN", index=1), player("rb-bench", "RB", "NYJ", starter=False),
              player("CIN", "DEF", "CIN", index=2)]
    candidates = [candidate("rb-mia2", "RB", "MIA"), candidate("rb-nyg2", "RB", "NYG"), candidate("rb-nyg-unverified", "RB", "NYG", identity="AMBIGUOUS"),
                  candidate("PIT", "DEF", "PIT")]
    ranks = {"rb-q": ros("RB", 10), "rb-2": ros("RB", 12), "rb-bench": ros("RB", 20), "rb-mia2": ros("RB", 60), "rb-nyg2": ros("RB", 50),
             "CIN": ros("DEF", 12), "PIT": ros("DEF", 5)}
    rankings = decision_rankings or rollover_rankings(ranks)
    decision = decide(roster, candidates, slots=("RB", "RB", "DEF"), rankings=rankings)
    owner = [{**ROSTERS[0], "players": [item["player_id"] for item in roster]}, *ROSTERS[1:]]
    args = dict(decision=decision, league=LEAGUE, users=USERS, rosters=owner, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                schedule_rows=SCHEDULE, roster=roster, roles={},
                candidates=[facts("rb-mia2", "RB", "MIA", depth=2), facts("rb-nyg2", "RB", "NYG", depth=2), facts("rb-nyg-unverified", "RB", "NYG", depth=3),
                            facts("PIT", "DEF", "PIT")],
                catalog={"nyg-1": {"full_name": "Giants Starter", "position": "RB", "team": "NYG", "depth_chart_position": "RB", "depth_chart_order": 1,
                                   "injury_status": "Out", "injury_body_part": "Calf"},
                         "rb-q": {"full_name": "rb-q", "position": "RB", "team": "MIA", "depth_chart_position": "RB", "depth_chart_order": 1,
                                  "injury_status": "Questionable"}},
                market={"state": "AVAILABLE", "scope_text": "Weeks 1–10", "position_summaries": {"DEF": {"completed_bids": {"text": "$0–$5, median $1 (N=13)"}}}},
                rankings=rankings)
    args.update(overrides)
    return decision, build_playoff_push(**args)


def kicker_push(*, current_ros=2, alternative_ros=9, this_week=None, capacity=1, scoring_settings=None):
    roster = [player("cam-k", "K", "JAC", index=0)]
    candidates = [candidate("free-k", "K", "SEA")]
    rest = {"cam-k": ros("K", current_ros), "free-k": ros("K", alternative_ros)}
    decision = decide(roster, candidates, slots=("K",), this_week=this_week, rest_of_season=rest, capacity=capacity)
    owner = [{**ROSTERS[0], "players": ["cam-k"]}, *ROSTERS[1:]]
    schedule = [{"week": week, "home_team": "JAC", "away_team": "TEN"} for week in range(WEEK, WEEK + 4)]
    schedule += [{"week": week, "home_team": "SEA", "away_team": "LAR"} for week in range(WEEK, WEEK + 4)]
    this_week_rows = dict(this_week or {})
    rankings = {"horizons": {"this_week": {"state": "AVAILABLE" if this_week else "UNAVAILABLE", "max_age_seconds": 172800, "ranks": this_week_rows}}}
    league = {**LEAGUE, "scoring_settings": scoring_settings or {}}
    push = build_playoff_push(decision=decision, league=league, users=USERS, rosters=owner, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=schedule, roster=roster, candidates=[facts("free-k", "K", "SEA")], roles={}, catalog={}, market={}, rankings=rankings)
    return decision, push


def keys(value):
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in keys(item)}
    return set()


def test_league_facts_come_from_sleeper_records_matchups_and_the_provisional_bracket():
    _, push = rollover_push()
    assert (push["state"], push["phase"], push["title"], push["subtitle"]) == ("AVAILABLE", "FINAL_REGULAR_SEASON_WEEK", "PLAYOFF PUSH: WEEK 11", "Final regular-season week")
    assert (push["record"]["record"], push["record"]["points_for"], push["opponent"]["text"]) == ("8-2", 1500.25, "Team 4 (7-3, 1,450.25 points for)")
    playoffs = push["playoffs"]
    assert (playoffs["position"], playoffs["byes"], playoffs["first_game_week"], playoffs["championship_week"]) == ("BYE", 2, WEEK + 2, WEEK + 3)
    assert playoffs["text"].startswith("Sleeper's provisional bracket (current standings) gives you a first-round bye: Week 12 off, first playoff game Week 13.")
    assert [(row["team"], row["you"]) for row in push["race"]] == [("Team 2", False), ("Mine", True), ("Team 3", False), ("Team 4", False)]
    # Another playoff format keeps round weeks unverified, and a missing bracket or matchup is stated, never guessed.
    _, other = rollover_push(league={"settings": {**LEAGUE["settings"], "playoff_round_type": 2}}, bracket=None, matchups=None)
    assert (other["playoffs"]["state"], other["playoffs"]["round_weeks"], other["opponent"]["state"]) == ("UNAVAILABLE", {}, "UNAVAILABLE")
    _, first_round = rollover_push(bracket=[{**BRACKET[0], "t2": 1}, *BRACKET[1:3], {**BRACKET[3], "t1": 6}])
    assert (first_round["playoffs"]["position"], first_round["playoffs"]["first_game_week"]) == ("ROUND_1", WEEK + 1)


def test_the_rollover_week_waits_while_the_playoff_horizon_stays_separate():
    decision, push = rollover_push()
    rb, df, center = push["running_backs"], push["defense"], push["action_center"]
    assert decision["moves"] == [] and decision["verdict"]["headline"] == "WAITING FOR WEEK 11 RANKS"
    assert [item["state"] for item in push["readiness"]] == ["NOT YET PUBLISHED", "AVAILABLE", "VERIFIED"]
    assert push["now"].startswith("No waiver claim is supported yet: Week 11 consensus ranks are not published")
    assert (rb["week"]["state"], df["week"]["state"], rb["rest_of_season"]["state"]) == ("WAITING", "WAITING", "NONE")
    assert (df["playoffs"]["state"], df["playoffs"]["player"]) == ("SUPPORTED", "PIT")
    assert df["playoffs"]["text"].startswith("PIT — every published expert ranks them ahead of CIN for the rest of the season (DEF ROS ECR 5.0, experts 4–6 vs 12.0")
    assert df["keep"]["state"] == "KEEP" and df["keep"]["text"].endswith("releasing CIN also needs them to rank ahead this week, which waits for Week 11 ranks.")
    assert [(row["player"], row["edge"]) for row in df["board"]] == [("PIT", "CLEAR_EDGE")]
    assert df["stash"]["state"] == "NOT_SUPPORTED" and df["market"].startswith("League DEF claims (Weeks 1–10): completed bids $0–$5, median $1 (N=13).")
    assert [(game["week"], game["text"]) for game in df["current"]["playoff_games"]] == [(12, "vs CLE"), (13, "vs CLE"), (14, "vs CLE")]
    assert push["plan"]["playoff_byes"] == "No NFL team has a bye in Weeks 12–14."
    # Pre-waiver action center: Week 11 items recommend nothing; the clear rest-of-season edge is PRELIMINARY and not executable.
    assert center["transition"] == "WAITING_FOR_RANKINGS" and center["objective"]["text"] == "Win Week 11 to protect your first-round bye (Sleeper's provisional bracket)."
    assert [(call["label"], call["action"]) for call in (rb["week"], rb["insurance_call"], rb["rest_of_season"])] == [
        ("BEST SUPPORTED WEEK 11 RB OPTION", "NO RECOMMENDATION"), ("BEST INJURY INSURANCE OPTION", "INFORMATIONAL WATCHLIST"),
        ("BEST PLAYOFF DEPTH OPTION", "NO RECOMMENDATION")]
    assert [(option["option"], option["action"]) for option in df["options"]] == [
        ("KEEP CIN", "MONITOR"), ("REPLACE CIN FOR WEEK 11", "NO RECOMMENDATION"), ("PLAYOFF DEFENSE TO WATCH", "PRELIMINARY RECOMMENDATION"),
        ("ADD AN EXTRA PLAYOFF DEFENSE", "NO RECOMMENDATION")]
    add_playoff = df["options"][2]
    assert add_playoff["summary"].endswith("Not executable yet: NO SAFE DROP VERIFIED — releasing CIN waits for the Week 11 check, and no bench player is releasable.")
    assert add_playoff["playoff"] == ("PIT: ROS ECR 5.0 (experts 4–6) · playoff weeks W12 vs SEA, W13 vs SEA, W14 vs SEA. "
                                      "Compared with your CIN: ROS ECR 12.0 (experts 11–13) · playoff weeks W12 vs CLE, W13 vs CLE, W14 vs CLE")
    assert center["top"]["action"] == "PRELIMINARY RECOMMENDATION" and center["top"]["text"].startswith("Decide on PIT before waivers process")
    assert center["safe_drop"]["label"] == "NO SAFE DROP VERIFIED" and center["changes"][0].startswith("Week 11 comparisons:")


def test_stale_rest_of_season_withholds_every_preliminary_playoff_claim():
    stale = rollover_rankings({"rb-q": ros("RB", 10), "rb-2": ros("RB", 12), "rb-bench": ros("RB", 20), "CIN": ros("DEF", 12), "PIT": ros("DEF", 5)})
    for row in stale["horizons"]["rest_of_season"]["ranks"].values():
        row["source_age_seconds"] = 8 * 86400
    decision, push = rollover_push(decision_rankings=stale)
    df, center = push["defense"], push["action_center"]
    assert decision["rest_of_season"]["state"] == "STALE"
    assert [option["action"] for option in df["options"]].count("PRELIMINARY RECOMMENDATION") == 0
    assert df["options"][2]["summary"].startswith("Not supported: The newest rest-of-season consensus was published")
    assert center["top"]["action"] == "MONITOR" and center["top"]["text"].startswith("Watch rb-q (Questionable) before kickoff; rb-bench is your verified cover.")
    assert push["running_backs"]["rest_of_season"]["action"] == "NO RECOMMENDATION"


def test_injury_cover_and_openings_show_only_players_the_engine_verified_as_available():
    _, push = rollover_push()
    rb = push["running_backs"]
    assert push["risks"] == ["rb-q (RB, MIA) is Questionable; rb-bench is your verified bench cover."]
    assert (rb["insurance_call"]["state"], rb["insurance_call"]["player"]) == ("SCREENING", "rb-mia2")
    assert "Screening only" in rb["insurance_call"]["text"]
    # The unresolved NYG back never reaches the screen, and your own injured starter is insurance, not an opening.
    assert [(row["team"], row["starter"], [option["player"] for option in row["options"]]) for row in rb["openings"]] == [("NYG", "Giants Starter", ["rb-nyg2"])]
    shown = {option["player"] for row in [*rb["insurance"], *rb["openings"]] for option in row["options"]} | {row["player"] for row in rb["leaders"]}
    assert "rb-nyg-unverified" not in shown and shown <= {"rb-mia2", "rb-nyg2"}
    assert push["plan"]["weaknesses"][0] == "rb-q (RB, starter) is Questionable; verified bench cover: rb-bench (RB)."


def test_a_supported_move_is_restated_from_priority_moves_not_rederived():
    roster = [player("CIN", "DEF", "CIN", index=0), player("wr-bench", "WR", "BUF", starter=False)]
    ranks = {"CIN": rank("DEF", 20), "PIT": rank("DEF", 2)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 5), "wr-bench": ros("WR", 30)}
    decision = decide(roster, [candidate("PIT", "DEF", "PIT")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
    (move,) = decision["moves"]
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT")], roles={}, catalog={}, market={},
                              rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
    df = push["defense"]
    assert (move["decision"], move["add"]["player_id"], move["drop"]["player_id"]) == ("ADD_DROP", "PIT", "CIN")
    assert (df["week"]["state"], df["week"]["player"], df["keep"]["state"]) == ("SUPPORTED", "PIT", "REPLACE")
    assert df["week"]["text"] == "ADD PIT · DROP CIN — Priority Move #1."
    assert push["now"] == "Priority Move #1: ADD PIT · DROP CIN."
    assert df["current"]["week_ecr"] == 20.0 and (df["board"][0]["player"], df["board"][0]["week_ecr"], df["board"][0]["priority_move"]) == ("PIT", 2.0, 1)
    # Fresh ranks restore the authoritative path: the decision's move is the one RECOMMENDATION and no preliminary claim survives.
    center = push["action_center"]
    assert (center["transition"], center["top"]["action"], center["top"]["text"]) == ("RANKINGS_AVAILABLE", "RECOMMENDATION", push["now"])
    # The released defense is never shown as KEEP: its card states the release and what keeping it would skip.
    assert [(option["option"], option["action"]) for option in df["options"][:3]] == [
        ("CIN — RELEASED BY PRIORITY MOVE #1", "NO RECOMMENDATION"), ("REPLACE CIN FOR WEEK 11", "RECOMMENDATION"), ("PLAYOFF DEFENSE TO WATCH", "NO RECOMMENDATION")]
    released = df["options"][0]
    assert released["summary"] == "Not kept: Priority Move #1 releases CIN to add PIT. Keeping CIN means skipping that move."
    assert released["roster_cost"] == "Keeping CIN means skipping Priority Move #1 (ADD PIT)." and "protection rule" not in " ".join(released["evidence"])
    assert df["keep"]["label"] == "CIN: RELEASED" and not any(option["option"].startswith("KEEP ") for option in df["options"])
    assert df["options"][2]["summary"] == "Covered by Priority Move #1 (the REPLACE option)." and df["options"][1]["safe_drop"] == "Verified by Priority Move #1."
    actions = [option["action"] for option in df["options"]] + [push["running_backs"][key]["action"] for key in ("week", "insurance_call", "rest_of_season")]
    assert "PRELIMINARY RECOMMENDATION" not in actions + [center["top"]["action"]] and actions.count("RECOMMENDATION") == 1
    assert center["changes"][0] == "Week 11 consensus ranks are published: the Priority Moves are authoritative, and no preliminary item is shown."


def test_no_bid_or_transaction_authority_and_contradictory_ownership_blocks_the_action_center():
    _, push = rollover_push()
    assert (push["submits_transactions"], push["decision_effect"], push["faab"]["value_bid"]) == (False, "INFORMATIONAL_RESTATEMENT", "VALUE-BASED BID UNAVAILABLE")
    assert {key for key in keys(push) if "bid" in key} == {"value_bid"}
    assert all("$" not in option[field] for option in push["defense"]["options"] for field in ("summary", "roster_cost", "safe_drop"))
    blocked = decide([player("rb-q", "RB", "MIA", index=0)], [candidate("rb-mia2", "RB", "MIA")], slots=("RB",), pool_allowed=False,
                     pool_blockers=["WAIVER_DUPLICATE_OWNERSHIP"])
    withheld = build_playoff_push(decision=blocked, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                                  schedule_rows=SCHEDULE, roster=[], candidates=[], roles={}, catalog={}, market={}, rankings={})
    assert (withheld["state"], withheld["action"], withheld["blockers"]) == ("BLOCKED", "BLOCKED", ["WAIVER_DUPLICATE_OWNERSHIP"])
    assert withheld["reason"] == "Withheld: the waiver decision is blocked by a hard safety check (WAIVER_DUPLICATE_OWNERSHIP)."
    assert not {"running_backs", "defense", "action_center"} & set(withheld)


def test_observed_waiver_runs_describe_history_but_never_verify_a_deadline():
    def claim(week, stamp, status="complete"):
        return {"type": "waiver", "status": status, "status_updated": int(stamp.timestamp() * 1000), "leg": week}
    wednesday = datetime(2026, 11, 25, 8, 11, 30, tzinfo=timezone.utc)
    history = {"state": "READ", "rows": [
        {"week": 11, "payload": [claim(11, wednesday), claim(11, wednesday, "failed"), {"type": "free_agent", "status": "complete", "status_updated": 1}]},
        {"week": 12, "payload": json.dumps([claim(12, wednesday + timedelta(days=7, minutes=1)), claim(12, wednesday + timedelta(days=2, hours=-1))])}]}
    deadline = waiver_deadline(history)
    assert (deadline["state"], deadline["label"]) == ("NOT_VERIFIED", "DEADLINE NOT VERIFIED — CHECK SLEEPER")
    assert deadline["recent_runs"] == ["Wed Dec 2 12:12 AM PST", "Thu Nov 26 11:11 PM PST", "Wed Nov 25 12:11 AM PST"]
    assert deadline["pattern"] == ("Observed history, not a deadline: 2 of the last 3 recorded waiver runs processed on Wednesday between 12:11 AM and 12:12 AM "
                                   "(America/Los_Angeles); the most recent processed Wed Dec 2 12:12 AM PST.")
    assert waiver_deadline(None)["pattern"] == "No stored waiver processing history is available to describe past runs."
    _, push = rollover_push(transaction_history=history)
    assert push["action_center"]["deadline"] == deadline and push["action_center"]["limitations"][0] == "Waiver deadline: DEADLINE NOT VERIFIED — CHECK SLEEPER."


def test_rb_need_reads_verified_flex_cover_uncovered_risk_and_required_slots():
    flex_q = {**player("rb-flex", "RB", "BUF", index=1, health="QUESTIONABLE"), "lineup_slot": "FLEX"}
    covered = decide([player("rb-1", "RB", "KC", index=0), flex_q, player("wr-bench", "WR", "CIN", starter=False)], [], slots=("RB", "FLEX"))
    need = build_playoff_push(decision=covered, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=[], candidates=[], roles={}, catalog={}, market={}, rankings={})["running_backs"]["need"]
    # A WR on the bench covers a Questionable RB in the FLEX slot, so no RB add is necessary to field the lineup.
    assert (need["label"], need["action"]) == ("NO RB ADD NECESSARY", "NO RECOMMENDATION") and "wr-bench covers rb-flex (Questionable)" in need["text"]
    uncovered = decide([player("rb-1", "RB", "KC", index=0, health="QUESTIONABLE")], [], slots=("RB",))
    need = build_playoff_push(decision=uncovered, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=[], candidates=[], roles={}, catalog={}, market={}, rankings={})["running_backs"]["need"]
    assert (need["label"], need["action"]) == ("RB COVER NOT VERIFIED", "MONITOR")
    out = decide([player("rb-out", "RB", "KC", index=0, health="OUT")], [candidate("rb-free", "RB", "DEN")], slots=("RB",), this_week={"rb-free": rank("RB", 20)},
                 capacity=2)
    need = build_playoff_push(decision=out, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=[], candidates=[], roles={}, catalog={}, market={}, rankings={})["running_backs"]["need"]
    assert (need["label"], need["action"]) == ("RB ADD NEEDED", "RECOMMENDATION") and need["text"].startswith("Priority Move #1")


def test_defense_options_disclose_missing_defense_statistics_instead_of_inventing_them():
    _, push = rollover_push()
    options, center = push["defense"]["options"], push["action_center"]
    assert all(DEFENSE_STATS_MISSING in option["missing"] for option in options[:3]) and DEFENSE_STATS_MISSING in center["limitations"]
    assert all(option["action"] in ACTION_STATES for option in options) and center["top"]["action"] in ACTION_STATES
    assert options[0]["immediate"] == "CIN vs CLE · no Week 11 rank yet" and options[2]["immediate"] == "PIT vs SEA · no Week 11 rank yet"
    assert options[2]["roster_cost"] == "Needs a roster spot: CIN (protected until the Week 11 check) or a bench player (none releasable)."


def test_defense_board_includes_every_verified_available_ranked_candidate():
    roster = [player("CLE", "DEF", "CLE", index=0)]
    teams = [team for team in TEAMS if team != "CLE"][:7]
    candidates = [candidate(f"def-{index}", "DEF", team) for index, team in enumerate(teams)]
    rest = {"CLE": ros("DEF", 30), **{f"def-{index}": ros("DEF", index + 10) for index in range(len(teams))}}
    decision = decide(roster, candidates, slots=("DEF",), rest_of_season=rest, capacity=2)
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts(f"def-{index}", "DEF", team) for index, team in enumerate(teams)],
                              roles={}, catalog={}, market={}, rankings={"horizons": {"this_week": {"state": "UNAVAILABLE", "max_age_seconds": 172800, "ranks": {}}}})
    board = push["defense"]["board"]
    assert len(board) == len(teams) == 7
    assert {item["player_id"] for item in board} == {f"def-{index}" for index in range(len(teams))}


def test_kicker_card_keeps_ros_edges_preliminary_and_only_restates_shared_moves():
    decision, push = kicker_push(current_ros=30, alternative_ros=2)
    kicker = push["kicker"]
    assert decision["moves"] == []
    assert (kicker["action"], kicker["state_label"], kicker["submits_transactions"]) == ("PRELIMINARY RECOMMENDATION", "PRELIMINARY PLAYOFF OPTION", False)
    assert "not an executable add/drop" in kicker["text"] and "Week 11 kicker consensus ranks are unavailable" in kicker["missing"][0]
    assert kicker["current"]["player"] == "cam-k" and kicker["current"]["playoff_games"] == [
        {"week": 12, "text": "vs TEN"}, {"week": 13, "text": "vs TEN"}, {"week": 14, "text": "vs TEN"}]
    assert kicker["alternatives"][0]["player"] == "free-k" and kicker["alternatives"][0]["playoff_games"][0]["text"] == "vs LAR"
    assert kicker["drop"] is None and kicker["safe_drop"] != "Verified by Priority Move #1."

    weekly = {"cam-k": rank("K", 30), "free-k": rank("K", 5)}
    move_decision, moved = kicker_push(current_ros=30, alternative_ros=2, this_week=weekly, capacity=2)
    kicker = moved["kicker"]
    assert len(move_decision["moves"]) == 1 and move_decision["moves"][0]["decision"] == "ADD"
    assert (kicker["action"], kicker["add"]["player"], kicker["drop"], kicker["safe_drop"]) == (
        "RECOMMENDATION", "free-k", None, "No release needed: the shared move uses an open roster spot.")
    assert kicker["week"]["text"] == "ADD free-k (open roster spot) — Priority Move #1."


def test_skill_position_and_league_scoring_cards_disclose_only_shared_or_configured_evidence():
    _, waiting = rollover_push()
    additional = waiting["best_additional_player"]
    assert (additional["action"], additional["state_label"], additional["player"], additional["drop"]) == (
        "NO RECOMMENDATION", "NO UPGRADE VERIFIED", None, None)
    assert additional["safe_drop"] == "No additional add beyond the Priority Moves."
    assert [item["position"] for item in additional["alternatives"]] == ["RB"]
    assert "Week 11 consensus ranks are not published" in additional["why"]

    roster = [player("wr-start", "WR", "BUF", index=0)]
    candidates = [candidate("wr-free", "WR", "SEA")]
    weekly = {"wr-start": rank("WR", 30), "wr-free": rank("WR", 5)}
    rest = {"wr-start": ros("WR", 30), "wr-free": ros("WR", 2)}
    decision = decide(roster, candidates, slots=("WR",), this_week=weekly, rest_of_season=rest, capacity=2)
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("wr-free", "WR", "SEA")], roles={}, catalog={}, market={},
                              rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": weekly}}})
    move = decision["moves"][0]
    additional = push["best_additional_player"]
    assert additional["action"] == "RECOMMENDATION" and additional["player"]["player"] == move["add"]["player"]
    assert additional["priority"] == move["priority"] and additional["drop"] is None
    assert additional["safe_drop"] == "No release needed: the shared move uses an open roster spot."

    scoring = {
        "fgm_0_19": 3, "fgm_20_29": 3, "fgm_30_39": 3, "fgm_40_49": 4, "fgm_50_59": 5, "fgm_60p": 0, "xpm": 1,
        "pts_allow_0": 10, "pts_allow_1_6": 7, "pts_allow_7_13": 4, "pts_allow_14_20": 1, "pts_allow_21_27": 0,
        "pts_allow_28_34": -1, "pts_allow_35p": -4, "sack": 1, "int": 2, "fum_rec": 2, "def_td": 6, "safe": 2, "blk_kick": 2,
    }
    scoring = {**scoring, "fgm_60p": 0, "fgmiss": -1, "pts_allow": 0, "yds_allow_0_100": 0, "yds_allow_550p": -3, "def_st_td": 6, "def_mystery_rule": 2}
    _, scored = kicker_push(scoring_settings=scoring)
    kicker_rows = [(row["label"], row["points"]) for row in scored["kicker"]["scoring"]["rows"]]
    defense_rows = [(row["label"], row["points"]) for row in scored["defense"]["scoring"]["rows"]]
    # A key worth zero points changes no score, so it is hidden (and is not reported missing); non-zero keys get readable labels.
    assert not any(label.startswith("Field goal: 60+") for label, _ in kicker_rows) and ("Missed field goal", -1) in kicker_rows
    # Raw/unlabelled zero keys (bare pts_allow, yds_allow tiers at 0) are hidden; non-zero yards tiers are labelled; nothing shows a raw key.
    assert ("Yards allowed: 550+", -3) in defense_rows and ("Special-teams touchdown", 6) in defense_rows
    assert not any(label.startswith(("Yards allowed: 0-100", "Points allowed (per point)")) for label, _ in defense_rows)
    assert not any("Sleeper key" in label or "_" in label for label, _ in kicker_rows + defense_rows)
    assert scored["defense"]["scoring"]["unlabeled_count"] == 1 and scored["kicker"]["scoring"]["unlabeled_count"] == 0
    # Points-allowed tiers stay even at zero so the D/ST ladder has no gap.
    assert ("Points allowed: 21-27", 0) in [(row["label"], row["points"]) for row in scored["defense"]["scoring"]["rows"]]
    assert ("Points allowed: 35+", -4) in [(row["label"], row["points"]) for row in scored["defense"]["scoring"]["rows"]]
    assert scored["kicker"]["scoring"]["state"] == scored["defense"]["scoring"]["state"] == "AVAILABLE"
    _, observed = rollover_push(defense_evidence=defense_evidence())
    assert POINTS_ALLOWED_MISSING in observed["defense"]["matchup"]["limitations"]


def test_candidate_facts_use_the_verified_catalog_team_and_sleeper_depth_listing():
    row = push_candidate_facts({"player_id": 7, "player": "Back", "position": "rb", "nfl_team": "JAC", "identity_resolution": {"catalog_team": "NYG"},
                                "evidence_context": {"health_state": "HEALTHY"}, "sleeper_depth_chart_position": "RB", "sleeper_depth_chart_order": 2})
    assert row == {"player_id": "7", "player": "Back", "position": "RB", "team": "NYG", "health_state": "HEALTHY", "depth_chart_position": "RB", "depth_chart_order": 2}


def test_the_pre_waiver_action_center_renders_every_section_and_state_without_a_bid():
    scoring = {
        "fgm_0_19": 3, "fgm_20_29": 3, "fgm_30_39": 3, "fgm_40_49": 4, "fgm_50_59": 5, "fgm_60p": 0, "xpm": 1,
        "pts_allow_0": 10, "pts_allow_1_6": 7, "pts_allow_7_13": 4, "pts_allow_14_20": 1, "pts_allow_21_27": 0,
        "pts_allow_28_34": -1, "pts_allow_35p": -4, "sack": 1, "int": 2, "fum_rec": 2, "def_td": 6, "safe": 2, "blk_kick": 2,
    }
    _, push = rollover_push(league={**LEAGUE, "scoring_settings": scoring})
    template = Environment(loader=FileSystemLoader(Path(__file__).resolve().parents[1] / "templates")).get_template("_waiver_playoff_push.html")
    html = template.render(waiver_playoff_push=push)
    for text in ("PRE-WAIVER ACTION CENTER", "PLAYOFF PUSH: WEEK 11", "Final regular-season week", "1</span>CURRENT OBJECTIVE", "2</span>WAIVER DEADLINE",
                 "DEADLINE NOT VERIFIED — CHECK SLEEPER", "3</span>TOP PRIORITY", "4</span>RUNNING BACK OPTIONS", "5</span>DEFENSE OPTIONS",
                 "6</span>SAFE DROP STATUS", "7</span>FAAB CONTEXT", "8</span>WHAT CHANGES WHEN RANKINGS ARRIVE?", "9</span>DATA LIMITATIONS",
                 "BEST ADDITIONAL PLAYER — QB / RB / WR / TE", "KICKER OPTIONS", "Sleeper league kicker scoring", "Sleeper league D/ST scoring",
                 "Field goal: 0-19 yards: 3 point(s)", "Points allowed: 35+: -4 point(s)", "not a kicker-points projection",
                 "omitted keys are not inferred as zero",
                 'data-action="PRELIMINARY RECOMMENDATION"', 'data-action="INFORMATIONAL WATCHLIST"', 'data-action="MONITOR"', 'data-action="NO RECOMMENDATION"',
                 "NO RB ADD NECESSARY", "NO SAFE DROP VERIFIED", "Value-based bid unavailable", 'id="playoff-push-rb-openings"', "Giants Starter is Out (Calf)",
                 "@media(max-width:700px)"):
        assert text in html
    # Missing workload evidence is stated, never shown as a zero or a poor role.
    assert "Observed role: not available from the stored sources" in html
    assert "Recommended bid" not in html and "provisional $" not in html and "$41 of $100 remaining" in html
    assert html.index("1</span>CURRENT OBJECTIVE") < html.index("3</span>TOP PRIORITY") < html.index("9</span>DATA LIMITATIONS") < html.index('id="playoff-push-plan"')
    assert template.render(waiver_playoff_push=None).strip() == ""
    blocked = template.render(waiver_playoff_push={"state": "BLOCKED", "action": "BLOCKED", "reason": "Withheld: blocked."})
    assert 'data-action="BLOCKED"' in blocked and "Withheld: blocked." in blocked and "TOP PRIORITY" not in blocked


def test_observed_defense_statistics_inform_but_never_change_the_decision_options_protections_or_faab():
    decision, plain = rollover_push()
    snapshot = copy.deepcopy(decision)
    _, informed = rollover_push(decision=decision, defense_evidence=defense_evidence())
    assert decision == snapshot and informed["submits_transactions"] is False

    def options(push):
        return [(item["option"], item["action"], item["summary"], item.get("blocker"), item["immediate"], item["playoff"], item["roster_cost"], item["safe_drop"])
                for item in push["defense"]["options"]]

    assert options(informed) == options(plain)
    for key in ("transition", "objective", "deadline", "top", "safe_drop", "faab", "changes"):
        assert informed["action_center"][key] == plain["action_center"][key]
    assert (informed["running_backs"], informed["faab"], informed["now"]) == (plain["running_backs"], plain["faab"], plain["now"])
    assert informed["defense"]["safe_drop"] == plain["defense"]["safe_drop"] and informed["defense"]["board"] == plain["defense"]["board"]
    assert informed["defense"]["next_action"]["action"] == plain["defense"]["next_action"]["action"] == "PRELIMINARY RECOMMENDATION"
    # Only the evidence and gap lines change: the observed statistics are named, and points allowed replaces "not stored".
    assert informed["defense"]["options"][0]["evidence"][-1] == "Observed nflverse team statistics through Week 10 (informational; they never change this option)"
    assert POINTS_ALLOWED_MISSING in informed["defense"]["options"][2]["missing"] and DEFENSE_STATS_MISSING in plain["defense"]["options"][2]["missing"]
    assert POINTS_ALLOWED_MISSING in informed["action_center"]["limitations"] and DEFENSE_STATS_MISSING not in informed["action_center"]["limitations"]
    matchup = informed["defense"]["matchup"]
    # Every observed indicator favors PIT's matchup with SEA over CIN's with CLE, so each horizon names PIT; the expert view stays separate.
    assert (matchup["state"], [call["state"] for call in matchup["calls"]]) == ("AVAILABLE", ["FAVORS_ALTERNATIVE"] * 3)
    assert matchup["calls"][1]["expert"] == "Expert consensus for the rest of the season: PIT ROS ECR 5.0 (experts 4–6) vs CIN 12.0 (experts 11–13) — CLEAR ROS EDGE."
    assert matchup["calls"][0]["expert"] == "Week 11 expert ranks are not published yet."
    assert "Observed statistics favor PIT for Week 11, your playoff weeks, and the championship week." in informed["defense"]["next_action"]["text"]
    assert plain["defense"]["matchup"]["state"] == "UNAVAILABLE" and "Observed team statistics are not available" in plain["defense"]["next_action"]["text"]


def test_the_defense_section_orders_both_horizons_keeps_details_collapsed_and_stacks_on_mobile():
    template = Environment(loader=FileSystemLoader(Path(__file__).resolve().parents[1] / "templates")).get_template("_waiver_playoff_push.html")
    _, push = rollover_push(defense_evidence=defense_evidence())
    html = template.render(waiver_playoff_push=push)
    section = html[html.index('id="playoff-push-def"'):html.index('id="push-safe-drop"')]
    order = ["CURRENT DEFENSE:", "TOP AVAILABLE ALTERNATIVE:", "BEST WEEK 11 DEFENSE", "BEST PLAYOFF DEFENSE", "BEST CHAMPIONSHIP DEFENSE",
             "WEEK 11 MATCHUP COMPARISON", "PLAYOFF MATCHUP COMPARISON", "DEFENSIVE STATISTICS", "EVIDENCE AND LIMITATIONS", "ROSTER OPTIONS",
             "SAFE DROP STATUS:", "RECOMMENDED NEXT ACTION:"]
    positions = [section.index(text) for text in order]
    assert positions == sorted(positions)
    assert "Observed nflverse team statistics · completed games through Week 10" in section and "points allowed is not available" in section
    assert "PIT — every observed indicator favors it or is even</strong>" in section and "Expert view (separate from the observed statistics)" in section
    # Week 11 plus three playoff weeks, eight indicators each; every cell names its column so rows stack on a phone without losing context.
    assert section.count('data-label="Favors"') == 32 and "td[data-label]::before" in html and "@media(max-width:700px)" in html
    assert not re.search(r"<details[^>]*\bopen\b", section) and "Recommended bid" not in section and "%" not in re.sub(r"<style.*?</style>", "", section, flags=re.S)
    _, stale = rollover_push(defense_evidence=defense_evidence("NOT_CURRENT"))
    stale_section = template.render(waiver_playoff_push=stale)
    assert "NOT CURRENT</span> — Retrieved Mon Dec 7 1:00 PM PST" in stale_section and "NOT COMPARED" in stale_section
    assert "every observed indicator favors it" not in stale_section
    # Not-current figures are shown for reference only: no indicator names a side.
    assert stale_section.count('data-label="Favors"><strong>Not compared</strong>') == 32 and 'data-label="Favors"><strong>PIT</strong>' not in stale_section


def test_defense_options_restate_a_defense_move_that_keeps_the_starting_defense():
    week = {"CIN": rank("DEF", 20), "DAL": rank("DEF", 25), "PIT": rank("DEF", 2)}
    rest = {"CIN": ros("DEF", 12), "DAL": ros("DEF", 30), "PIT": ros("DEF", 5)}

    def defense(roster, this_week=week, rest_of_season=rest, **kwargs):
        decision = decide(roster, [candidate("PIT", "DEF", "PIT")], slots=("DEF",), this_week=this_week, rest_of_season=rest_of_season, **kwargs)
        push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                                  schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT")], roles={}, catalog={}, market={}, rankings={})
        return decision, push["defense"]

    both = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    # A this-week upgrade adds PIT by releasing the bench defense (DAL): PIT takes the DEF slot in Week 11 and CIN stays rostered, so no option
    # may describe releasing CIN, and the Week 11 replacement carries the move's recommendation.
    swap, df = defense(both)
    assert [(move["kind"], move["decision"], move["add"]["player"], move["drop"]["player"]) for move in swap["moves"]] == [
        ("CURRENT_WEEK_UPGRADE", "ADD_DROP", "PIT", "DAL")]
    assert [(option["option"], option["action"]) for option in df["options"]] == [
        ("KEEP CIN", "NO RECOMMENDATION"), ("REPLACE CIN FOR WEEK 11", "RECOMMENDATION"), ("PLAYOFF DEFENSE TO WATCH", "NO RECOMMENDATION"),
        ("ADD AN EXTRA PLAYOFF DEFENSE", "NO RECOMMENDATION")]
    keep, replace, hold = df["options"][0], df["options"][1], df["options"][3]
    assert keep["summary"] == "CIN stays on your roster: Priority Move #1 adds PIT by releasing DAL to take your DEF slot in Week 11."
    assert (replace["summary"], replace["roster_cost"], replace["safe_drop"]) == (
        "Week 11: Priority Move #1 adds PIT by releasing DAL to take your DEF slot; CIN stays on your roster. Current-week DEF consensus rank 2.0 vs "
        "20.0 (lower is better).", "Releases DAL.", "Verified by Priority Move #1.")
    assert (hold["roster_cost"], hold["safe_drop"], df["safe_drop"]) == ("Releases DAL.", "Verified by Priority Move #1.", "Verified by Priority Move #1, which releases DAL.")
    assert "Releases CIN" not in json.dumps(df["options"]) and df["next_action"] == {
        "action": "RECOMMENDATION", "text": "Priority Move #1: ADD PIT · DROP DAL."}
    assert hold["summary"].endswith("You would hold PIT and CIN.")
    # A third rostered defense that the move keeps is listed among the held defenses (never hidden); the released one never is.
    three, df = defense([*both, player("NE", "DEF", "NE", starter=False)], this_week={**week, "NE": rank("DEF", 21)},
                        rest_of_season={**rest, "NE": ros("DEF", 8)})
    assert [(move["add"]["player"], move["drop"]["player"]) for move in three["moves"]] == [("PIT", "DAL")]
    assert df["options"][3]["summary"].endswith("You would hold PIT, CIN and NE.") and df["options"][3]["playoff"] == "Holds PIT, CIN and NE."
    # The title is neutral (no count that depends on a release); the held defenses are stated in the summary.
    assert df["options"][3]["option"] == "ADD AN EXTRA PLAYOFF DEFENSE"
    # With an open roster spot the same this-week add releases nobody.
    open_spot, df = defense([player("CIN", "DEF", "CIN", index=0)], capacity=2)
    assert [(move["kind"], move["decision"], move.get("drop")) for move in open_spot["moves"]] == [("CURRENT_WEEK_UPGRADE", "ADD", None)]
    assert (df["options"][1]["action"], df["options"][1]["roster_cost"], df["options"][1]["safe_drop"], df["safe_drop"]) == (
        "RECOMMENDATION", "Uses an open roster spot.", "Not needed: open roster spot.", "No release needed: Priority Move #1 uses an open roster spot.")
    assert df["options"][1]["summary"].startswith("Week 11: Priority Move #1 adds PIT into an open roster spot to take your DEF slot; CIN stays on your roster.")
    # A rest-of-season depth move (PIT behind CIN this week) is not a Week 11 replacement, so REPLACE reads "Not needed".
    depth, df = defense(both, this_week={**week, "PIT": rank("DEF", 22)})
    assert [(move["kind"], move["drop"]["player"]) for move in depth["moves"]] == [("DEPTH_UPGRADE", "DAL")]
    assert (df["options"][1]["action"], df["options"][1]["summary"], df["options"][1]["roster_cost"]) == (
        "NO RECOMMENDATION", "Not needed: Priority Move #1 adds PIT by releasing DAL and keeps CIN.", "None: CIN is not released.")
    assert "Releases CIN" not in json.dumps(df["options"])


def test_alternative_defense_card_never_claims_protection_or_another_moves_verification():
    # The engine replaces CIN with PIT this week; NO is the defense clearly ahead for the rest of the season but is not the move's add.
    roster = [player("CIN", "DEF", "CIN", index=0)]
    ranks = {"CIN": rank("DEF", 20), "PIT": rank("DEF", 2), "NO": rank("DEF", 30)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 6), "NO": ros("DEF", 3)}
    decision = decide(roster, [candidate("PIT", "DEF", "PIT"), candidate("NO", "DEF", "NO")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
    (move,) = decision["moves"]
    assert (move["add"]["player_id"], move["drop"]["player_id"]) == ("PIT", "CIN")
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT"), facts("NO", "DEF", "NO")], roles={}, catalog={},
                              market={}, rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
    options = {option["option"]: option for option in push["defense"]["options"]}
    alternative = options["PLAYOFF DEFENSE TO WATCH"]
    assert alternative["player"] == "NO"
    assert "protected" not in alternative["roster_cost"] and "Verified by Priority Move" not in alternative["safe_drop"]
    assert alternative["roster_cost"].startswith("Needs a roster spot: Priority Move #1 already releases CIN for PIT")
    assert "CIN — RELEASED BY PRIORITY MOVE #1" in options and not any(name.startswith("KEEP ") for name in options)
    assert all("protected" not in item["reason"] or item["player"] != "CIN" for item in push["plan"]["protect"])
    # The extra-defense card pairs the alternative with the added defense, never the released one.
    hold = push["defense"]["options"][3]
    assert hold["option"].startswith("ADD AN EXTRA PLAYOFF DEFENSE") and hold["playoff"] == "Adds NO beside PIT." and "beside CIN" not in json.dumps(hold)


def test_extra_defense_watchlist_states_each_bench_release_outcome_on_the_post_move_roster():
    # Live shape: the move adds PIT and releases the starting CIN; the bench holds DAL (DEF) and an Out WR. NO is clearly ahead for the playoffs.
    roster = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    ranks = {"CIN": rank("DEF", 20), "PIT": rank("DEF", 2), "NO": rank("DEF", 30), "DAL": rank("DEF", 25)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 6), "NO": ros("DEF", 3), "DAL": ros("DEF", 5)}
    decision = decide(roster, [candidate("PIT", "DEF", "PIT"), candidate("NO", "DEF", "NO")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
    move = decision["moves"][0]
    assert (move["add"]["player"], move["drop"]["player"]) == ("PIT", "CIN")
    decision["drop_candidates"] = {"players": [
        {"player_id": "CIN", "player": "CIN", "position": "DEF", "state": "VERIFIED_DROP"},
        {"player_id": "wr-out", "player": "Out WR", "position": "WR", "state": "RELEASABLE"},
        {"player_id": "DAL", "player": "DAL", "position": "DEF", "state": "RELEASABLE"}]}
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT"), facts("NO", "DEF", "NO")], roles={}, catalog={},
                              market={}, rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
    hold = push["defense"]["options"][3]
    assert (hold["option"], hold["action"]) == ("ADD AN EXTRA PLAYOFF DEFENSE — WATCHLIST", "INFORMATIONAL WATCHLIST")
    assert hold["summary"].startswith("Release Out WR (WR) → you hold PIT, DAL and NO (3 defenses); "
                                      "release DAL (DEF) → you hold PIT and NO (2 defenses). ")
    assert hold["summary"].endswith("Not checked by the waiver engine — not a recommendation.")
    # The move's own release (CIN) is never offered again, and no count appears in the title.
    assert "release CIN" not in hold["summary"].lower() and not any(word in hold["option"] for word in ("TWO", "THREE"))


def test_playoff_weeks_exclude_past_rounds_and_weeks_after_the_final():
    _, current = rollover_push()
    assert current["playoff_weeks"] == [WEEK + 1, WEEK + 2, WEEK + 3]
    _, later = rollover_push(week=WEEK + 2)
    assert later["playoff_weeks"] == [WEEK + 2, WEEK + 3]
    _, after = rollover_push(week=WEEK + 4)
    assert after["playoff_weeks"] == []


def test_final_fantasy_week_from_the_bracket_or_team_count_and_never_guessed():
    from services.waiver_playoff_push import final_fantasy_week
    settings = LEAGUE["settings"]
    assert final_fantasy_week(settings, BRACKET) == WEEK + 3
    assert final_fantasy_week(settings) == WEEK + 3  # six teams: three one-week rounds
    assert final_fantasy_week({**settings, "playoff_teams": 4}) == WEEK + 2
    assert final_fantasy_week({**settings, "playoff_round_type": 2}, BRACKET) is None
    assert final_fantasy_week({}) is None and final_fantasy_week(None) is None


def test_players_to_protect_never_include_a_releasable_or_released_player():
    from services.waiver_playoff_push import _roster_plan
    decision = {"ros_value": {"drop_status": {"a": {"state": "PROTECTED", "reason": "value"}, "b": {"state": "PROTECTED", "reason": "rule"},
                                              "c": {"state": "PROTECTED", "reason": "value"}}},
                "drop_candidates": {"players": [{"player_id": "a", "player": "A", "position": "WR", "state": "RELEASABLE"}]},
                "moves": [{"decision": "ADD_DROP", "drop": {"player_id": "c", "player": "C"}}]}
    roster = [{"player_id": pid, "player": pid.upper(), "position": "WR", "is_starter": False} for pid in ("a", "b", "c")]
    plan = _roster_plan(decision, roster, {"weeks": set(), "teams": set(), "games": set()}, [])
    assert [item["player"] for item in plan["protect"]] == ["B"]


def test_consensus_rank_formatting_tolerates_non_float_values():
    from services.waiver_playoff_push import _ecr
    assert (_ecr(12), _ecr(12.34), _ecr("7.25"), _ecr(None), _ecr(True), _ecr("n/a"), _ecr({})) == ("12.0", "12.3", "7.2", None, None, None, None)


@pytest.mark.parametrize("bench_releases", [True, False])
def test_extra_defense_card_never_pairs_the_moves_own_add_with_itself(bench_releases):
    # The move releases the starting CIN and adds PIT, the only defense clearly ahead (covers_best): the card is covered by the move.
    roster = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    ranks = {"CIN": rank("DEF", 20), "PIT": rank("DEF", 2), "DAL": rank("DEF", 25)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 3), "DAL": ros("DEF", 5)}
    decision = decide(roster, [candidate("PIT", "DEF", "PIT")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
    move = decision["moves"][0]
    assert (move["add"]["player"], move["drop"]["player"]) == ("PIT", "CIN")
    decision["drop_candidates"] = {"players": [{"player_id": "DAL", "player": "DAL", "position": "DEF", "state": "RELEASABLE"}] if bench_releases else []}
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT")], roles={}, catalog={}, market={},
                              rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
    hold = push["defense"]["options"][3]
    text = json.dumps(hold)
    assert hold["action"] == "NO RECOMMENDATION" and hold["option"] == "ADD AN EXTRA PLAYOFF DEFENSE"
    assert hold["summary"].startswith("Covered by Priority Move #1, which adds PIT")
    assert "PIT and PIT" not in text and "beside PIT" not in text and "beside CIN" not in text


def _render_push(push):
    template = Environment(loader=FileSystemLoader(Path(__file__).resolve().parents[1] / "templates")).get_template("_waiver_playoff_push.html")
    return template.render(waiver_playoff_push=push)


def test_defense_card_names_the_priority_move_add_and_labels_other_defenses_as_watch_only():
    # Close call this week (overlapping ranges) with a clear ROS edge: an OPTIONAL move adding PIT; NO is the top ROS alternative but not the add.
    roster = [player("CIN", "DEF", "CIN", index=0)]
    ranks = {"CIN": rank("DEF", 6), "PIT": rank("DEF", 5), "NO": rank("DEF", 30)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 6), "NO": ros("DEF", 3)}
    decision = decide(roster, [candidate("PIT", "DEF", "PIT"), candidate("NO", "DEF", "NO")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
    (move,) = decision["moves"]
    assert (move["add"]["player_id"], move["drop"]["player_id"], move["urgency"]) == ("PIT", "CIN", "OPTIONAL")
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT"), facts("NO", "DEF", "NO")], roles={}, catalog={},
                              market={}, rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
    # The Top Priority tag follows the move's urgency: a close call is OPTIONAL, not RECOMMENDATION.
    assert push["action_center"]["top"]["action"] == "OPTIONAL" and "OPTIONAL" in ACTION_STATES
    assert push["defense"]["move_add"] == {"priority": 1, "player": "PIT", "player_id": "PIT"}
    html = _render_push(push)
    assert 'PRIORITY MOVE #1:</span> ADD PIT' in html and "ALSO WATCH (INFORMATIONAL):</span>" in html
    assert "TOP AVAILABLE ALTERNATIVE" not in html and 'data-action="OPTIONAL"' in html
    assert "PLAYOFF DEFENSE TO WATCH" in html and "ADD A PLAYOFF DEFENSE" not in html
    # Without a defense move the plain alternative label stays.
    _, plain = rollover_push()
    assert plain["defense"]["move_add"] is None and "TOP AVAILABLE ALTERNATIVE" in _render_push(plain)


def test_faab_card_never_prints_none_dollars_and_bracket_is_not_provisional_once_playoffs_start():
    _, push = rollover_push()
    push["action_center"]["faab"] = {**push["action_center"]["faab"], "state": "AVAILABLE", "remaining": None, "budget": None}
    html = _render_push(push)
    assert "$None" not in html and "Budget unavailable" in html
    push["action_center"]["faab"] = {**push["action_center"]["faab"], "remaining": 39, "budget": None}
    html = _render_push(push)
    assert "$39 remaining" in html and "$None" not in html
    _, playoffs = rollover_push(week=WEEK + 2)
    text = playoffs["playoffs"]["text"]
    assert playoffs["phase"] == "PLAYOFFS" and "provisional" not in text and text.startswith("Sleeper's playoff bracket gave you a first-round bye")


def test_extra_defense_card_pairs_the_next_clear_defense_when_the_move_adds_the_best_one():
    # The move releases CIN for PIT (the best clear-edge defense); NO is also clearly ahead of CIN, so the card pairs NO with PIT.
    roster = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    ranks = {"CIN": rank("DEF", 20), "PIT": rank("DEF", 2), "NO": rank("DEF", 30), "DAL": rank("DEF", 25)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 3), "NO": ros("DEF", 6), "DAL": ros("DEF", 5)}
    decision = decide(roster, [candidate("PIT", "DEF", "PIT"), candidate("NO", "DEF", "NO")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
    move = decision["moves"][0]
    assert (move["add"]["player"], move["drop"]["player"]) == ("PIT", "CIN")
    decision["drop_candidates"] = {"players": []}
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT"), facts("NO", "DEF", "NO")], roles={}, catalog={},
                              market={}, rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
    hold = push["defense"]["options"][3]
    text = json.dumps(hold)
    # DAL stays rostered (no bench release here), so the post-move holding is PIT and DAL.
    assert hold["playoff"] == "Adds NO beside PIT and DAL."
    assert "PIT and PIT" not in text and "beside CIN" not in text and "Covered by Priority Move" not in hold["summary"]


def _def_push(roster, cands, week, rest, slots=("DEF",), capacity=None):
    kwargs = {"capacity": capacity} if capacity else {}
    decision = decide(roster, [candidate(pid, pos, team) for pid, pos, team in cands], slots=slots, this_week=week, rest_of_season=rest, **kwargs)
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts(pid, pos, team) for pid, pos, team in cands], roles={}, catalog={},
                              market={}, rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": week}}})
    return decision, push


def test_defense_cards_never_offer_a_release_a_priority_move_already_takes():
    # Bench swap: Priority Move #1 adds PIT by releasing the bench DAL and keeps CIN; NO is clearly ahead for the rest of the season.
    roster = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    decision, push = _def_push(roster, [("PIT", "DEF", "PIT"), ("NO", "DEF", "NO")],
                               {"CIN": rank("DEF", 20), "DAL": rank("DEF", 25), "PIT": rank("DEF", 2), "NO": rank("DEF", 30)},
                               {"CIN": ros("DEF", 12), "DAL": ros("DEF", 30), "PIT": ros("DEF", 5), "NO": ros("DEF", 3)})
    assert [(m["add"]["player"], m["drop"]["player"]) for m in decision["moves"] if m["decision"] == "ADD_DROP"] == [("PIT", "DAL")]
    watch = push["defense"]["options"][2]
    assert watch["player"] == "NO" and "DAL" not in watch["roster_cost"] and "DAL" not in watch["safe_drop"]
    assert "DAL" not in push["defense"]["options"][3]["safe_drop"]
    # The action center lists DAL as Move #1's release, not as a spare one.
    assert [(p["player"], p["label"]) for p in push["action_center"]["safe_drop"]["players"]] == [("DAL", "Released by Priority Move #1")]
    # A WR move that takes the only releasable bench player leaves no release for any defense card.
    roster = [player("CIN", "DEF", "CIN", index=0), player("wr-start", "WR", "KC", index=1), player("wr-bench", "WR", "BUF", starter=False)]
    decision, push = _def_push(roster, [("wr-free", "WR", "DEN"), ("NO", "DEF", "NO")],
                               {"CIN": rank("DEF", 5), "NO": rank("DEF", 30), "wr-start": rank("WR", 60), "wr-free": rank("WR", 10), "wr-bench": rank("WR", 80)},
                               {"CIN": ros("DEF", 12), "NO": ros("DEF", 3), "wr-start": ros("WR", 50), "wr-free": ros("WR", 20), "wr-bench": ros("WR", 90)},
                               slots=("DEF", "WR"), capacity=3)
    assert [(m["add"]["player_id"], m["drop"]["player_id"]) for m in decision["moves"]] == [("wr-free", "wr-bench")]
    assert not [o["option"] for o in push["defense"]["options"] if any("wr-bench" in (o.get(f) or "") for f in ("summary", "roster_cost", "safe_drop"))]
    assert "wr-bench" not in push["defense"]["safe_drop"] and push["plan"]["flexibility"] == "No bench release left after the Priority Moves."


def test_hold_outcomes_never_dangles_when_only_the_moves_own_release_is_listed():
    text = _hold_outcomes({"player": "NO", "player_id": "NO"}, [{"player_id": "CIN", "player": "CIN", "position": "DEF"}], ["PIT"], {"player_id": "CIN"})
    assert text.startswith("No bench release left after the Priority Moves") and "Release" not in text and "one of these bench releases" not in text


def test_an_optional_move_carries_the_same_tag_wherever_the_defense_section_restates_it():
    roster = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    ranks = {"CIN": rank("DEF", 20), "PIT": rank("DEF", 2), "NO": rank("DEF", 30), "DAL": rank("DEF", 25)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 6), "NO": ros("DEF", 3), "DAL": ros("DEF", 5)}
    for urgency, tag in (("OPTIONAL", "OPTIONAL"), ("MATERIAL", "RECOMMENDATION")):
        decision = decide(roster, [candidate("PIT", "DEF", "PIT"), candidate("NO", "DEF", "NO")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
        decision["moves"][0]["urgency"] = urgency
        push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026,
                                  week=WEEK, schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT"), facts("NO", "DEF", "NO")],
                                  roles={}, catalog={}, market={},
                                  rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
        replace = next(o for o in push["defense"]["options"] if o["option"].startswith("REPLACE "))
        tags = {push["action_center"]["top"]["action"], push["defense"]["next_action"]["action"], replace["action"], push["defense"]["week"]["action"]}
        assert tags == {tag}, (urgency, tags)


# --- waiver.championship_view.v1 (DESIGN C1–C2) ---------------------------------------------------------------------------------------

def playoff_league(start, **settings):
    return {"settings": {**LEAGUE["settings"], "playoff_week_start": start, **settings}}


# The six-team bracket after round 2: roster 1 (you) beat roster 4 (m4) and roster 2 beat roster 3 (m3); the 3rd-place game m7 is from the losers.
RESOLVED_BRACKET = [*BRACKET[:2], {**BRACKET[2], "t2": 3, "w": 2, "l": 3}, {**BRACKET[3], "t2": 4, "w": 1, "l": 4}, BRACKET[4], BRACKET[5],
                    {"m": 7, "r": 3, "p": 3, "t1": None, "t2": None, "t1_from": {"l": 3}, "t2_from": {"l": 4}}]


def test_c1_championship_week_view_restates_every_lineup_row_and_flex_is_facts_only():
    decision, push = rollover_push(league=playoff_league(WEEK - 2), bracket=RESOLVED_BRACKET)
    view = push["championship_view"]
    assert (view["contract_id"], view["title"], view["championship"]) == ("waiver.championship_view.v1", "CHAMPIONSHIP VIEW", True)
    assert [row["position"] for row in view["rows"]] == ["QB", "RB", "WR", "TE", "FLEX", "K", "DEF"]
    flex = next(row for row in view["rows"] if row["position"] == "FLEX")
    assert flex["facts_only"] is True and flex["best"].startswith("Facts only:") and "ADD" not in flex["best"] and "Ranks are positional" in flex["monitor"]
    # Every row agrees with the Priority Moves: an executable move is named only where the shared decision has one.
    executable = {move["position"] for move in decision["moves"] if move["decision"] in ("ADD", "ADD_DROP")}
    assert {row["position"] for row in view["rows"] if " ADD " in f" {row['best']}"} == executable
    html = _render_push(push)
    assert "CHAMPIONSHIP VIEW" in html and 'data-facts-only="true"' in html


def test_semifinal_week_is_titled_semifinal_and_regular_season_has_no_view():
    _, semifinal = rollover_push(league=playoff_league(WEEK - 1))
    assert semifinal["championship_view"]["title"] == "SEMIFINAL VIEW"
    _, regular = rollover_push()
    assert regular["championship_view"] is None and "SEMIFINAL VIEW" not in _render_push(regular)


def test_c2_blocked_decision_has_no_championship_view_or_insurance():
    blocked = decide([player("qb", "QB", "CIN", index=0)], [candidate("qb-free", "QB", "DEN")], slots=("QB",), pool_allowed=False,
                     pool_blockers=["WAIVER_DUPLICATE_OWNERSHIP"])
    push = build_playoff_push(decision=blocked, league=playoff_league(WEEK - 2), users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026,
                              week=WEEK, schedule_rows=SCHEDULE, roster=[], candidates=[], roles={}, catalog={}, market={}, rankings={})
    assert push["state"] == "BLOCKED" and "championship_view" not in push and "action_center" not in push


def test_bracket_faab_is_shown_only_when_every_alive_team_balance_is_verified():
    bracket = [{"m": 1, "r": 1, "t1": 1, "t2": 4}, {"m": 2, "r": 1, "t1": 2, "t2": 3}, {"m": 3, "r": 2, "p": 1, "t1": None, "t2": None}]
    rosters = [{**row, "settings": {**row["settings"], "waiver_budget_used": 10 * row["roster_id"]}} for row in ROSTERS]
    _, push = rollover_push(league=playoff_league(WEEK, waiver_budget=100), bracket=bracket, rosters=rosters)
    faab = push["action_center"]["faab"]["bracket"]
    assert faab["state"] == "VERIFIED" and sorted(row["remaining"] for row in faab["rows"]) == [60, 70, 80, 90]
    assert "$" in faab["text"] and "bid" not in faab["text"].lower()
    # One unverified balance (or an unresolved bracket slot) omits the line rather than guessing.
    partial = [*rosters[:3], {**rosters[3], "settings": {key: value for key, value in rosters[3]["settings"].items() if key != "waiver_budget_used"}}, *rosters[4:]]
    _, unverified = rollover_push(league=playoff_league(WEEK, waiver_budget=100), bracket=bracket, rosters=partial)
    assert "bracket" not in unverified["action_center"]["faab"]
    _, unresolved = rollover_push(league=playoff_league(WEEK - 1, waiver_budget=100), rosters=rosters)
    assert "bracket" not in unresolved["action_center"]["faab"]


def test_optional_qb_insurance_reaches_the_action_center_and_views_only_as_preliminary():
    from tests.test_waiver_roster_decision import thin_qb
    decision = thin_qb(final_week=WEEK + 1)
    roster = [{"player_id": "qb", "player": "qb", "position": "QB", "team": "CIN", "is_starter": True, "lineup_slot": "QB", "lineup_index": 0}]
    push = build_playoff_push(decision=decision, league=playoff_league(WEEK - 1), users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026,
                              week=WEEK, schedule_rows=SCHEDULE, roster=roster, candidates=[], roles={}, catalog={}, market={}, rankings={})
    center = push["action_center"]
    items = [center["top"], *center["secondary"]]
    insurance = [item for item in items if "CONDITIONAL INSURANCE" in item["text"]]
    assert len(insurance) == 1 and insurance[0]["action"] == "OPTIONAL" and "no verified release available" in insurance[0]["text"]
    qb_row = next(row for row in push["championship_view"]["rows"] if row["position"] == "QB")
    assert "optional, PRELIMINARY" in qb_row["backup"] and "ADD" not in qb_row["best"]


# --- REPAIR ROUND R1 ------------------------------------------------------------------------------------------------------------------

# Sleeper's real 10-team winners bracket (qa-work/champ-w17/integrity/winners_bracket.json): round 2 (Week 16) title-path games m3/m4 carry
# no "p"; round 3 (Week 17) is the championship m6 (p=1, from the m3/m4 winners) and the 3rd-place game m7 (p=3, from the losers).
REAL_BRACKET = [{"m": 1, "r": 1, "l": 4, "w": 10, "t1": 10, "t2": 4}, {"m": 2, "r": 1, "l": 9, "w": 7, "t1": 9, "t2": 7},
                {"m": 3, "r": 2, "l": None, "w": None, "t1": 8, "t2": 10, "t2_from": {"w": 1}},
                {"m": 4, "r": 2, "l": None, "w": None, "t1": 1, "t2": 7, "t2_from": {"w": 2}},
                {"p": 5, "m": 5, "r": 2, "l": None, "w": None, "t1": 4, "t2": 9, "t2_from": {"l": 2}, "t1_from": {"l": 1}},
                {"p": 1, "m": 6, "r": 3, "l": None, "w": None, "t1": None, "t2": None, "t2_from": {"w": 4}, "t1_from": {"w": 3}},
                {"p": 3, "m": 7, "r": 3, "l": None, "w": None, "t1": None, "t2": None, "t2_from": {"l": 4}, "t1_from": {"l": 3}}]
REAL_SETTINGS = {"playoff_week_start": 15, "playoff_round_type": 0, "waiver_budget": 100}
REAL_ROSTERS = [{"roster_id": rid, "settings": {"waiver_budget_used": used}} for rid, used in ((1, 61), (7, 3), (8, 50), (10, 20), (4, 0), (9, 0))]
REAL_STANDINGS = [{"roster_id": rid, "team": f"Team {rid}"} for rid in (1, 4, 7, 8, 9, 10)]


def resolved_real_bracket(m3=(10, 8), m4=(1, 7)):
    games = {3: m3, 4: m4}
    return [{**match, "w": games[match["m"]][0], "l": games[match["m"]][1]} if match["m"] in games else match for match in REAL_BRACKET]


def test_r1_bracket_faab_covers_the_semifinal_and_both_final_round_games_of_the_real_bracket():
    semi = _bracket_faab(REAL_BRACKET, REAL_ROSTERS, REAL_STANDINGS, REAL_SETTINGS, 16, owner_id=1)
    assert semi["state"] == "VERIFIED" and semi["game"] == "ALIVE" and semi["opponent"]["roster_id"] == 7
    assert semi["opponent_text"] == "Your playoff opponent Team 7 has $97 FAAB remaining (Sleeper)."
    final = _bracket_faab(resolved_real_bracket(), REAL_ROSTERS, REAL_STANDINGS, REAL_SETTINGS, 17, owner_id=1)
    assert final["state"] == "VERIFIED" and final["game"] == "CHAMPIONSHIP" and final["opponent"]["roster_id"] == 10
    assert "Championship — " in final["text"] and "3rd place — " in final["text"]
    third = _bracket_faab(resolved_real_bracket(m4=(7, 1)), REAL_ROSTERS, REAL_STANDINGS, REAL_SETTINGS, 17, owner_id=1)
    assert third["game"] == "3RD_PLACE" and third["opponent"]["roster_id"] == 8
    # Week 17 before Sleeper records the semifinal results: a disclosure, never a guess.
    unresolved = _bracket_faab(REAL_BRACKET, REAL_ROSTERS, REAL_STANDINGS, REAL_SETTINGS, 17, owner_id=1)
    assert unresolved["state"] == "UNRESOLVED" and unresolved["text"].startswith("Bracket FAAB not shown")


def test_r1_view_title_follows_the_owner_bracket_game():
    assert _bracket_game(resolved_real_bracket(), REAL_SETTINGS, 17, 1) == "CHAMPIONSHIP"
    assert _bracket_game(resolved_real_bracket(m4=(7, 1)), REAL_SETTINGS, 17, 1) == "3RD_PLACE"
    assert _bracket_game(REAL_BRACKET, REAL_SETTINGS, 17, 1) is None
    _, third = rollover_push(league=playoff_league(WEEK - 2), bracket=[*BRACKET[:2], {**BRACKET[2], "t2": 3, "w": 3, "l": 2},
                                                                         {**BRACKET[3], "t2": 4, "w": 4, "l": 1}, BRACKET[4], BRACKET[5],
                                                                         {"m": 7, "r": 3, "p": 3, "t1": None, "t2": None, "t1_from": {"l": 3}, "t2_from": {"l": 4}}])
    assert third["championship_view"]["title"] == "3RD-PLACE GAME VIEW" and third["championship_view"]["championship"] is False
    _, unknown = rollover_push(league=playoff_league(WEEK - 2))
    assert unknown["championship_view"]["title"] == "FINAL-WEEK VIEW" and "not verified" in unknown["championship_view"]["note"]
    assert "bracket" not in unknown["action_center"]["faab"]


def test_r1_view_rows_restate_the_shared_watchlist_and_hold_reason():
    from tests.test_waiver_roster_decision import thin_qb
    decision = thin_qb(final_week=WEEK + 1)
    push = build_playoff_push(decision=decision, league=playoff_league(WEEK - 1), users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026,
                              week=WEEK, schedule_rows=SCHEDULE, roster=[], candidates=[], roles={}, catalog={}, market={}, rankings={})
    view = push["championship_view"]
    watch = decision["watchlist"]
    view_monitor = [text for row in view["rows"] for text in row.get("monitor_items") or []]
    assert view_monitor and sorted(view_monitor) == sorted(entry["text"] for entry in watch["monitor"] if entry["position"] in ("QB", "RB", "WR", "TE", "K", "DEF"))
    plan = __import__("services.waiver_roster_decision", fromlist=["build_manager_plan"]).build_manager_plan(decision)
    assert sorted(plan["monitor_rows"]) == sorted(entry["text"] for entry in watch["monitor"])
    view_protect = [line for row in view["rows"] for line in row.get("protect_items") or [] if not line.startswith("Locked")]
    assert len(view_protect) == len([line for line in plan["protect"] if not line.startswith("Locked")])
    holds = 0
    for row in view["rows"]:
        summary = (decision.get("positions") or {}).get(row["position"]) or {}
        if summary.get("status") == "HOLD" and not any(move["position"] == row["position"] for move in decision["moves"]):
            holds += 1
            assert row["best"] == f"None — {str(summary['reason']).strip().rstrip('.')}."
    assert holds
    html = _render_push(push)
    assert 'data-label="Best supported upgrade"' in html and 'data-label="Monitor"' in html


def test_r1_insurance_is_trigger_first_everywhere_and_short_outside_the_plan():
    from tests.test_waiver_roster_decision import thin_qb
    decision = thin_qb(final_week=WEEK + 1)
    roster = [{"player_id": "qb", "player": "qb", "position": "QB", "team": "CIN", "is_starter": True, "lineup_slot": "QB", "lineup_index": 0}]
    push = build_playoff_push(decision=decision, league=playoff_league(WEEK - 1), users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026,
                              week=WEEK, schedule_rows=SCHEDULE, roster=roster, candidates=[], roles={}, catalog={}, market={}, rankings={})
    top = push["action_center"]["top"]["text"]
    assert top.startswith("ONLY IF qb is ruled out before ") and "optional insurance" not in top
    qb = next(row for row in push["championship_view"]["rows"] if row["position"] == "QB")
    assert qb["backup"].startswith("QB insurance (conditional; optional, PRELIMINARY)")


def test_r2_playoff_defense_card_lists_bench_releases_as_alternatives():
    # O-R1-6: more than one bench release on the PLAYOFF DEFENSE TO WATCH card is a choice of one, never cumulative.
    roster = [player("CIN", "DEF", "CIN", index=0), player("DAL", "DEF", "DAL", starter=False)]
    ranks = {"CIN": rank("DEF", 20), "PIT": rank("DEF", 2), "NO": rank("DEF", 30), "DAL": rank("DEF", 25)}
    rest = {"CIN": ros("DEF", 12), "PIT": ros("DEF", 6), "NO": ros("DEF", 3), "DAL": ros("DEF", 5)}
    decision = decide(roster, [candidate("PIT", "DEF", "PIT"), candidate("NO", "DEF", "NO")], slots=("DEF",), this_week=ranks, rest_of_season=rest)
    decision["drop_candidates"] = {"players": [
        {"player_id": "CIN", "player": "CIN", "position": "DEF", "state": "VERIFIED_DROP"},
        {"player_id": "wr-out", "player": "Out WR", "position": "WR", "state": "RELEASABLE"},
        {"player_id": "DAL", "player": "DAL", "position": "DEF", "state": "RELEASABLE"}]}
    push = build_playoff_push(decision=decision, league=LEAGUE, users=USERS, rosters=ROSTERS, matchups=MATCHUPS, bracket=BRACKET, season=2026, week=WEEK,
                              schedule_rows=SCHEDULE, roster=roster, candidates=[facts("PIT", "DEF", "PIT"), facts("NO", "DEF", "NO")], roles={}, catalog={},
                              market={}, rankings={"horizons": {"this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": ranks}}})
    watch = next(option for option in push["defense"]["options"] if option["option"] == "PLAYOFF DEFENSE TO WATCH")
    assert watch["safe_drop"] == "Bench release possible (alternatives — choose one, not cumulative): Out WR (WR), DAL (DEF)."


def test_r2_insurance_text_never_renders_an_empty_release_list():
    # Guardian N1: options exist but none is SAFE -> the no-release wording, never "ONE of  —".
    from services.waiver_playoff_push import _insurance_text
    item = {"state": "AVAILABLE_WITH_RELEASE", "trigger": "ONLY IF qb is ruled out before Sun: add QB2.", "label": "LATE-SWAP COVER",
            "candidates": [{"player": "QB2", "team": "DEN", "kickoff_text": "Sun 1:00 PM PST"}], "options_label": "alternatives — choose one, not cumulative",
            "options": [{"player": "WR9", "position": "WR", "safety": {"state": "UNSAFE"}}]}
    text = _insurance_text(item)
    assert "ONE of  —" not in text and "Release: no verified release available." in text
    item["options"].append({"player": "DEF9", "position": "DEF", "safety": {"state": "SAFE"}})
    assert "Release (only then): ONE of DEF9 (DEF) — alternatives — choose one, not cumulative." in _insurance_text(item)
