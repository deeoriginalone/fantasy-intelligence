"""my_team.position_recommendation.v1 (PRELIMINARY experimental QB/RB/WR/TE rule): fixture-only tests (no network, no database).

Lineup: QB Q1, WR1 W1 (KC vs BUF), WR2 W2 (DAL at PHI), FLEX F1 (RB), bench WR B1 (LAC vs DEN). W1 projects higher than B1; B1's recent
role and opponent are stronger, so the experimental rule prefers the lower-projected bench player 2–1.
"""
import copy
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from services import position_decision_comparison as rule  # noqa: E402
from services.lineup_decision_intelligence import build_lineup_decision, lineup_reconciliation_view, provider_projection_players  # noqa: E402
from test_lineup_projection_foundation import (FRESH_HEALTH, LEAGUE_SCORING, NOW, QB_LINE, RB_LINE, build_roster_game_locks,  # noqa: E402
                                               evidence as provider_evidence, game, league_settings_contract, roster_row)

TEAMS = ["ARI", "ATL", "BAL", "BUF", "CAR", "CHI", "CIN", "CLE", "DAL", "DEN", "DET", "GB", "HOU", "IND", "JAX", "KC", "LV", "LAC", "LAR", "MIA",
         "MIN", "NE", "NO", "NYG", "NYJ", "PHI", "PIT", "SF", "SEA", "TB", "TEN", "WAS"]
# Rank 1 = most WR points allowed. DEN 1, PHI 3, BUF 20.
WR_ORDER = ["DEN", "MIA", "PHI", "ARI", "ATL", "BAL", "CAR", "CHI", "CIN", "CLE", "DAL", "DET", "GB", "HOU", "IND", "JAX", "KC", "LV", "LAC", "BUF",
            "LAR", "MIN", "NE", "NO", "NYG", "NYJ", "PIT", "SF", "SEA", "TB", "TEN", "WAS"]
WR_LINE = {"receptions": 5.0, "recYds": 60.0, "recTds": 0.4, "rushYds": 0.0, "rushTds": 0.0, "fumblesLost": 0.1, "twoPt": 0.0, "passYds": 0.0,
           "passTds": 0.0, "passInts": 0.0, "fumbleRecoveryTds": 0.0}
FORBIDDEN_KEY_PARTS = ("score", "probability", "weight", "confidence", "percent")


def allowance_table(order=WR_ORDER, *, games=9, recent=None, drop=None):
    rows = {}
    for rank, team in enumerate(order):
        if team == drop:
            continue
        per_game = round(40.0 - rank, 2)
        rows[team] = {"games": games, "per_game": per_game, "points": per_game * games, "recent_games": 4, "recent_weeks": [6, 7, 8, 9],
                      "recent_per_game": (recent or {}).get(team, per_game)}
    return rows


def usage(*, target_share=0.20, touch_share=0.0, snap_share=0.80, weeks=range(1, 10), carries=0.0, overrides=None):
    games = []
    for week in weeks:
        row = {"week": week, "team": None, "opponent": None, "targets": 6.0, "carries": carries, "target_share": target_share, "touch_share": touch_share,
               "snap_share": snap_share, "fantasy_points_ppr": 12.0}
        row.update((overrides or {}).get(week, {}))
        games.append(row)
    return games


def player(games, *, identity="RESOLVED", state="AVAILABLE"):
    return {"identity": {"state": identity, "gsis_id": "00-X" if identity == "RESOLVED" else None, "method": "fixture", "blockers": [] if identity == "RESOLVED" else ["GSIS_IDENTITY_MISSING"]},
            "state": state, "blockers": [], "games": games}


def position_evidence(players=None, *, wr=None, state="AVAILABLE"):
    players = players if players is not None else {
        "W1": player(usage(target_share=0.18, snap_share=0.78)),
        "W2": player(usage(target_share=0.30, snap_share=0.95)),
        "B1": player(usage(target_share=0.26, snap_share=0.90, weeks=range(1, 10), overrides={week: {"target_share": 0.12, "snap_share": 0.55} for week in range(1, 6)})),
    }
    positions = {"WR": allowance_table() if wr is None else wr, "QB": allowance_table(), "RB": allowance_table(), "TE": allowance_table()}
    return {"evidence": {"state": state, "reason": None if state == "AVAILABLE" else "Stored usage rows were not read.", "through_week": 9, "players": players,
                         "allowed": {"state": state, "through_week": 9, "positions": positions}, "sources": {"label": "fixture"}}}


