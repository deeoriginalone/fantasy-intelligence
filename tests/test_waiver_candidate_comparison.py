"""waiver.candidate_comparison.provisional.v1: the PRELIMINARY near-tie lean between two same-position waiver candidates."""
import pytest

from services.team_codes import CANONICAL_TEAMS
from services.waiver_candidate_comparison import CONTRACT_ID, LABEL
from services.waiver_roster_decision import build_manager_plan
from tests.test_waiver_roster_decision import WEEK, candidate, decide, player, rank, ros

TEAMS = sorted(CANONICAL_TEAMS)
HILL_TEAM, SAMPSON_TEAM = "BAL", "CLE"


def opponent(team, byes=()):
    """The opponent week_evidence() schedules for a team (playing teams are paired in sorted order)."""
    playing = [code for code in TEAMS if code not in byes]
    pairs = dict(zip(playing[0::2], playing[1::2]))
    pairs.update({away: home for home, away in list(pairs.items())})
    return pairs[team]


def games(touch, snap, weeks=(WEEK - 4, WEEK - 3, WEEK - 2, WEEK - 1), team=None):
    return [{"week": week, "team": team, "touch_share": touch, "target_share": touch, "snap_share": snap} for week in weeks]


def allowed(best_for=None, worst_for=None, *, games_each=10, teams=TEAMS):
    """Points allowed to RBs by all 32 defenses: best_for's opponent allows the most, worst_for's the fewest; the rest are in between."""
    order = [team for team in teams if team not in (best_for, worst_for)]
    ordered = ([best_for] if best_for else []) + order + ([worst_for] if worst_for else [])
    table = {team: {"per_game": 40.0 - index, "games": games_each} for index, team in enumerate(ordered)}
    return {"state": "AVAILABLE", "through_week": WEEK - 1, "positions": {"RB": table, "WR": table}}


def evidence(hill=None, sampson=None, *, allowed_table=None, identity=("RESOLVED", "RESOLVED"), state="AVAILABLE"):
    def entry(gsis, rows, identity_state):
        return {"identity": {"state": identity_state, "gsis_id": gsis if identity_state == "RESOLVED" else None, "blockers": [] if identity_state == "RESOLVED" else ["GSIS_IDENTITY_MISSING"]},
                "state": "AVAILABLE" if rows else "UNAVAILABLE", "games": rows or []}
    return {"state": state, "through_week": WEEK - 1,
            "players": {"rb-hill": entry("00-hill", hill if hill is not None else games(0.30, 0.40, team=HILL_TEAM), identity[0]),
                        "rb-sampson": entry("00-sampson", sampson if sampson is not None else games(0.42, 0.58, team=SAMPSON_TEAM), identity[1])},
            "allowed": allowed_table if allowed_table is not None else allowed(opponent(SAMPSON_TEAM), opponent(HILL_TEAM))}


HILL = rank("RB", 33.7, expert_best_rank=27, expert_worst_rank=41)
SAMPSON = rank("RB", 34.7, expert_best_rank=28, expert_worst_rank=42)


def rb_upgrade(reader, *, hill=HILL, sampson=SAMPSON, candidates=None, roster=None, slots=("RB",), bench_ranks=None, capacity=3, **overrides):
    calls = []

    def recording(ids):
        calls.append(sorted(ids))
        return reader(ids) if callable(reader) else reader
    result = decide(roster or [player("rb-start", "RB", "KC", index=0)],
                    candidates or [candidate("rb-hill", "RB", HILL_TEAM), candidate("rb-sampson", "RB", SAMPSON_TEAM)],
                    this_week={"rb-start": rank("RB", 48), "rb-hill": hill, "rb-sampson": sampson, **(bench_ranks or {})}, slots=slots, capacity=capacity,
                    rest_of_season={"rb-start": ros("RB", 50), "rb-hill": ros("RB", 40), "rb-sampson": ros("RB", 41)},
                    candidate_evidence_reader=recording, **overrides)
    return result, calls


