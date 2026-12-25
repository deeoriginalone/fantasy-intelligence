from pathlib import Path
from html.parser import HTMLParser

import pytest

from services.weekly_lineup_intelligence import build_lineup_intelligence
from services.lineup_decision_intelligence import build_lineup_decision, lineup_reconciliation_view
from services.team_needs import league_settings_contract
from owner_operations import build_lineup_reconciliation, build_recommended_bench

TEMPLATE_SLOTS = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF", "BN", "BN"]
FRESH_HEALTH = {"state": "AVAILABLE", "source": "Sleeper API", "freshness_state": "FRESH", "last_verified": "2026-10-05T07:00:00+00:00"}


def open_locks(roster):
    """Controlled schedule-owned evidence: every player's kickoff is verified and still ahead."""
    return {"players": {row["source_player_id"]: {"state": "OPEN", "label": "Open", "kickoff_utc": "2026-10-11T17:00:00+00:00", "kickoff_display": "Sun Oct 11 10:00 AM PDT",
                                                   "no_game": False, "blocker": None, "reason": "Controlled kickoff fixture."} for row in roster}}


def lineup_row(name, position, value, slot=None, index=None, status="Active"):
    return {
        "player": name, "position": position, "source_player_id": name, "injury_status": status, "health_status_available": True,
        "opponent": "NYJ", "is_bye": False, "weekly_score": value, "weekly_baseline": value, "matchup_modifier": 0.0, "injury_multiplier": 1.0,
        "sleeper_current_starter": slot is not None, "sleeper_lineup_slot": slot, "sleeper_lineup_index": index,
    }


def team_lineup_decision(roster=None, positions=TEMPLATE_SLOTS, provider_projections=None):
    roster = roster if roster is not None else [
        lineup_row("Alternative QB", "QB", 15.0, "QB", 0), lineup_row("Player RB1", "RB", 12.0, "RB", 1), lineup_row("Player RB2", "RB", 11.0, "RB", 2),
        lineup_row("Player WR1", "WR", 14.0, "WR", 3), lineup_row("Questionable Player", "WR", 12.0, "WR", 4, status="Questionable"),
        lineup_row("Player TE", "TE", 9.0, "TE", 5), lineup_row("Player FLEX", "WR", 10.0, "FLEX", 6), lineup_row("Player K", "K", 7.0, "K", 7),
        lineup_row("Player DEF", "DEF", 6.0, "DEF", 8, status=""), lineup_row("Player QB", "QB", 18.0),
    ]
    settings = league_settings_contract({"roster_positions": positions, "scoring_settings": {"rec": 1.0}})
    return build_lineup_decision(roster, league_settings=settings, team_health=FRESH_HEALTH, season=2026, week=4, provider_projections=provider_projections, game_locks=open_locks(roster))


def player(name, position, score=10.0):
    return {
        "player": name,
        "position": position,
        "weekly_score": score,
        "weekly_baseline": score,
        "projection": score * 17,
        "rank": 100,
        "injury_status": "Healthy",
        "injury_multiplier": 1.0,
        "is_bye": False,
        "opponent": "X",
        "matchup_rank": 16,
        "matchup_modifier": 0.0,
    }


def test_lineup_route_redirects_to_unified_team_page():
    source = Path("owner_operations.py").read_text(encoding="utf-8")
    start = source.index('@bp.route("/lineup")')
    end = source.index('@bp.route("/waivers")', start)
    segment = source[start:end]

    assert 'redirect(url_for("owner_ops.team_page") + "#lineup", code=302)' in segment


def test_team_route_delegates_to_explainable_payload():
    source = Path("owner_operations.py").read_text(encoding="utf-8")
    start = source.index('@bp.route("/team")')
    end = source.index('@bp.route("/lineup")', start)
    segment = source[start:end]

    assert "context, roster, meta = current_roster(cur, verify_live_week=True)" in segment
    assert "lineup_decision = build_lineup_decision(roster, **lineup_inputs)" in segment
    assert "starters, bench, total, vacancies = legacy_lineup_rows(lineup_decision, roster)" in segment
    assert "lineup_decision=lineup_decision" in segment
    assert "optimize_lineup(" not in segment and "build_lineup_intelligence(" not in segment


class TeamPageContractParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.ids = []
        self.top_level_ids = []
        self.id_counts = {}
        self.id_tags = {}
        self.id_text = {}
        self.all_text = ""
        self.decision_items = 0
        self.verdict_blocks = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        element_id = attributes.get("id")
        classes = attributes.get("class", "").split()
        self.stack.append((tag, element_id, classes, attributes))
        if element_id:
            self.ids.append(element_id)
            self.id_counts[element_id] = self.id_counts.get(element_id, 0) + 1
            self.id_tags[element_id] = (tag, attributes)
            self.id_text.setdefault(element_id, "")
            if len(self.stack) > 1 and self.stack[-2][0] == "main" and "team-page" in self.stack[-2][2]:
                self.top_level_ids.append(element_id)
        if "decision-item" in classes and "biggest-decisions" in [item[1] for item in self.stack]:
            self.decision_items += 1
        if "verdict" in classes:
            self.verdict_blocks += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.all_text += data
        for _, element_id, _, _ in self.stack:
            if element_id:
                self.id_text[element_id] += data


def render_team_page(**overrides):
    from app import app
    from flask import render_template

    lineup_decision = team_lineup_decision()
    context = {
        "title": "My Team", "context": {"mode": "LIVE"}, "meta": {"week": 4, "team_name": "Test Team"},
        "roster": [
            {"player": "Questionable Player", "injury_status": "Questionable"},
            {"player": "Out Player", "injury_status": "Out"},
            {"player": "Healthy Player", "injury_status": "Healthy"},
            {"player": "Unknown Player", "injury_status": "Unknown"},
        ],
        "league_settings": {"scoring_format": "Full-PPR"}, "lineup_decision": lineup_decision, "lineup_reconciliation": lineup_reconciliation_view(lineup_decision),
        "team_accuracy": {}, "team_health": FRESH_HEALTH, "team_needs": {}, "lineup_snapshot": {"counts": {"ready": 0, "monitor": 0, "blocked": 0}}, "weekly_risks": [],
        "roster_outlook": {}, "opportunity_changes": {}, "opportunity_view": {}, "preliminary_matchup_context": {},
        "team_trust": {"confidence": {"label": "HIGH", "score": 80}}, "team_priority_action": {}, "bench_decisions": [], "bench_plan": {}, "team": {"lineage": []},
    }
    context.update(overrides)
    with app.test_request_context("/team"):
        return render_template("team.html", **context)


def test_team_template_renders_required_primary_page_contract():
    html = render_team_page()
    slots = ["QB", "RB1", "RB2", "WR1", "WR2", "TE", "FLEX", "K", "DEF"]
    parser = TeamPageContractParser()
    parser.feed(html)
    required_ids = [
        "my-team-header", "your-lineup", "health-availability", "biggest-decisions",
        "why-these-decisions", "what-could-change", "team-needs", "team-roster-outlook", "supporting-roster-details", "data-model-diagnostics",
    ]
    assert all(parser.id_counts.get(element_id) == 1 for element_id in required_ids)
    positions = [parser.ids.index(element_id) for element_id in required_ids]
    assert positions == sorted(positions)
    assert parser.top_level_ids == required_ids
    assert "open" not in parser.id_tags["data-model-diagnostics"][1]
    hero_text = parser.id_text["my-team-header"]
    assert "team-hero" in parser.id_tags["lineup"][1]["class"]
    assert "START Player QB over Alternative QB" in hero_text
    assert "START Player QB" in hero_text and "SIT Alternative QB" in hero_text
    assert "Team readiness" in hero_text and "ACTION REQUIRED" in hero_text
    assert "Recommended lineup available" in hero_text
    assert "Decision confidence" in hero_text and "DEGRADED" in hero_text and "%" not in hero_text
    assert "Questionable Player" in hero_text
    assert "Health verified 2026-10-05T07:00:00+00:00" in hero_text and "FRESH" in hero_text
    lineup_text = parser.id_text["your-lineup"]
    assert "YOUR LINEUP" in parser.id_text["your-lineup-title"]
    assert "WEEK 4" in parser.id_text["your-lineup-title"]
    assert all(slot in lineup_text for slot in slots)
    assert not any(term in lineup_text.lower() for term in ("source", "lineage", "2026-", "generated", "blocker_", "age in seconds"))
    assert "Current Sleeper Lineup" in parser.id_text["supporting-roster-details"]
    assert "Team Needs" in parser.id_text["team-needs"]
    assert "Bench Priority" in parser.id_text["supporting-roster-details"]
    for element_id in required_ids:
        if element_id != "supporting-roster-details":
            assert "Current Sleeper Lineup" not in parser.id_text[element_id]
            if element_id not in {"team-needs", "data-model-diagnostics"}:
                assert "Team Needs" not in parser.id_text[element_id]
            assert "Bench Priority" not in parser.id_text[element_id]
    assert "Current Sleeper Lineup" not in lineup_text
    assert parser.decision_items == 2
    assert "2 decisions need attention" in lineup_text
    health_text = parser.id_text["health-availability"]
    assert health_text.index("Out Player") < health_text.index("Questionable Player")
    assert health_text.index("Questionable Player") < health_text.index("Healthy Player")
    assert health_text.index("Healthy Player") < health_text.index("Unknown Player")
    assert "UNKNOWN" in health_text and "ACTIVE" in health_text
    assert parser.verdict_blocks == 0
    assert "Lineup needs attention" not in html
    assert "Advanced Diagnostics" in parser.id_text["data-model-diagnostics"]
    for element_id in required_ids[:-1]:
        assert "Opportunity Evidence" not in parser.id_text[element_id]
    assert "open" not in parser.id_tags["additional-evidence-diagnostics"][1]
    assert html.count("Additional evidence currently unavailable.") == 1
    assert "7 unavailable evidence groups" in parser.id_text["data-model-diagnostics"]
    assert "Not available. Supported" not in parser.id_text["why-these-decisions"]