def lineup_inputs(*, extra=(), b1_status="Active", w1_status="Active", generated=None, b1_kickoff=None, w1_weekly=None, positions=None):
    rows = [roster_row("Q1", "QB", slot="QB", index=0, team="KC"), roster_row("W1", "WR", slot="WR", index=1, team="KC", status=w1_status),
            roster_row("W2", "WR", slot="WR", index=2, team="DAL"), roster_row("F1", "RB", slot="FLEX", index=3, team="DAL"),
            roster_row("B1", "WR", team="LAC", status=b1_status)]
    schedule = [game("KC", "BUF"), game("PHI", "DAL"), game("LAC", "DEN", **({"kickoff": b1_kickoff} if b1_kickoff else {}))]
    record = {"source_record_time": generated} if generated else {}
    projections = {
        "Q1": provider_evidence(sleeper_id="Q1", provider_position="QB", provider_team="KC", gsis_id="00-Q1", stat_line=dict(QB_LINE), **record),
        "W1": provider_evidence(sleeper_id="W1", provider_position="WR", provider_team="KC", gsis_id="00-W1", stat_line={**WR_LINE, "receptions": 7.0, "recYds": 90.0}, **record),
        "W2": provider_evidence(sleeper_id="W2", provider_position="WR", provider_team="DAL", gsis_id="00-W2", stat_line={**WR_LINE, "receptions": 8.0, "recYds": 100.0}, **record),
        "F1": provider_evidence(sleeper_id="F1", provider_position="RB", provider_team="DAL", gsis_id="00-F1", stat_line=dict(RB_LINE), **record),
        "B1": provider_evidence(sleeper_id="B1", provider_position="WR", provider_team="LAC", gsis_id="00-B1", stat_line=dict(WR_LINE), **record)}
    for item in extra:
        rows.append(roster_row(item["id"], item["position"], team=item["team"], status=item.get("status", "Active")))
        if item.get("game"):
            schedule.append(game(*item["game"]))
        projections[item["id"]] = provider_evidence(sleeper_id=item["id"], provider_position=item["position"], provider_team=item["team"], gsis_id=f"00-{item['id']}",
                                                    stat_line=dict(item.get("line") or WR_LINE), **record)
    if w1_weekly is not None:
        for row, value in zip(rows, w1_weekly):
            row["weekly_score"] = row["weekly_baseline"] = value
    locks = build_roster_game_locks(rows, schedule_rows=schedule, season=2026, week=10, now=NOW, max_age_seconds=86400)
    kwargs = dict(league_settings=league_settings_contract({"roster_positions": positions or ["QB", "WR", "WR", "FLEX", "BN"], "scoring_settings": LEAGUE_SCORING}),
                  team_health=FRESH_HEALTH, season=2026, week=10, game_locks=locks, scoring_settings=LEAGUE_SCORING, now=NOW,
                  provider_projections={"state": "AVAILABLE", "blockers": [], "players": projections})
    return rows, kwargs


def slot_of(lineup, label):
    return next(slot for slot in lineup["slots"] if slot["slot"] == label)


def fams(recommendation):
    return {family["key"]: family for family in recommendation["families"]}