def test_lower_ecr_candidate_moves_ahead_in_a_near_tie_on_opportunity_and_matchup():
    result, calls = rb_upgrade(evidence())
    move = result["moves"][0]
    lean = move["candidate_comparison"]
    assert (lean["contract_id"], lean["label"], lean["state"], lean["changes_order"]) == (CONTRACT_ID, LABEL, "LEAN_CHANGE", True)
    assert (move["add"]["player_id"], [backup["player_id"] for backup in move["fallbacks"]]) == ("rb-sampson", ["rb-hill"])
    assert lean["votes"]["rb-sampson"] >= 2 and lean["votes"]["rb-sampson"] > lean["votes"]["rb-hill"]
    families = {family["key"]: family for family in lean["families"]}
    assert families["OPPORTUNITY"]["vote"] == "rb-sampson" and families["MATCHUP"]["vote"] == "rb-sampson"
    assert "0.420" in families["OPPORTUNITY"]["reason"] and "rank gap" in families["MATCHUP"]["reason"]  # magnitudes, not scores
    assert lean["supporting"] and "%" not in lean["why"] and "PRELIMINARY" in lean["label"]
    assert any(text.startswith(LABEL) for text in move["disclosures"])
    assert calls == [["rb-hill", "rb-sampson"]]
    # The move stays a supported ADD with Sampson's own expert separation against the starter.
    assert move["decision"] == "ADD" and move["over"]["player_id"] == "rb-start"
    plan = build_manager_plan(result)
    assert plan["best_move"]["candidate_comparison"]["chosen"] == "rb-sampson"


EVEN_TABLE = {**allowed(), "positions": {"RB": {team: {"per_game": 20.0, "games": 10} for team in TEAMS}}}  # every defense allows the same


def test_opportunity_alone_ties_the_forecast_and_keeps_the_consensus_order():
    # Forecast favors Hill (better ECR), opportunity favors Sampson, matchup is compared and even: 1-1 is not strictly more votes.
    result, _ = rb_upgrade(evidence(allowed_table=EVEN_TABLE))
    move = result["moves"][0]
    lean = move["candidate_comparison"]
    assert (lean["state"], lean["changes_order"], move["add"]["player_id"]) == ("ECR_ORDER_STANDS", False, "rb-hill")
    assert lean["votes"] == {"rb-hill": 1, "rb-sampson": 1}
    assert lean["why"] == "Consensus order stands: rb-hill stays ahead of rb-sampson (the evidence families tie 1–1)."


def test_a_single_voting_family_keeps_the_consensus_order():
    stale = games(0.42, 0.58, weeks=(WEEK - 7, WEEK - 6, WEEK - 5, WEEK - 4), team=SAMPSON_TEAM)
    result, _ = rb_upgrade(evidence(sampson=stale, allowed_table=EVEN_TABLE))
    lean = result["moves"][0]["candidate_comparison"]
    assert (lean["families_voting"], lean["changes_order"], result["moves"][0]["add"]["player_id"]) == (1, False, "rb-hill")
    assert "only 1 evidence family voted" in lean["why"]


def test_matchup_against_the_challenger_keeps_the_consensus_order():
    result, _ = rb_upgrade(evidence(allowed_table=allowed(opponent(HILL_TEAM), opponent(SAMPSON_TEAM))))
    lean = result["moves"][0]["candidate_comparison"]
    assert result["moves"][0]["add"]["player_id"] == "rb-hill" and lean["state"] == "ECR_ORDER_STANDS"
    assert lean["votes"] == {"rb-hill": 2, "rb-sampson": 1} and lean["against"]


def test_non_overlapping_expert_ranges_are_not_a_near_tie_and_skip_the_lean():
    result, calls = rb_upgrade(evidence(), hill=rank("RB", 20, expert_best_rank=18, expert_worst_rank=22), sampson=rank("RB", 34.7, expert_best_rank=30, expert_worst_rank=38))
    move = result["moves"][0]
    assert move["add"]["player_id"] == "rb-hill" and "candidate_comparison" not in move and calls == []


@pytest.mark.parametrize("label,kwargs", [
    ("stale", {"sampson": games(0.42, 0.58, weeks=(WEEK - 7, WEEK - 6, WEEK - 5, WEEK - 4), team=SAMPSON_TEAM)}),
    ("missing", {"sampson": []}),
    ("unresolved", {"identity": ("RESOLVED", "UNRESOLVED")}),
])
def test_stale_missing_or_unresolved_opportunity_sits_out_and_never_counts_as_zero(label, kwargs):
    result, _ = rb_upgrade(evidence(**kwargs))
    lean = result["moves"][0]["candidate_comparison"]
    families = {family["key"]: family for family in lean["families"]}
    assert families["OPPORTUNITY"]["state"] == "SAT_OUT" and families["OPPORTUNITY"]["vote"] is None
    # Matchup for Sampson against forecast for Hill is a 1-1 tie: Sampson cannot move ahead.
    assert result["moves"][0]["add"]["player_id"] == "rb-hill" and lean["changes_order"] is False