@pytest.mark.parametrize("meta,expected", [({"week": 4}, "WEEK 4"), ({"week": 5}, "WEEK 5"), ({"week": None}, "WEEK UNAVAILABLE"), ({"week": 0}, "WEEK UNAVAILABLE"), ({}, "WEEK UNAVAILABLE")])
def test_team_lineup_heading_displays_only_supplied_week(meta, expected):
    parser = TeamPageContractParser()
    parser.feed(render_team_page(meta=meta))
    assert expected in parser.id_text["your-lineup-title"]


def test_lineup_route_returns_302_and_preserves_fragment():
    import os

    os.environ.setdefault("FLASK_SECRET_KEY", "test-secret")
    os.environ.setdefault("DB_HOST", "localhost")
    os.environ.setdefault("DB_PORT", "5433")
    os.environ.setdefault("DB_NAME", "fantasy_intelligence")
    os.environ.setdefault("DB_USER", "fantasy")
    os.environ.setdefault("DB_PASSWORD", "fantasy")
    os.environ.setdefault("ADMIN_TOKEN", "test-admin-token")
    os.environ.setdefault("SLEEPER_LEAGUE_ID", "league-123")
    os.environ.setdefault("SLEEPER_DRAFT_ID", "draft-123")
    from app import app

    response = app.test_client().get("/lineup", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/team#lineup")


def test_lineup_payload_uses_explicit_decisions_and_bench_order():
    roster = [
        player("QB1", "QB", 20),
        player("RB1", "RB", 18),
        player("RB2", "RB", 17),
        player("WR1", "WR", 16),
        player("WR2", "WR", 15),
        player("TE1", "TE", 12),
        player("FLEX1", "WR", 11),
        player("K1", "K", 9),
        player("DEF1", "DEF", 8),
        player("BENCH1", "WR", 7),
    ]
    payload = build_lineup_intelligence(roster)

    assert all("decision" in item for item in payload["start_sit_decisions"])
    assert not any(item.get("action") == "HOLD" for item in payload["start_sit_decisions"])
    assert {item["decision"] for item in payload["start_sit_decisions"]} <= {"START", "FLEX", "MONITOR"}
    assert [item["bench_order"] for item in payload["bench"]] == [1]
    assert payload["metric_definitions"]["baseline"]
    assert payload["metric_definitions"]["weekly_score"]


def test_lineup_reconciliation_keeps_sleeper_truth_separate_from_recommendation():
    current = [{"player": "Justin Herbert", "source_player_id": "Justin Herbert", "position": "QB", "weekly_score": 18.25, "sleeper_current_starter": True, "sleeper_lineup_slot": "QB", "injury_status": "Healthy"}]
    recommended = [{"player": "Joe Burrow", "source_player_id": "Joe Burrow", "position": "QB", "slot": "QB", "weekly_score": 20.0, "vacant": False}]
    result = build_lineup_reconciliation(current, recommended)
    assert result["state"] == "AVAILABLE"
    assert result["current"][0]["player"] == "Justin Herbert"
    assert result["changes"][0]["slot"] == "QB"
    assert result["changes"][0]["current"] == "Justin Herbert"
    assert result["changes"][0]["recommended"] == "Joe Burrow"
    assert result["changes"][0]["current_id"] == "Justin Herbert"
    assert result["changes"][0]["recommended_id"] == "Joe Burrow"
    assert "weekly_score_edge" not in result["changes"][0]


def render_start_sit_section(roster, provider_projections=None):
    lineup_decision = team_lineup_decision(roster, positions=["QB", "BN"], provider_projections=provider_projections)
    return render_team_page(lineup_decision=lineup_decision, lineup_reconciliation=lineup_reconciliation_view(lineup_decision))


def render_health_section(roster):
    parser = TeamPageContractParser()
    parser.feed(render_team_page(roster=roster))
    return parser.id_text["health-availability"]


def provider_projection(player_id, ppg):
    return {
        "state": "PRELIMINARY", "projected_ppg": ppg, "sleeper_id": player_id,
        "metric_name": "Provider Full-PPR Projection", "unit": "fantasy_points_per_game", "source": "JerryGM jgm_baseline",
        "scoring_format": "ppr", "season": 2026, "week": 4, "data_through_week": 3,
        "source_record_time": "2026-10-05T06:20:00+00:00", "retrieved_at": "2026-10-05T07:18:00+00:00",
        "age_seconds": 3480, "freshness_state": "UNAVAILABLE", "completeness_state": "INCOMPLETE",
        "evidence_level": "PRELIMINARY", "recommendation_impact": "INFORMATIONAL_ONLY",
        "blockers": ["JERRYGM_FRESHNESS_THRESHOLD_UNVERIFIED"], "attribution": "JerryGM projections attribution", "limitations": [],
    }


def test_team_start_sit_template_renders_supported_change_with_withheld_provider_difference():
    html = render_start_sit_section(
        [lineup_row("Justin Herbert", "QB", 15.0, "QB", 0), lineup_row("Joe Burrow", "QB", 18.0)],
        {"state": "AVAILABLE", "players": {"Joe Burrow": provider_projection("Joe Burrow", 18.25), "Justin Herbert": provider_projection("Justin Herbert", 12.0)}, "blockers": []},
    )

    assert "<strong>START Joe Burrow</strong>" in html and "SIT Justin Herbert" in html
    assert "Joe Burrow&#39;s supported weekly value (18.00) is 3.00 points higher than Justin Herbert&#39;s (15.00)." in html
    assert "<strong>Decision confidence:</strong> PRELIMINARY." in html
    assert "18.25 per game" in html and "12.00 per game" in html
    assert "Difference withheld: the provider freshness threshold is unverified." in html
    assert "generated 2026-10-05T06:20:00+00:00" in html
    assert "freshness UNAVAILABLE" in html
    assert "INFORMATIONAL_ONLY" in html
    assert "JerryGM projections attribution" in html
    assert "JERRYGM_FRESHNESS_THRESHOLD_UNVERIFIED" not in html and "JERRYGM_COMPARISON_FRESHNESS_UNAVAILABLE" not in html
    assert "6.25" not in html


def test_team_start_sit_template_renders_unavailable_evidence_without_zero():
    parser = TeamPageContractParser()
    parser.feed(render_start_sit_section([lineup_row("Justin Herbert", "QB", None, "QB", 0), lineup_row("Joe Burrow", "QB", None)]))

    assert "START Justin Herbert" in parser.all_text
    assert "SIT Justin Herbert" not in parser.all_text
    assert "No supported change" in parser.all_text
    assert "INSUFFICIENT_EVIDENCE" in parser.all_text
    assert "Weekly value unavailable" in parser.all_text
    assert "Provider projection: Justin Herbert, Joe Burrow (not requested for this page)" in parser.all_text
    assert "0.00" not in parser.all_text


@pytest.mark.parametrize("state", ["UNAVAILABLE", "BLOCKED", "STALE"])
def test_team_hero_missing_evidence_never_invents_confidence_or_freshness(state):
    html = render_team_page(
        lineup_decision={"state": state, "summary": {"status": state, "decision_confidence": {"state": state}}},
        lineup_reconciliation={"state": state, "changes": [], "current": []},
        team_trust={}, team_priority_action={}, team_health={},
    )
    parser = TeamPageContractParser()
    parser.feed(html)
    hero = parser.id_text["my-team-header"]
    assert state in hero
    assert "UNAVAILABLE" in hero
    assert "Review lineup evidence before lock." in hero
    assert "No verified refresh supplied" in hero
    assert "%" not in hero and "FRESH" not in hero
    assert "open" not in parser.id_tags["data-model-diagnostics"][1]


def test_team_optional_evidence_count_preserves_supported_values_and_payload():
    from copy import deepcopy

    opportunity_view = {
        "current": {"authoritative": True, "source": "Fixture opportunity", "freshness_state": "FRESH", "completeness_state": "COMPLETE", "target_share": 0, "snap_share": 0, "route_participation": 0, "red_zone_share": 0, "role_stability": 0},
        "market_value": {"authoritative": True, "market_value_state": "AVAILABLE", "market_value_source": "Fixture market", "freshness_state": "FRESH", "completeness_state": "COMPLETE"},
        "market_signal": {"authoritative": True, "market_signal_state": "AVAILABLE"},
        "trade_opportunity": {"authoritative": True, "trade_opportunity_state": "AVAILABLE"},
    }
    original = deepcopy(opportunity_view)
    html = render_team_page(opportunity_view=opportunity_view, preliminary_matchup_context={"state": "PRELIMINARY", "matchups": []})
    parser = TeamPageContractParser()
    parser.feed(html)
    assert "2 unavailable evidence groups" in parser.id_text["data-model-diagnostics"]
    assert "Fixture opportunity" in parser.id_text["additional-evidence-diagnostics"]
    assert "0.0%" in parser.id_text["additional-evidence-diagnostics"]
    assert "Fixture market" in parser.id_text["additional-evidence-diagnostics"]
    assert "open" not in parser.id_tags["additional-evidence-diagnostics"][1]
    assert opportunity_view == original


def test_team_needs_and_outlook_show_actions_but_collapse_unsupported_context():
    html = render_team_page(
        team_needs={"RB": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": ["One eligible backup"]}, "WR": {"state": "UNAVAILABLE", "blocker": "MISSING_LEAGUE_SETTINGS"}},
        roster_outlook={"depth": {"state": "MONITOR", "label": "Review RB coverage", "action": "Check eligible depth"}, "season": {"state": "UNAVAILABLE", "label": "UNAVAILABLE"}},
    )
    parser = TeamPageContractParser()
    parser.feed(html)
    assert "ADD_DEPTH" in parser.id_text["team-needs"]
    assert "One eligible backup" in parser.id_text["team-needs"]
    assert "Check eligible depth" in parser.id_text["team-roster-outlook"]
    assert "5 unavailable evidence groups" in parser.id_text["data-model-diagnostics"]


def test_team_health_section_surfaces_status_and_missing_evidence():
    html = render_health_section([
        {"player": "Out Player", "injury_status": "Out"},
        {"player": "Questionable Player", "injury_status": "Questionable"},
        {"player": "Healthy Player", "injury_status": "Healthy"},
        {"player": "Unknown Player", "injury_status": "Unknown"},
    ])

    assert "Out Player" in html and "OUT" in html and "Remove from consideration" in html
    assert "Questionable Player" in html and "QUESTIONABLE" in html and "Monitor before kickoff" in html
    assert "Healthy Player" in html and "ACTIVE" in html and "Available" in html
    assert "Unknown Player" in html and "UNKNOWN" in html and "Availability information unavailable" in html


def test_lineup_reconciliation_numbers_duplicate_sleeper_running_back_slots():
    current = [
        {"player": "Rico Dowdle", "source_player_id": "rico", "position": "RB", "sleeper_current_starter": True, "sleeper_lineup_slot": "RB", "sleeper_lineup_index": 2},
        {"player": "RB One", "source_player_id": "rb-one", "position": "RB", "sleeper_current_starter": True, "sleeper_lineup_slot": "RB", "sleeper_lineup_index": 1},
    ]
    recommended = [
        {"player": "RB One", "source_player_id": "rb-one", "position": "RB", "slot": "RB1", "vacant": False},
        {"player": "Kenny Gainwell", "source_player_id": "kenny", "position": "RB", "slot": "RB2", "vacant": False},
    ]
    result = build_lineup_reconciliation(current, recommended)
    assert result["changes"][0]["slot"] == "RB2"
    assert result["changes"][0]["current"] == "Rico Dowdle"
    assert result["changes"][0]["recommended"] == "Kenny Gainwell"
    assert result["changes"][0]["current_id"] == "rico"
    assert result["changes"][0]["recommended_id"] == "kenny"


def test_lineup_reconciliation_fails_closed_without_sleeper_starters():
    result = build_lineup_reconciliation([{"player": "Joe Burrow"}], [{"player": "Joe Burrow", "slot": "QB", "vacant": False}])
    assert result["state"] == "UNAVAILABLE"


def test_reconciliation_uses_stable_ids_and_changed_slots_only():
    roster = [
        {"player": "Current QB", "source_player_id": "qb-old", "sleeper_current_starter": True, "sleeper_lineup_slot": "QB", "injury_status": "Healthy"},
        {"player": "Incoming QB", "source_player_id": "qb-new", "sleeper_current_starter": False, "sleeper_lineup_slot": None, "injury_status": "Healthy"},
        {"player": "Unchanged RB", "source_player_id": "rb-1", "sleeper_current_starter": True, "sleeper_lineup_slot": "RB", "sleeper_lineup_index": 1, "injury_status": "Healthy"},
    ]
    result = build_lineup_reconciliation(roster, [
        {"player": "Incoming QB", "source_player_id": "qb-new", "position": "QB", "slot": "QB", "vacant": False},
        {"player": "Unchanged RB", "source_player_id": "rb-1", "position": "RB", "slot": "RB1", "vacant": False},
    ])
    assert [(item["current_id"], item["recommended_id"], item["slot"]) for item in result["changes"]] == [("qb-old", "qb-new", "QB")]
    assert [item["player"] for item in result["changed_recommended"]] == ["Incoming QB"]


def test_recommended_bench_is_roster_minus_recommended_starter_ids():
    roster = [
        {"player": "Starter", "source_player_id": "p1", "position": "WR", "weekly_score": 10, "weekly_baseline": 10, "injury_status": "Healthy", "injury_multiplier": 1, "is_bye": False},
        {"player": "Healthy Bench", "source_player_id": "p2", "position": "WR", "weekly_score": 8, "weekly_baseline": 8, "injury_status": "Healthy", "injury_multiplier": 1, "is_bye": False},
        {"player": "Out Bench", "source_player_id": "p3", "position": "RB", "weekly_score": 7, "weekly_baseline": 7, "injury_status": "Out", "injury_multiplier": 0, "is_bye": False},
    ]
    bench = build_recommended_bench(roster, [{"player": "Starter", "source_player_id": "p1", "vacant": False}])
    assert [item["source_player_id"] for item in bench] == ["p2", "p3"]
    assert all(item["source_player_id"] != "p1" for item in bench)
    assert bench[0]["decision"] == "SIT"
    assert bench[1]["decision"] == "MONITOR"


@pytest.mark.parametrize("edge_available", [True, False])
def test_closest_supported_calls_guard_a_stable_slot_without_best_alternative(edge_available):
    import copy
    import re
    lineup = copy.deepcopy(team_lineup_decision())
    slot = next(item for item in lineup["slots"] if item["slot"] == "RB1")
    slot.update(status="STABLE", best_alternative=None, decision_confidence={"state": "PRELIMINARY"})
    slot["edge"]["value"] = ({"state": "AVAILABLE", "delta": 1.25} if edge_available else {"state": "UNAVAILABLE", "delta": None, "reason": "No supported comparison player."})
    lineup["decision_list"].append(slot)  # the page reads STABLE calls from decision_list
    html = render_team_page(lineup_decision=lineup, lineup_reconciliation=lineup_reconciliation_view(lineup))
    item = re.search(r"<h3>Closest supported calls</h3><ul class=\"trigger-list\"><li><strong>RB1</strong>(.*?)</li>", html, re.S)
    assert item is not None
    text = item.group(1)
    assert " over " not in text and not re.search(r"over\s*&middot;", text) and " vs  " not in text
    assert ("edge +1.25" in text) if edge_available else ("no supported comparison player" in text and "consensus" not in text)