def keys_of(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from keys_of(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_of(item)


def run(evidence=None, **kwargs):
    rows, inputs = lineup_inputs(**kwargs)
    return build_lineup_decision(rows, position_evidence=position_evidence() if evidence is None else evidence, **inputs)


# --- 1. key scenario -------------------------------------------------------------------------------------------------------------------

def test_lower_projected_bench_wr_is_preferred_two_to_one_via_opportunity_and_matchup():
    lineup = run()
    slot = slot_of(lineup, "WR1")
    rec = slot["position_recommendation"]
    families = fams(rec)
    assert slot["current"]["player_id"] == "W1" and slot["recommended"]["player_id"] == "B1"
    assert slot["recommended"]["projection"]["value"] < slot["current"]["projection"]["value"]  # the lower-projected player is preferred
    assert (rec["state"], rec["action"], rec["headline"]) == ("CHANGE", "START_ALTERNATIVE", "Start PB1")
    assert rec["votes"] == {"CURRENT": 1, "ALTERNATIVE": 2} and rec["families_compared"] == 3 and rec["applied"] is True
    assert (families["FORECAST"]["vote"], families["OPPORTUNITY"]["vote"], families["MATCHUP"]["vote"]) == ("CURRENT", "ALTERNATIVE", "ALTERNATIVE")
    assert families["MATCHUP"]["rank_gap"] == 19 and "raw Full PPR" not in rec["why"] and any("not league-scored" in item for item in rec["limitations"])
    opportunity = {row["metric"]: row for row in families["OPPORTUNITY"]["metrics"]}
    assert (opportunity["target_share"]["current"], opportunity["target_share"]["alternative"]) == (0.18, 0.26)
    assert (opportunity["snap_share"]["current"], opportunity["snap_share"]["alternative"]) == (0.78, 0.9)
    assert any("season 0.182 over 9 game(s), earlier 0.120 (up)" in item for item in families["OPPORTUNITY"]["details"])
    assert (slot["basis"], slot["status"], slot["status_label"]) == ("POSITION_EVIDENCE", "CHANGE", "Preliminary change (experimental position rule)")
    assert slot["decision_confidence"]["state"] == "PRELIMINARY" and "POSITION_EVIDENCE_DRIVEN" in slot["drivers"]
    assert [change.get("evidence_label") for change in lineup["changes"]] == ["(PRELIMINARY, experimental)"]
    assert "supported" not in lineup["summary"]["action"].lower() and "(PRELIMINARY, experimental)" in lineup["summary"]["action"]
    assert rec["thresholds"]["id"] == rule.THRESHOLD_ID and rule.THRESHOLD_ID in rec["threshold_text"]
    assert not [key for key in keys_of(rec) if any(part in key.lower() for part in FORBIDDEN_KEY_PARTS)]
    wr2 = slot_of(lineup, "WR2")["position_recommendation"]
    assert wr2["state"] == "KEEP" and slot_of(lineup, "WR2")["recommended"]["player_id"] == "W2"
    snapshots = {item["decision_subject"]: item["decision_output"] for item in lineup["forward_validation"]["snapshots"]}
    assert snapshots["sleeper:B1"]["position_recommendation"]["state"] == "CHANGE"
    assert snapshots["sleeper:B1"]["position_recommendation"]["threshold_id"] == rule.THRESHOLD_ID


def test_flex_slot_and_its_occupant_are_untouched_and_never_alternatives():
    rows, inputs = lineup_inputs(extra=[{"id": "R2", "position": "RB", "team": "NYG", "game": ("NYG", "WAS"), "line": RB_LINE}])
    baseline = build_lineup_decision(copy.deepcopy(rows), **inputs)
    lineup = build_lineup_decision(rows, position_evidence=position_evidence(), **inputs)
    flex, before = slot_of(lineup, "FLEX"), slot_of(baseline, "FLEX")
    assert [flex[key] for key in ("recommended", "basis", "status", "current")] == [before[key] for key in ("recommended", "basis", "status", "current")]
    assert "position_recommendation" not in flex
    evaluated = [row["player_id"] for slot in lineup["slots"] for row in (slot.get("position_recommendation") or {}).get("alternatives_evaluated") or []]
    assert "F1" not in evaluated and "R2" not in evaluated


def test_none_evidence_is_byte_identical_and_no_position_keys_appear():
    rows, inputs = lineup_inputs()
    baseline = build_lineup_decision(copy.deepcopy(rows), **inputs)
    assert build_lineup_decision(copy.deepcopy(rows), position_evidence=None, **inputs) == baseline
    assert "position_recommendation" not in str(baseline) and "POSITION_EVIDENCE" not in str(baseline)


# --- families sitting out --------------------------------------------------------------------------------------------------------------

def test_stale_projection_sits_out_and_the_two_observed_families_decide():
    stale = (NOW - timedelta(hours=72, seconds=1)).isoformat()
    rec = slot_of(run(generated=stale), "WR1")["position_recommendation"]
    forecast = fams(rec)["FORECAST"]
    assert forecast["inputs"]["projection"]["blocker"] == "PROJECTION_STALE" and forecast["vote"] is None
    assert rec["families_compared"] == 2 and rec["votes"] == {"CURRENT": 0, "ALTERNATIVE": 2} and rec["state"] == "CHANGE"


def test_missing_defense_coverage_makes_matchup_unavailable_and_one_one_is_a_close_call():
    lineup = run(position_evidence(wr=allowance_table(drop="NE")))
    slot = slot_of(lineup, "WR1")
    rec = slot["position_recommendation"]
    matchup = fams(rec)["MATCHUP"]
    assert matchup["state"] == "SAT_OUT" and "only 31 of 32 defenses" in matchup["reason"]
    assert rec["votes"] == {"CURRENT": 1, "ALTERNATIVE": 1} and rec["state"] == "CLOSE_CALL"
    assert (slot["basis"], slot["status"], slot["recommended"]["player_id"]) == ("POSITION_EVIDENCE", "STABLE", "W1")
    assert lineup["changes"] == []


def test_unresolved_identity_sits_out_opportunity_only():
    players = position_evidence()["evidence"]["players"]
    players["B1"] = player([], identity="UNRESOLVED", state="UNAVAILABLE")
    rec = slot_of(run(position_evidence(players)), "WR1")["position_recommendation"]
    opportunity = fams(rec)["OPPORTUNITY"]
    assert opportunity["state"] == "SAT_OUT" and "GSIS identity unresolved" in opportunity["reason"]
    assert fams(rec)["MATCHUP"]["vote"] == "ALTERNATIVE" and rec["state"] == "CLOSE_CALL"


def test_two_game_window_is_too_small_and_low_snap_game_is_kept_as_context():
    players = position_evidence()["evidence"]["players"]
    players["B1"] = player(usage(target_share=0.26, snap_share=0.90, weeks=[8, 9]))
    rec = slot_of(run(position_evidence(players)), "WR1")["position_recommendation"]
    assert fams(rec)["OPPORTUNITY"]["state"] == "SAT_OUT" and "only 2 game(s)" in fams(rec)["OPPORTUNITY"]["reason"]
    players["B1"] = player(usage(target_share=0.26, snap_share=0.90, overrides={9: {"snap_share": 0.30}}))
    family = fams(slot_of(run(position_evidence(players)), "WR1")["position_recommendation"])["OPPORTUNITY"]
    assert any("week(s) 9 below half his median snap share" in item and "kept in the average" in item for item in family["details"])
    assert next(row for row in family["metrics"] if row["metric"] == "snap_share")["alternative"] == 0.75


def test_unavailable_evidence_leaves_only_the_forecast_limited():
    lineup = run(position_evidence(state="UNAVAILABLE"))
    slot = slot_of(lineup, "WR1")
    assert slot["position_recommendation"]["state"] == "LIMITED" and slot["basis"] == "CURRENT_KEPT" and slot["recommended"]["player_id"] == "W1"


# --- gates -----------------------------------------------------------------------------------------------------------------------------

def test_doubtful_bench_player_is_gated_with_neutral_text():
    slot = slot_of(run(b1_status="Doubtful"), "WR1")
    rec = slot["position_recommendation"]
    assert rec["state"] == "BLOCKED" and rec["blocker"] == "ALTERNATIVE_DOUBTFUL" and slot["recommended"]["player_id"] == "W1"
    assert "Keep" not in rec["why"] and "Start" not in rec["why"] and slot["basis"] == "CURRENT_KEPT"


def test_questionable_bench_player_is_evaluated_with_evidence_against():
    rec = slot_of(run(b1_status="Questionable"), "WR1")["position_recommendation"]
    assert rec["state"] in {"CHANGE", "CLOSE_CALL", "KEEP"} and any("PB1 availability is uncertain" in item for item in rec["against"])


def test_out_bench_player_is_gated():
    rec = slot_of(run(b1_status="Out"), "WR1")["position_recommendation"]
    assert rec["state"] == "BLOCKED" and rec["alternatives_gated"][0]["blocker"] == "ALTERNATIVE_UNAVAILABLE"


def test_locked_bench_player_is_gated():
    rec = slot_of(run(b1_kickoff=NOW - timedelta(minutes=5)), "WR1")["position_recommendation"]
    assert rec["state"] == "BLOCKED" and rec["blocker"] == "GAME_LOCKED"


def test_supported_slot_is_never_overridden():
    lineup = run(w1_weekly=[20.0, 30.0, 18.0, 10.0, 5.0])
    slot = slot_of(lineup, "WR1")
    assert slot["basis"] != "POSITION_EVIDENCE" and slot["recommended"]["player_id"] == "W1"
    assert slot["position_recommendation"]["state"] == "NOT_APPLIED" and "does not override" in slot["position_recommendation"]["why"]


# --- group selection -------------------------------------------------------------------------------------------------------------------

def wr_view(pid, team, opponent, rank=None):
    consensus = {"state": "AVAILABLE", "ecr": rank, "label": f"WR {rank}"} if rank else {"state": "UNAVAILABLE"}
    return {"player": pid, "player_id": pid, "identity_state": "RESOLVED", "position": "WR", "nfl_team": team, "availability": "AVAILABLE",
            "health": {"label": "Active"}, "consensus_rank": consensus,
            "lock": {"state": "OPEN", "opponent": opponent, "kickoff_utc": "2026-11-15T20:00:00+00:00"},
            "projection": {"value": None, "value_range": None, "decision_eligible": False, "evidence_state": "DEGRADED", "blockers": [], "blocker": None}}


def test_two_qualifying_pairs_only_the_larger_margin_swaps_the_other_is_capped_to_a_close_call():
    # B beats A 3–0 (experts, opportunity, matchup) and C 2–1 (experts favor C): one swap only, at A's slot.
    players = {"A": player(usage(target_share=0.18, snap_share=0.70)), "C": player(usage(target_share=0.18, snap_share=0.70)),
               "B": player(usage(target_share=0.30, snap_share=0.90))}
    evidence = position_evidence(players)["evidence"]
    starters = [{"index": 1, "slot": "WR1", "view": wr_view("A", "KC", "BUF", rank=40)}, {"index": 2, "slot": "WR2", "view": wr_view("C", "KC", "BUF", rank=5)}]
    result = rule.recommend_position_group("WR", starters, [wr_view("B", "LAC", "DEN", rank=20)], evidence=evidence, season=2026, week=10, now=NOW,
                                           roster_player_ids=["A", "B", "C"])
    assert result[1]["state"] == "CHANGE" and result[1]["votes"] == {"CURRENT": 0, "ALTERNATIVE": 3}
    assert result[2]["state"] == "CLOSE_CALL" and result[2]["votes"] == {"CURRENT": 1, "ALTERNATIVE": 2}
    assert result[2]["recommended"]["player_id"] == "C" and "at most one experimental swap is made per position group" in result[2]["why"]
    assert result[1]["selection"]["state"] == "LARGEST_MARGIN" and result[1]["selection"]["chosen"] == {"slot": "WR1", "player": "B", "player_id": "B"}


def test_group_tie_keeps_both_starters_as_close_calls():
    def view(pid, team, opponent, value):
        return {"player": pid, "player_id": pid, "identity_state": "RESOLVED", "position": "WR", "nfl_team": team, "availability": "AVAILABLE",
                "health": {"label": "Active"}, "consensus_rank": {"state": "UNAVAILABLE"},
                "lock": {"state": "OPEN", "opponent": opponent, "kickoff_utc": "2026-11-15T20:00:00+00:00"},
                "projection": {"value": None, "value_range": None, "decision_eligible": False, "evidence_state": "DEGRADED", "blockers": [], "blocker": None}}
    players = {"A": player(usage(target_share=0.18, snap_share=0.70)), "C": player(usage(target_share=0.18, snap_share=0.70)),
               "B": player(usage(target_share=0.30, snap_share=0.90))}
    evidence = position_evidence(players)["evidence"]
    starters = [{"index": 1, "slot": "WR1", "view": view("A", "KC", "BUF", 10)}, {"index": 2, "slot": "WR2", "view": view("C", "KC", "BUF", 10)}]
    result = rule.recommend_position_group("WR", starters, [view("B", "LAC", "DEN", 8)], evidence=evidence, season=2026, week=10, now=NOW,
                                           roster_player_ids=["A", "B", "C"])
    assert [result[index]["state"] for index in (1, 2)] == ["CLOSE_CALL", "CLOSE_CALL"]
    assert result[1]["selection"]["state"] == "TIED" and "a tie never changes the lineup" in result[1]["why"]
    one = rule.recommend_position_group("WR", starters[:1], [view("B", "LAC", "DEN", 8)], evidence=evidence, season=2026, week=10, now=NOW,
                                        roster_player_ids=["A", "B", "C"])
    assert one[1]["state"] == "CHANGE" and one[1]["selection"]["state"] == "LARGEST_MARGIN"


def test_unique_largest_margin_wins_and_the_other_pair_is_a_close_call():
    def view(pid, team, opponent):
        return {"player": pid, "player_id": pid, "identity_state": "RESOLVED", "position": "WR", "nfl_team": team, "availability": "AVAILABLE",
                "health": {"label": "Active"}, "consensus_rank": {"state": "UNAVAILABLE"},
                "lock": {"state": "OPEN", "opponent": opponent, "kickoff_utc": "2026-11-15T20:00:00+00:00"},
                "projection": {"value": None, "value_range": None, "decision_eligible": False, "evidence_state": "DEGRADED", "blockers": [], "blocker": None}}
    players = {"A": player(usage(target_share=0.18, snap_share=0.70)), "C": player(usage(target_share=0.18, snap_share=0.70)),
               "B": player(usage(target_share=0.30, snap_share=0.90))}
    evidence = position_evidence(players)["evidence"]
    starters = [{"index": 1, "slot": "WR1", "view": view("A", "KC", "BUF")}, {"index": 2, "slot": "WR2", "view": view("C", "KC", "PHI")}]
    result = rule.recommend_position_group("WR", starters, [view("B", "LAC", "DEN")], evidence=evidence, season=2026, week=10, now=NOW, roster_player_ids=None)
    # vs A: opportunity + matchup (DEN 1 vs BUF 20) = 2–0; vs C: opportunity only (DEN 1 vs PHI 3) = 1–0 close call by the rule itself.
    assert result[1]["state"] == "CHANGE" and result[2]["state"] == "CLOSE_CALL"
    assert result[1]["selection"]["chosen"]["slot"] == "WR1"


# --- QB, splits ------------------------------------------------------------------------------------------------------------------------

def test_qb_is_even_unless_snap_gap_meets_the_margin_and_carries_are_context():
    players = {"Q1": player(usage(snap_share=0.99, carries=3.0)), "Q2": player(usage(snap_share=0.97, carries=6.0))}
    rows, inputs = lineup_inputs(extra=[{"id": "Q2", "position": "QB", "team": "LAC", "line": QB_LINE}])
    lineup = build_lineup_decision(rows, position_evidence=position_evidence(players), **inputs)
    family = fams(slot_of(lineup, "QB")["position_recommendation"])["OPPORTUNITY"]
    assert family["state"] == "NO_ORDER" and any("carries: 6.00 per game" in item and "context only" in item for item in family["details"])


def test_opposite_metric_leads_split_and_recent_allowance_can_split_matchup():
    players = position_evidence()["evidence"]["players"]
    players["B1"] = player(usage(target_share=0.30, snap_share=0.60))
    wr = allowance_table(recent={"DEN": 20.0, "BUF": 30.0})
    rec = slot_of(run(position_evidence(players, wr=wr)), "WR1")["position_recommendation"]
    assert fams(rec)["OPPORTUNITY"]["state"] == "SPLIT" and fams(rec)["MATCHUP"]["state"] == "SPLIT"
    assert rec["state"] == "KEEP" and rec["votes"] == {"CURRENT": 1, "ALTERNATIVE": 0}


# --- fail closed, projection coverage, reader ------------------------------------------------------------------------------------------

def test_evaluation_error_is_logged_and_fails_closed(monkeypatch, caplog):
    import services.lineup_decision_intelligence as engine
    rows, inputs = lineup_inputs()
    baseline = build_lineup_decision(copy.deepcopy(rows), **inputs)
    monkeypatch.setattr(engine.position_rule, "recommend_position_group", lambda *a, **k: 1 / 0)
    lineup = build_lineup_decision(rows, position_evidence=position_evidence(), **inputs)
    slot = slot_of(lineup, "WR1")
    assert slot["position_recommendation"]["state"] == "UNAVAILABLE" and slot["recommended"] == slot_of(baseline, "WR1")["recommended"]
    assert "Experimental WR recommendation could not be evaluated" in caplog.text


def test_compared_players_get_a_projection_request():
    rows, inputs = lineup_inputs()
    lineup = build_lineup_decision(rows, position_evidence=position_evidence(), **inputs)
    requested = {row["source_player_id"] for row in provider_projection_players(lineup, rows)}
    assert {"W1", "W2", "B1"} <= requested


class FakeCursor:
    def __init__(self, rows):
        self.rows, self.statements = rows, []

    def execute(self, sql, params):
        self.statements.append(sql)

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConnection:
    def __init__(self, rows):
        self.cursor_obj = FakeCursor(rows)

    def cursor(self):
        return self.cursor_obj


def test_reader_is_select_only_merges_fresh_snaps_and_requires_the_last_completed_week():
    rows = [("WR", team, week, 20.0, 3, None, None) for team in TEAMS for week in range(1, 16)]
    rows.append(("WR", "LA", 15, 5.0, 1, None, None))  # alias merges into LAR
    usage_calls = []

    def read_usage(connection, *, player_id, season, week_start, week_end, now):
        usage_calls.append((player_id, week_start, week_end))
        return {"state": "AVAILABLE", "blockers": [], "rows": [{"week": 14, "target_share": 0.2, "touch_share": 0.0, "carries": 0, "targets": 5},
                                                               {"week": 15, "target_share": 0.25, "touch_share": 0.0, "carries": 0, "targets": 6}]}

    def read_snaps(connection, *, player_ids, season, now):
        return {"rows": [{"player_id": "00-A", "week": 14, "snap_share": 0.8, "freshness_state": "FRESH", "provenance_blockers": [], "publication_state": "PUBLISHED"},
                         {"player_id": "00-A", "week": 15, "snap_share": 0.9, "freshness_state": "STALE", "provenance_blockers": [], "publication_state": "PUBLISHED"}]}

    subjects = {"10": {"gsis_id": "00-A", "identity_state": "RESOLVED", "method": "dynastyprocess_gsis_id"},
                "11": {"gsis_id": None, "identity_state": "UNRESOLVED", "blockers": ["GSIS_IDENTITY_MISSING"]}}
    connection = FakeConnection(rows)
    result = rule.read_position_evidence(connection, season=2026, week=16, subjects=subjects, read_usage=read_usage, read_snaps=read_snaps)
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in connection.cursor_obj.statements)
    assert result["state"] == "AVAILABLE" and result["through_week"] == 15 and usage_calls == [("00-A", 1, 15)]
    assert [game["snap_share"] for game in result["players"]["10"]["games"]] == [0.8, None]
    assert result["players"]["11"]["games"] == [] and result["players"]["11"]["identity"]["state"] == "UNRESOLVED"
    table = result["allowed"]["positions"]["WR"]
    assert len(table) == 32 and table["LAR"]["games"] == 15 and table["LAR"]["recent_per_game"] == pytest.approx((20 * 3 + 25) / 4)
    stale = rule.read_position_evidence(FakeConnection([row for row in rows if row[2] < 15]), season=2026, week=16, subjects=subjects,
                                        read_usage=read_usage, read_snaps=read_snaps)
    assert stale["state"] == "UNAVAILABLE" and "not the last completed week 15" in stale["reason"]


# --- template --------------------------------------------------------------------------------------------------------------------------

def render(lineup):
    from test_ux5_lineup_route_contract import render_team_page
    return render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup))