def test_reader_failure_makes_observed_families_sit_out():
    def broken(_ids):
        raise RuntimeError("db down")
    result, _ = rb_upgrade(broken)
    lean = result["moves"][0]["candidate_comparison"]
    states = {family["key"]: family["state"] for family in lean["families"]}
    assert states["OPPORTUNITY"] == "SAT_OUT" and states["MATCHUP"] == "SAT_OUT"
    assert result["moves"][0]["add"]["player_id"] == "rb-hill" and lean["evidence_state"] == "UNAVAILABLE"


def two_pair_upgrade(reader):
    """Near ties at RB and WR in one request: both pairs must share one evidence read."""
    calls = []

    def recording(ids):
        calls.append(sorted(ids))
        return reader(ids) if callable(reader) else reader
    roster = [player("rb-start", "RB", "KC", index=0), player("wr-start", "WR", "KC", index=1)]
    candidates = [candidate("rb-hill", "RB", HILL_TEAM), candidate("rb-sampson", "RB", SAMPSON_TEAM),
                  candidate("wr-a", "WR", "DEN"), candidate("wr-b", "WR", "LV")]
    result = decide(roster, candidates, slots=("RB", "WR"), capacity=6, candidate_evidence_reader=recording,
                    this_week={"rb-start": rank("RB", 48), "rb-hill": HILL, "rb-sampson": SAMPSON, "wr-start": rank("WR", 60),
                               "wr-a": rank("WR", 30, expert_best_rank=25, expert_worst_rank=36), "wr-b": rank("WR", 31, expert_best_rank=26, expert_worst_rank=37)},
                    rest_of_season={"rb-start": ros("RB", 50), "rb-hill": ros("RB", 40), "rb-sampson": ros("RB", 41), "wr-start": ros("WR", 70),
                                    "wr-a": ros("WR", 40), "wr-b": ros("WR", 41)})
    return result, calls


def test_candidate_evidence_is_read_once_per_request_for_every_near_tie_pair():
    result, calls = two_pair_upgrade(evidence())
    assert calls == [["rb-hill", "rb-sampson", "wr-a", "wr-b"]]
    assert {move["position"] for move in result["moves"] if move.get("candidate_comparison")} == {"RB", "WR"}


def test_a_failed_read_is_attempted_and_logged_once_and_every_pair_sits_out(caplog):
    attempts = []

    def broken(ids):
        attempts.append(ids)
        raise RuntimeError("db down")
    with caplog.at_level("ERROR", logger="services.waiver_roster_decision"):
        result, _ = two_pair_upgrade(broken)
    assert len(attempts) == 1
    assert sum("evidence read failed" in record.getMessage() for record in caplog.records) == 1
    for move in result["moves"]:
        lean = move.get("candidate_comparison")
        if lean:
            states = {family["key"]: family["state"] for family in lean["families"]}
            assert states["OPPORTUNITY"] == "SAT_OUT" and states["MATCHUP"] == "SAT_OUT" and lean["changes_order"] is False


def test_no_reader_keeps_consensus_order_with_families_sitting_out():
    result = decide([player("rb-start", "RB", "KC", index=0)], [candidate("rb-hill", "RB", HILL_TEAM), candidate("rb-sampson", "RB", SAMPSON_TEAM)],
                    this_week={"rb-start": rank("RB", 48), "rb-hill": HILL, "rb-sampson": SAMPSON}, slots=("RB",), capacity=3)
    move = result["moves"][0]
    assert move["add"]["player_id"] == "rb-hill" and move["candidate_comparison"]["changes_order"] is False


@pytest.mark.parametrize("gate", ["rostered", "unverified", "bye", "questionable", "locked"])
def test_ineligible_challenger_is_never_chosen(gate):
    sampson = candidate("rb-sampson", "RB", SAMPSON_TEAM)
    overrides = {}
    if gate == "rostered":
        sampson = {**sampson, "ownership_state": "ROSTERED"}
    elif gate == "unverified":
        sampson = {**sampson, "identity_state": "UNRESOLVED"}
    elif gate == "questionable":
        sampson = {**sampson, "health_state": "QUESTIONABLE"}
    elif gate == "bye":
        overrides["byes"] = (SAMPSON_TEAM, opponent(SAMPSON_TEAM))
    elif gate == "locked":
        overrides["locked_games"] = ((SAMPSON_TEAM, opponent(SAMPSON_TEAM)),)
    result, _ = rb_upgrade(evidence(), candidates=[candidate("rb-hill", "RB", HILL_TEAM), sampson], **overrides)
    ids = [move["add"]["player_id"] for move in result["moves"] if move.get("add") and move["decision"] in ("ADD", "ADD_DROP")]
    assert "rb-sampson" not in ids


