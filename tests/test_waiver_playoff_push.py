"""Focused tests for the playoff push restatement (services/waiver_playoff_push.py, waiver.playoff_push.v1)."""
import copy
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from services.team_codes import CANONICAL_TEAMS
from services.team_defense_evidence import POINTS_ALLOWED_MISSING, STAT_FIELDS
from services.waiver_playoff_push import ACTION_STATES, DEFENSE_STATS_MISSING, build_playoff_push, push_candidate_facts, waiver_deadline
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
        ("KEEP CIN", "MONITOR"), ("REPLACE CIN FOR WEEK 11", "NO RECOMMENDATION"), ("ADD A PLAYOFF DEFENSE", "PRELIMINARY RECOMMENDATION"),
        ("HOLD TWO DEFENSES", "NO RECOMMENDATION")]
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
    assert push["now"] == "Priority Move #1: ADD PIT · DROP CIN. Details are in the Waiver Plan below."
    assert df["current"]["week_ecr"] == 20.0 and (df["board"][0]["player"], df["board"][0]["week_ecr"], df["board"][0]["priority_move"]) == ("PIT", 2.0, 1)
    # Fresh ranks restore the authoritative path: the decision's move is the one RECOMMENDATION and no preliminary claim survives.
    center = push["action_center"]
    assert (center["transition"], center["top"]["action"], center["top"]["text"]) == ("RANKINGS_AVAILABLE", "RECOMMENDATION", push["now"])
    assert [(option["option"], option["action"]) for option in df["options"][:3]] == [
        ("KEEP CIN", "NO RECOMMENDATION"), ("REPLACE CIN FOR WEEK 11", "RECOMMENDATION"), ("ADD A PLAYOFF DEFENSE", "NO RECOMMENDATION")]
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


def test_candidate_facts_use_the_verified_catalog_team_and_sleeper_depth_listing():
    row = push_candidate_facts({"player_id": 7, "player": "Back", "position": "rb", "nfl_team": "JAC", "identity_resolution": {"catalog_team": "NYG"},
                                "evidence_context": {"health_state": "HEALTHY"}, "sleeper_depth_chart_position": "RB", "sleeper_depth_chart_order": 2})
    assert row == {"player_id": "7", "player": "Back", "position": "RB", "team": "NYG", "health_state": "HEALTHY", "depth_chart_position": "RB", "depth_chart_order": 2}


def test_the_pre_waiver_action_center_renders_every_section_and_state_without_a_bid():
    _, push = rollover_push()
    template = Environment(loader=FileSystemLoader(Path(__file__).resolve().parents[1] / "templates")).get_template("_waiver_playoff_push.html")
    html = template.render(waiver_playoff_push=push)
    for text in ("PRE-WAIVER ACTION CENTER", "PLAYOFF PUSH: WEEK 11", "Final regular-season week", "1</span>CURRENT OBJECTIVE", "2</span>WAIVER DEADLINE",
                 "DEADLINE NOT VERIFIED — CHECK SLEEPER", "3</span>TOP PRIORITY", "4</span>RUNNING BACK OPTIONS", "5</span>DEFENSE OPTIONS",
                 "6</span>SAFE DROP STATUS", "7</span>FAAB CONTEXT", "8</span>WHAT CHANGES WHEN RANKINGS ARRIVE?", "9</span>DATA LIMITATIONS",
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

    def defense(roster, this_week=week, **kwargs):
        decision = decide(roster, [candidate("PIT", "DEF", "PIT")], slots=("DEF",), this_week=this_week, rest_of_season=rest, **kwargs)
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
        ("KEEP CIN", "NO RECOMMENDATION"), ("REPLACE CIN FOR WEEK 11", "RECOMMENDATION"), ("ADD A PLAYOFF DEFENSE", "NO RECOMMENDATION"),
        ("HOLD TWO DEFENSES", "NO RECOMMENDATION")]
    keep, replace, hold = df["options"][0], df["options"][1], df["options"][3]
    assert keep["summary"] == "CIN stays on your roster: Priority Move #1 adds PIT by releasing DAL to take your DEF slot in Week 11."
    assert (replace["summary"], replace["roster_cost"], replace["safe_drop"]) == (
        "Week 11: Priority Move #1 adds PIT by releasing DAL to take your DEF slot; CIN stays on your roster. Current-week DEF consensus rank 2.0 vs "
        "20.0 (lower is better).", "Releases DAL.", "Verified by Priority Move #1.")
    assert (hold["roster_cost"], hold["safe_drop"], df["safe_drop"]) == ("Releases DAL.", "Verified by Priority Move #1.", "Verified by Priority Move #1, which releases DAL.")
    assert "Releases CIN" not in json.dumps(df["options"]) and df["next_action"] == {
        "action": "RECOMMENDATION", "text": "Priority Move #1: ADD PIT · DROP DAL. Its details are in the Waiver Plan below."}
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