def test_template_renders_change_card():
    html = render(run())
    assert 'class="position-recommendation pos-rec-change"' in html and "WR recommendation (PRELIMINARY, experimental rule):</strong> Start PB1" in html
    assert rule.THRESHOLD_ID in html and "of 3 families compared" in html and "Evidence families, magnitudes, sample sizes and thresholds" in html


def test_template_renders_keep_card_and_excludes_it_from_closest_supported_calls():
    html = render(run())
    assert 'pos-rec-keep' in html and "Keep PW2" in html
    closest = html.split("Closest supported calls")[1].split("</section>")[0] if "Closest supported calls" in html else ""
    assert "PW2" not in closest


def test_template_renders_close_call_card():
    html = render(run(position_evidence(wr=allowance_table(drop="NE"))))
    assert 'pos-rec-close-call' in html and "close call" in html


@pytest.mark.parametrize("status", ["Doubtful", "Questionable"])
def test_uncertain_starter_is_still_evaluated_with_his_status_as_evidence_against(status):
    slot = slot_of(run(w1_status=status), "WR1")
    rec = slot["position_recommendation"]
    assert rec["state"] == "CHANGE" and any(f"PW1 availability is uncertain ({status})" in item for item in rec["against"])


def test_out_starter_is_left_to_the_engine_replacement():
    slot = slot_of(run(w1_status="Out"), "WR1")
    assert (slot["status"], slot["basis"]) == ("REPLACEMENT_REQUIRED", "ONLY_ELIGIBLE_OPTION")
    assert slot["position_recommendation"]["state"] == "NOT_APPLIED" and "position-recommendation" not in render(run(w1_status="Out")).split("WR1")[1].split("</article>")[0]