def test_must_fill_slot_uses_the_lean_in_a_near_tie():
    result, _ = rb_upgrade(evidence(), roster=[player("wr-start", "WR", "KC", index=1)], slots=("RB", "WR"), empty_slots=("RB",))
    move = result["moves"][0]
    assert move["kind"] == "MUST_FILL" and move["add"]["player_id"] == "rb-sampson"
    assert move["candidate_comparison"]["state"] == "LEAN_CHANGE"


def test_position_summary_names_the_lean_pick_not_the_demoted_ecr_leader():
    from pathlib import Path
    import re
    from jinja2 import Environment, FileSystemLoader
    from services.waiver_roster_decision import selected_player_priority
    roster = [player("rb-start", "RB", "KC", index=0), player("rb-bench", "RB", "BUF", starter=False)]
    result, _ = rb_upgrade(evidence(), roster=roster)
    assert result["moves"][0]["add"]["player_id"] == "rb-sampson"
    summary = result["positions"]["RB"]
    assert "rb-hill ranks ahead of" not in summary["reason"] and summary["reason"].startswith("rb-sampson also ranks ahead of rb-start this week")
    assert "PRELIMINARY near-tie lean" in summary["reason"] and summary["best_candidate"]["player_id"] == "rb-sampson"
    # The Move Checker line for another RB restates the same pick.
    source = (Path(__file__).resolve().parents[1] / "templates" / "waivers.html").read_text()
    start = source.index("{% elif shared and shared.state == 'NO_PRIORITY_MOVE'")
    end = source.index("{% endif %}\n      <article", start) + len("{% endif %}")
    html = Environment(loader=FileSystemLoader(".")).from_string("{% if false %}" + source[start:end]).render(
        shared=selected_player_priority(result, "rb-bench"), selected_player={"player": "rb-bench", "position": "RB"}, decision=result)
    assert "rb-hill ranks ahead" not in re.sub(r"<[^>]+>", "", html)
    # Without a lean change (ECR order stands) the consensus reason is unchanged.
    plain, _ = rb_upgrade(None)
    assert plain["positions"]["RB"]["reason"] == "rb-hill ranks ahead of rb-start this week."


def test_championship_week_lower_ecr_lean_pick_gets_a_preliminary_cross_position_release(monkeypatch):
    # Final fantasy week: rb-sampson (lower ECR) is chosen over rb-hill on opportunity and matchup; the replaced starter can't be released,
    # so a surplus bench WR goes instead. The lean keeps the move PRELIMINARY even though the starter edge itself is unanimous.
    import services.waiver_roster_decision as engine
    real = engine._post_move_safety
    monkeypatch.setattr(engine, "_post_move_safety", lambda add, member, context: {"state": "UNSAFE", "reason": "A starting slot could not be filled."}
                        if member["id"] == "rb-start" else real(add, member, context))
    bench = [player(f"wr-{index}", "WR", team, starter=False) for index, team in enumerate(("NE", "SF", "MIA", "PIT", "ARI"))]
    result, _ = rb_upgrade(evidence(), roster=[player("rb-start", "RB", "KC", index=0), *bench], capacity=6, final_week=WEEK,
                           bench_ranks={f"wr-{index}": rank("WR", 40 + index) for index in range(5)})
    move = result["moves"][0]
    assert (move["add"]["player_id"], move["candidate_comparison"]["changes_order"]) == ("rb-sampson", True)
    assert (move["decision"], move["drop"]["player_id"], move["drop"]["rule_id"], move["confidence"]) == (
        "ADD_DROP", "wr-4", "waiver.final_week_cross_position_drop.v1", "PRELIMINARY")
    assert move["drop"]["preliminary_reason"] == "the near-tie candidate comparison, not consensus order, put this add first"
    assert build_manager_plan(result)["submits_transactions"] is False