CONFIRM = "(PRELIMINARY, experimental) — confirm PB1 is active before kickoff"


def test_questionable_alternative_may_win_a_change_with_confirm_text_and_a_recheck_trigger():
    lineup = run(b1_status="Questionable")
    slot = slot_of(lineup, "WR1")
    assert slot["status"] == "CHANGE" and slot["recommended"]["player_id"] == "B1"
    assert lineup["summary"]["action"].endswith(CONFIRM) and [change["evidence_label"] for change in lineup["changes"]] == [CONFIRM]
    trigger = slot["what_could_change"][0]
    assert trigger["code"] == "POSITION_RULE_GAME_STATUS" and trigger["reevaluation_required"] is True
    assert "downgraded to Out or Doubtful" in trigger["decision_impact"] and "re-evaluated" in trigger["decision_impact"]
    assert not [item for item in slot["what_could_change"] if item["code"] == "OFFICIAL_GAME_STATUS" and item["player"] == "PB1"]
    assert any("PB1 availability is uncertain (Questionable)" in item for item in slot["position_recommendation"]["against"])
    html = render(lineup)
    recheck = html.split("Decisions to re-check before kickoff")[1].split("</section>")[0]
    assert "Game status for PB1 (Questionable)" in recheck and "confirm PB1 is active before kickoff" in html


def test_healthy_alternative_change_has_no_confirm_text():
    lineup = run()
    assert "confirm" not in lineup["summary"]["action"] and [change["evidence_label"] for change in lineup["changes"]] == ["(PRELIMINARY, experimental)"]
    assert not [item for item in slot_of(lineup, "WR1")["what_could_change"] if item["code"] == "POSITION_RULE_GAME_STATUS"]
    assert "is active before kickoff" not in render(lineup)


def test_player_evidence_panel_clarifies_a_missing_authoritative_matchup_when_the_rule_used_the_derived_one():
    lineup = run()
    starters = [{"player": "PB1", "position": "WR", "source_player_id": "B1", "evidence_gaps": ["MATCHUP_EVIDENCE_UNAVAILABLE"]},
                {"player": "PQ1", "position": "QB", "source_player_id": "Q1", "evidence_gaps": ["MATCHUP_EVIDENCE_UNAVAILABLE"]}]
    from test_ux5_lineup_route_contract import render_team_page
    panel = render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup), starters=starters)
    panel = panel.split('id="player-evidence-diagnostics"')[1].split("</details>")[0]
    assert "PB1 &middot; MATCHUP_EVIDENCE_UNAVAILABLE <span class=\"derived-matchup-note\">(authoritative matchup unavailable; the experimental position rule used a derived raw Full-PPR opponent allowance" in panel
    assert panel.count("derived-matchup-note") == 1  # Q1 has no position card with a compared matchup
    no_matchup = run(position_evidence(wr=allowance_table(drop="NE")))
    plain = render_team_page(lineup_decision=no_matchup, lineup_reconciliation=lineup_reconciliation_view(no_matchup), starters=starters)
    assert "derived-matchup-note" not in plain


# --- Repository Guardian fixes ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("flag", ["sleeper_taxi", "sleeper_reserve"])
def test_taxi_or_reserve_bench_player_is_gated_and_never_compared(flag):
    rows, inputs = lineup_inputs()
    rows[4][flag] = True  # B1 sits in a taxi or IR slot
    lineup = build_lineup_decision(rows, position_evidence=position_evidence(), **inputs)
    slot = slot_of(lineup, "WR1")
    rec = slot["position_recommendation"]
    assert slot["recommended"]["player_id"] == "W1" and not lineup["changes"] and rec["state"] != "CHANGE"
    assert [row["blocker"] for row in rec["alternatives_gated"]] == ["ALTERNATIVE_NOT_ACTIVE_ROSTER"] and not rec["alternatives_evaluated"]
    assert "taxi or IR slot" in rec["alternatives_gated"][0]["reason"] and "Keep" not in rec["why"] and "Start" not in rec["why"]
    bench = {row["player_id"]: row for row in lineup["players"]}
    assert bench["B1"]["availability"] == "UNAVAILABLE" and bench["B1"]["availability_reason"] == "NOT_ACTIVE_ROSTER"


@pytest.mark.parametrize("flag", ["sleeper_taxi", "sleeper_reserve"])
def test_engine_never_starts_a_taxi_or_reserve_bench_player_on_supported_value(flag):
    weekly = [20.0, 10.0, 18.0, 10.0, 30.0]  # Q1, W1, W2, F1, B1: B1 has the best supported weekly value
    rows, inputs = lineup_inputs(w1_weekly=weekly)
    baseline = build_lineup_decision(copy.deepcopy(rows), **inputs)
    assert any(slot["recommended"]["player_id"] == "B1" and slot["basis"] == "SUPPORTED_VALUE" for slot in baseline["slots"])
    rows[4][flag] = True
    lineup = build_lineup_decision(rows, **inputs)
    assert all(slot["recommended"] is None or slot["recommended"]["player_id"] != "B1" for slot in lineup["slots"])
    assert slot_of(lineup, "WR1")["recommended"]["player_id"] == "W1" and not lineup["changes"]


def test_a_taxi_flag_on_a_current_starter_keeps_existing_behavior():
    rows, inputs = lineup_inputs()
    baseline = build_lineup_decision(copy.deepcopy(rows), **inputs)
    rows[1]["sleeper_taxi"] = True  # W1 is a current starter: never silently dropped
    lineup = build_lineup_decision(rows, **inputs)
    assert lineup["recommended_lineup"] == baseline["recommended_lineup"] and lineup["changes"] == baseline["changes"]


def test_taxi_or_reserve_bench_defense_is_gated_by_the_shared_defense_gate():
    from test_defense_decision_comparison import def_slot, real_inputs
    rows, kwargs, defense, _, _ = real_inputs()
    assert def_slot(build_lineup_decision(copy.deepcopy(rows), defense_evidence=defense, **kwargs))["defense_recommendation"]["state"] == "CHANGE"
    rows[2]["sleeper_reserve"] = True  # Chargers DEF on IR/reserve
    recommendation = def_slot(build_lineup_decision(rows, defense_evidence=defense, **kwargs))["defense_recommendation"]
    assert recommendation["state"] == "BLOCKED" and recommendation["blocker"] == "ALTERNATIVE_NOT_ACTIVE_ROSTER"


def test_stale_window_sits_out_when_the_player_missed_his_teams_recent_games():
    stale = rule._profile(player(usage(weeks=range(1, 6))), "WR", 10)
    assert stale["state"] == "SAT_OUT" and stale["missed_weeks"] == [6, 7, 8, 9, 10] and "latest game played was week 5" in stale["reason"]
    assert rule._profile(player(usage(weeks=range(1, 10))), "WR", 10)["state"] == "AVAILABLE"  # missed only week 10
    assert rule._profile(player(usage(weeks=range(1, 9))), "WR", 10, team_weeks=[*range(1, 9), 10])["state"] == "AVAILABLE"  # week 9 was his bye
    assert rule._profile(player(usage(weeks=range(1, 9))), "WR", 10)["state"] == "SAT_OUT"  # bye unknown: fail closed
    evidence = position_evidence()
    evidence["evidence"]["players"]["B1"] = player(usage(target_share=0.26, snap_share=0.90, weeks=range(1, 6)))
    rec = slot_of(run(evidence), "WR1")["position_recommendation"]
    opportunity = fams(rec)["OPPORTUNITY"]
    assert opportunity["state"] == "SAT_OUT" and opportunity["vote"] is None and "week(s) 6, 7, 8, 9" in opportunity["reason"]
    assert rec["state"] != "CHANGE"


def test_matchup_recent_split_gap_is_a_named_threshold():
    assert rule.MATCHUP_RECENT_SPLIT_GAP == 0.0 and rule.THRESHOLDS["matchup_recent_split_gap"] == 0.0
    assert rule.THRESHOLDS["max_missed_team_games"] == rule.MAX_MISSED_TEAM_GAMES == 1


def _route_lineup(monkeypatch, *, read=None, attach=None, opportunity=None):
    import owner_operations
    import test_ux2_team_route_matrix as route
    app = route.make_app(monkeypatch, route.health_payload())
    captured = {}
    original = owner_operations.render_template

    def render_capture(template, **payload):
        captured.update(payload)
        return original(template, **payload)
    monkeypatch.setattr(owner_operations, "render_template", render_capture)
    if read is not None:
        app.config["TEAM_POSITION_EVIDENCE_READ_ENABLED"] = True
        monkeypatch.setattr(owner_operations, "read_position_evidence", read)
    if attach is not None:
        monkeypatch.setattr(owner_operations, "attach_waiver_opportunity_identity", attach)
    if opportunity is not None:
        original_changes = owner_operations.build_team_opportunity_changes
        monkeypatch.setattr(owner_operations, "build_team_opportunity_changes", lambda *args, **kwargs: opportunity(original_changes(*args, **kwargs)))
    response = app.test_client().get("/team")
    return response, captured.get("lineup_decision")


def test_route_position_read_failure_is_logged_and_leaves_the_lineup_unchanged(monkeypatch, caplog):
    _, baseline = _route_lineup(monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic read failure")
    response, lineup = _route_lineup(monkeypatch, read=boom)
    assert response.status_code == 200 and "Stored player usage could not be read" in caplog.text
    assert lineup["recommended_lineup"] == baseline["recommended_lineup"] and lineup["changes"] == baseline["changes"]
    recommendations = [slot["position_recommendation"] for slot in lineup["slots"] if slot.get("position_recommendation")]
    assert all(item["state"] != "CHANGE" for item in recommendations)
    for item in recommendations:
        for family in item.get("families") or []:
            if family["key"] in {"OPPORTUNITY", "MATCHUP"}:
                assert not family["available"]


def test_identity_fallback_failure_keeps_crosswalk_resolved_players(monkeypatch, caplog):
    seen = {}

    def capture(connection, *, subjects, **kwargs):
        seen.update(subjects)
        return {"state": "UNAVAILABLE", "reason": "fixture", "players": {}, "allowed": {"state": "UNAVAILABLE"}}

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic identity failure")

    def with_one_resolved(changes):
        changes = dict(changes or {})
        changes["players"] = [{"source_player_id": "sleeper-0", "opportunity_player_id": "00-0000001"}]
        return changes
    response, _ = _route_lineup(monkeypatch, read=capture, attach=boom, opportunity=with_one_resolved)
    assert response.status_code == 200 and "Pending My Team identities could not be resolved" in caplog.text
    assert seen["sleeper-0"] == {"gsis_id": "00-0000001", "identity_state": "RESOLVED", "method": "sleeper_crosswalk", "blockers": []}
    assert seen and all(item["identity_state"] == "UNRESOLVED" for player_id, item in seen.items() if player_id != "sleeper-0")


def test_review_headline_skips_slots_the_experimental_rules_decided():
    from services.lineup_decision_intelligence import _review_decisions
    lean = {"state": "CLOSE_CALL", "preferred": "ALTERNATIVE"}
    decisions = [{"slot": "RB2", "basis": "POSITION_EVIDENCE", "projection_comparison": lean},
                 {"slot": "DEF", "basis": "DEFENSE_EVIDENCE", "projection_comparison": lean},
                 {"slot": "WR2", "basis": "CURRENT_KEPT", "projection_comparison": lean}]
    assert [decision["slot"] for decision in _review_decisions(decisions)] == ["WR2"]
    # Rule-decided close call: B1 projects higher (forecast votes B1), W1 has the bigger role (opportunity votes W1), no matchup table -> W1 kept.
    rows, inputs = lineup_inputs()
    inputs["provider_projections"]["players"]["B1"] = provider_evidence(sleeper_id="B1", provider_position="WR", provider_team="LAC", gsis_id="00-B1",
                                                                        stat_line={**WR_LINE, "receptions": 10.0, "recYds": 140.0})
    evidence = position_evidence(wr=allowance_table(drop="NE"))
    evidence["evidence"]["players"]["B1"] = player(usage(target_share=0.10, snap_share=0.50))
    lineup = build_lineup_decision(rows, position_evidence=evidence, **inputs)
    wr1 = slot_of(lineup, "WR1")
    assert (wr1["basis"], wr1["position_recommendation"]["state"], wr1["recommended"]["player_id"]) == ("POSITION_EVIDENCE", "CLOSE_CALL", "W1")
    assert wr1["projection_comparison"]["preferred"] == "ALTERNATIVE"  # would have been listed for review before the fix
    reviewed = [decision["slot"] for decision in _review_decisions(lineup["slots"])]
    assert "WR1" not in reviewed and "FLEX" in reviewed and lineup["summary"]["review_count"] == len(reviewed)  # non-rule slot still listed
    baseline = build_lineup_decision(copy.deepcopy(rows), **inputs)  # no evidence: the engine's own review listing is unchanged
    listed = [decision["slot"] for decision in _review_decisions(baseline["slots"])]
    assert listed == ["WR1", "WR2", "FLEX"]
    assert reviewed == [label for label in listed if slot_of(lineup, label)["basis"] not in {"POSITION_EVIDENCE", "DEFENSE_EVIDENCE"}]


def test_missed_team_games_boundary_and_missing_team_weeks_fail_closed():
    limit = rule.MAX_MISSED_TEAM_GAMES
    assert limit == 1
    # exactly the limit missed (latest game week 9, through week 10) -> evaluated; one more -> sits out
    assert rule._profile(player(usage(weeks=range(1, 10))), "WR", 10, team_weeks=list(range(1, 11)))["state"] == "AVAILABLE"
    over = rule._profile(player(usage(weeks=range(1, 9))), "WR", 10, team_weeks=list(range(1, 11)))
    assert over["state"] == "SAT_OUT" and over["missed_weeks"] == [9, 10]
    # missing team game weeks (no table, or the player's team absent from it): every week counts, so a bye cannot excuse a gap
    assert rule._profile(player(usage(weeks=range(1, 9))), "WR", 10, team_weeks=None)["missed_weeks"] == [9, 10]
    evidence = position_evidence()
    evidence["evidence"]["players"]["B1"] = player(usage(target_share=0.26, snap_share=0.90, weeks=range(1, 8)))
    evidence["evidence"]["allowed"]["team_weeks"] = {"KC": list(range(1, 10))}  # LAC (B1's team) absent
    opportunity = fams(slot_of(run(evidence), "WR1")["position_recommendation"])["OPPORTUNITY"]
    assert opportunity["state"] == "SAT_OUT" and "week(s) 8, 9" in opportunity["reason"]
    evidence["evidence"]["allowed"]["team_weeks"] = {"KC": list(range(1, 10)), "LAC": [1, 2, 3, 4, 5, 6, 7, 9]}  # LAC bye week 8
    assert fams(slot_of(run(evidence), "WR1")["position_recommendation"])["OPPORTUNITY"]["state"] != "SAT_OUT"
