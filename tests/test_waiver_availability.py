from datetime import datetime, timezone, timedelta
import json
import re
import pytest

from services.ux_evidence import derived_waiver_availability, evaluate_waiver_availability, resolve_waiver_candidate_identity, waiver_evidence_contract, waiver_ownership_freshness, waiver_roster_coverage
from jinja2 import Environment, FileSystemLoader
from pathlib import Path
from owner_operations import attach_waiver_opportunity_identity, waiver_candidate_context, waiver_projection_contribution, waiver_recent_production, waiver_snap_share
from services.team_needs import league_settings_contract, team_needs_contract


def evidence(domain, state="FRESH", completeness="COMPLETE", blocker=None):
    return waiver_evidence_contract(
        domain=domain,
        league_id="league-1",
        source="Sleeper API",
        source_record_time="2026-09-13T10:00:00+00:00",
        retrieved_at="2026-09-13T10:05:00+00:00",
        freshness_threshold_id="waiver-test-threshold",
        freshness_state=state,
        completeness_state=completeness,
        blocker=blocker,
        expected_active_roster_count=0,
        observed_active_roster_count=0,
        require_roster_coverage=domain == "ownership",
        require_timestamps=True,
    )

    def test_projection_contribution_is_available_with_warning_metadata():
        result = waiver_projection_contribution({
            "projection": 18.4,
            "projection_retrieved_at": "2026-09-16T12:00:00+00:00",
            "identity_resolution": {"resolution_state": "RESOLVED"},
            "projection_evidence": {"blockers": ["PROJECTION_UNIT_UNVERIFIED"]},
        })
        assert result == {
            "value": 18.4,
            "state": "AVAILABLE",
            "warnings": ["PROJECTION_UNIT_UNVERIFIED"],
        }

    def test_missing_or_unresolved_projection_contribution_is_unavailable():
        assert waiver_projection_contribution({"projection": None})["state"] == "UNAVAILABLE"
        assert waiver_projection_contribution({
            "projection": 18.4,
            "projection_retrieved_at": "2026-09-16T12:00:00+00:00",
            "identity_resolution": {"resolution_state": "AMBIGUOUS"},
        })["value"] is None


def test_rostered_by_any_manager_is_excluded_by_stable_id():
    result = evaluate_waiver_availability(
        [{"player_id": "p1", "name": "Different Display Name"}, {"player_id": "p2", "name": "Available"}],
        {**evidence("ownership"), "owned_player_ids": {"p1"}},
        {**evidence("eligibility"), "eligible_player_ids": {"p1", "p2"}},
    )
    assert [row["player_id"] for row in result["candidates"]] == ["p2"]


def test_fresh_complete_evidence_can_publish_candidates():
    result = evaluate_waiver_availability(
        [{"player_id": "p2", "name": "Available"}],
        {**evidence("ownership"), "owned_player_ids": set()},
        {**evidence("eligibility"), "eligible_player_ids": {"p2"}},
    )
    assert result["allowed"] is True
    assert result["candidates"][0]["verified_available"] is True


def test_unknown_or_stale_evidence_blocks_candidates():
    for state in ("UNAVAILABLE", "STALE"):
        result = evaluate_waiver_availability(
            [{"player_id": "p2"}],
            {**evidence("ownership", state=state), "owned_player_ids": set()},
            {**evidence("eligibility"), "eligible_player_ids": {"p2"}},
        )
        assert result["candidates"] == []
        assert result["allowed"] is False


def test_missing_threshold_fails_closed_instead_of_claiming_freshness():
    result = waiver_evidence_contract(
        domain="ownership",
        source_record_time="2026-09-13T10:00:00+00:00",
        retrieved_at="2026-09-13T10:05:00+00:00",
        freshness_state="FRESH",
        completeness_state="COMPLETE",
        expected_active_roster_count=0,
        observed_active_roster_count=0,
        require_roster_coverage=True,
        require_timestamps=True,
    )
    assert result["freshness_state"] == "BLOCKED"
    assert result["blocker"] == "WAIVER_FRESHNESS_THRESHOLD_UNVERIFIED"


def test_roster_coverage_and_timestamps_are_required():
    result = waiver_evidence_contract(
        domain="ownership",
        freshness_threshold_id="waiver-test-threshold",
        freshness_state="FRESH",
        completeness_state="COMPLETE",
        require_roster_coverage=True,
        require_timestamps=True,
    )
    assert result["allowed"] is False
    assert result["blocker"] == "WAIVER_SOURCE_TIMESTAMP_MISSING"


def test_observed_roster_count_below_expected_blocks():
    result = waiver_evidence_contract(
        domain="ownership",
        source_record_time="2026-09-13T10:00:00+00:00",
        retrieved_at="2026-09-13T10:05:00+00:00",
        freshness_threshold_id="waiver-test-threshold",
        freshness_state="FRESH",
        completeness_state="COMPLETE",
        expected_active_roster_count=12,
        observed_active_roster_count=11,
        require_roster_coverage=True,
        require_timestamps=True,
    )
    assert result["allowed"] is False
    assert result["blocker"] == "WAIVER_ROSTER_COVERAGE_INCOMPLETE"


def test_roster_coverage_rejects_missing_and_duplicate_ids():
    result = waiver_roster_coverage(
        [{"roster_id": "r1", "players": []}, {"roster_id": "r1", "players": []}, {"players": []}],
        expected_count=3,
    )
    assert result["allowed"] is False
    assert result["completeness_state"] == "INCOMPLETE"
    assert "WAIVER_ROSTER_ID_MISSING" in result["blockers"]
    assert "WAIVER_DUPLICATE_ROSTER_IDS" in result["blockers"]


def test_roster_coverage_requires_configured_expected_count():
    result = waiver_roster_coverage([{"roster_id": "r1", "players": []}])
    assert result["allowed"] is False
    assert result["blockers"] == ["WAIVER_EXPECTED_ROSTER_COUNT_UNAVAILABLE"]


def test_eligibility_contract_remains_blocked_when_unsupported():
    result = evaluate_waiver_availability(
        [{"player_id": "p1"}],
        {**evidence("ownership"), "owned_player_ids": set()},
        {
            **evidence("eligibility", blocker="WAIVER_ADD_ELIGIBILITY_CONTRACT_UNVERIFIED"),
            "eligible_player_ids": {"p1"},
        },
    )
    assert result["candidates"] == []
    assert result["allowed"] is False


def test_rejected_transaction_history_preserves_blocked_publication():
    eligibility = waiver_evidence_contract(
        domain="eligibility",
        source="Sleeper transaction history (not current addability)",
        freshness_state="UNAVAILABLE",
        completeness_state="INCOMPLETE",
        blocker="WAIVER_TRANSACTION_HISTORY_NOT_CURRENT_ADDABILITY",
        authority_state="REJECTED",
        authority_detail="Completed historical events do not establish current add eligibility.",
    )
    result = evaluate_waiver_availability(
        [{"player_id": "p1"}],
        {**evidence("ownership"), "owned_player_ids": set()},
        {**eligibility, "eligible_player_ids": {"p1"}},
    )
    assert eligibility["authority_state"] == "REJECTED"
    assert "current add eligibility" in eligibility["authority_detail"]
    assert result["candidates"] == []
    assert result["blockers"] == ["WAIVER_TRANSACTION_HISTORY_NOT_CURRENT_ADDABILITY"]


@pytest.mark.parametrize(
    "proxy",
    [
        "unrostered_player",
        "catalog_player",
        "stable_player_id",
        "active_nfl_status",
        "position_eligibility",
        "recommendation_membership",
        "ownership_filtering_success",
    ],
)
def test_proxies_do_not_establish_independent_add_eligibility(proxy):
    candidate = {
        "player_id": "p1",
        "name": "Available Player",
        "catalog_present": True,
        "status": "Active",
        "position": "WR",
        "recommended": True,
    }
    ownership = {**evidence("ownership"), "owned_player_ids": set()}
    eligibility = {
        **evidence(
            "eligibility",
            blocker="WAIVER_ADD_ELIGIBILITY_CONTRACT_UNVERIFIED",
        ),
        "eligible_player_ids": {"p1"},
        "proxy": proxy,
    }

    result = evaluate_waiver_availability([candidate], ownership, eligibility)

    assert result["allowed"] is False
    assert result["candidates"] == []
    assert result["blockers"] == ["WAIVER_ADD_ELIGIBILITY_CONTRACT_UNVERIFIED"]


def test_ownership_freshness_uses_registry_and_calculates_age():
    now = datetime(2026, 9, 13, 12, tzinfo=timezone.utc)
    result = waiver_ownership_freshness(
        source_record_time=None,
        retrieved_at=(now - timedelta(seconds=60)).isoformat(),
        now=now,
    )
    assert result["freshness_threshold_id"] == "integrity.roster.v1"
    assert result["freshness_threshold_seconds"] == 3600
    assert result["freshness_state"] == "FRESH"
    assert result["age"] == 60
    assert result["allowed"] is True


def test_fresh_retrieved_roster_time_does_not_require_provider_source_time():
    now = datetime(2026, 9, 13, 12, tzinfo=timezone.utc)
    result = waiver_ownership_freshness(
        source_record_time=None,
        retrieved_at=(now - timedelta(seconds=60)).isoformat(),
        now=now,
    )
    assert result["source_record_time"] is None
    assert result["freshness_state"] == "FRESH"
    assert result["age"] == 60
    assert result["blocker"] is None
    assert result["allowed"] is True


def test_derived_availability_publishes_only_supported_unrostered_ids():
    ownership = {
        **waiver_ownership_freshness(
            retrieved_at="2026-09-13T11:59:00+00:00",
            now=datetime(2026, 9, 13, 12, tzinfo=timezone.utc),
        ),
        "owned_player_ids": {"owned"},
    }
    availability = derived_waiver_availability(
        league_id="league-1",
        ownership=ownership,
        supported_player_ids={"owned", "available"},
        supported_positions={"WR"},
        candidates=[
            {"player_id": "owned", "position": "WR"},
            {"player_id": "available", "position": "WR"},
        ],
    )
    result = evaluate_waiver_availability(
        [
            {"player_id": "owned", "position": "WR"},
            {"player_id": "available", "position": "WR"},
        ],
        ownership,
        availability,
    )
    assert availability["authority_state"] == "DERIVED"
    assert availability["eligible_player_ids"] == {"available"}
    assert [candidate["player_id"] for candidate in result["candidates"]] == ["available"]


def test_derived_availability_excludes_unsupported_positions_and_ids():
    ownership = {
        **waiver_ownership_freshness(
            retrieved_at="2026-09-13T11:59:00+00:00",
            now=datetime(2026, 9, 13, 12, tzinfo=timezone.utc),
        ),
        "owned_player_ids": set(),
    }
    candidates = [
        {"player_id": "valid", "position": "WR"},
        {"player_id": "wrong-position", "position": "K"},
        {"player_id": "outside-universe", "position": "WR"},
        {"player_id": None, "position": "WR"},
    ]
    availability = derived_waiver_availability(
        league_id="league-1",
        ownership=ownership,
        supported_player_ids={"valid", "wrong-position"},
        supported_positions={"WR"},
        candidates=candidates,
    )
    result = evaluate_waiver_availability(candidates, ownership, availability)
    assert availability["eligible_player_ids"] == {"valid"}
    assert availability["unsupported_player_ids"] == ["outside-universe", "wrong-position"]
    assert availability["missing_candidate_id_count"] == 1
    assert [candidate["player_id"] for candidate in result["candidates"]] == ["valid"]


def test_derived_availability_blocks_without_supported_universe_or_positions():
    ownership = {
        **waiver_ownership_freshness(retrieved_at="2026-09-13T12:00:00+00:00"),
        "owned_player_ids": set(),
    }
    availability = derived_waiver_availability(
        league_id="league-1",
        ownership=ownership,
        supported_player_ids=set(),
        supported_positions=set(),
    )
    result = evaluate_waiver_availability(
        [{"player_id": "p1", "position": "WR"}], ownership, availability
    )
    assert availability["allowed"] is False
    assert availability["blocker"] == "WAIVER_SUPPORTED_PLAYER_UNIVERSE_UNAVAILABLE"
    assert result["candidates"] == []


def test_derived_availability_blocks_stale_ownership():
    ownership = {
        **waiver_ownership_freshness(
            retrieved_at="2026-09-13T10:00:00+00:00",
            now=datetime(2026, 9, 13, 12, tzinfo=timezone.utc),
        ),
        "owned_player_ids": set(),
    }
    availability = derived_waiver_availability(
        league_id="league-1",
        ownership=ownership,
        supported_player_ids={"p1"},
        supported_positions={"WR"},
    )
    result = evaluate_waiver_availability(
        [{"player_id": "p1", "position": "WR"}], ownership, availability
    )
    assert result["candidates"] == []
    assert "WAIVER_OWNERSHIP_STALE" in result["blockers"]


def test_derived_availability_allows_missing_optional_enrichment():
    ownership = {
        **waiver_ownership_freshness(
            retrieved_at="2026-09-13T11:59:00+00:00",
            now=datetime(2026, 9, 13, 12, tzinfo=timezone.utc),
        ),
        "owned_player_ids": set(),
    }
    candidate = {
        "player_id": "p1",
        "position": "WR",
        "projection": None,
        "faab": None,
        "role": None,
        "duration": None,
        "risk": None,
    }
    availability = derived_waiver_availability(
        league_id="league-1",
        ownership=ownership,
        supported_player_ids={"p1"},
        supported_positions={"WR"},
        candidates=[candidate],
    )
    result = evaluate_waiver_availability([candidate], ownership, availability)
    assert [candidate["player_id"] for candidate in result["candidates"]] == ["p1"]
    assert result["candidates"][0]["projection"] is None
    assert result["candidates"][0]["faab"] is None


def catalog():
    return {
        "p1": {"full_name": "Exact Player", "position": "WR", "team": "SEA"},
        "p2": {"full_name": "Duplicate Player", "position": "RB", "team": "DEN"},
        "p3": {"full_name": "Duplicate Player", "position": "RB", "team": "LV"},
    }


def normalize(value):
    return "".join(character for character in str(value).lower() if character.isalnum())


def test_candidate_identity_accepts_direct_catalog_id():
    result = resolve_waiver_candidate_identity(
        {"player_id": "p1", "player": "Different Display", "position": "WR", "nfl_team": "SEA"},
        catalog(),
        normalize,
    )
    assert result["resolution_state"] == "RESOLVED"
    assert result["resolution_method"] == "DIRECT_SLEEPER_ID"
    assert result["resolved_player_id"] == "p1"


def test_candidate_identity_rejects_unresolved_ambiguous_and_conflicting_matches():
    unresolved = resolve_waiver_candidate_identity(
        {"player": "Partial", "position": "WR"}, catalog(), normalize
    )
    ambiguous = resolve_waiver_candidate_identity(
        {"player": "Duplicate Player", "position": "RB"}, catalog(), normalize
    )
    conflicting = resolve_waiver_candidate_identity(
        {"player": "Exact Player", "position": "RB", "nfl_team": "SEA"}, catalog(), normalize
    )
    assert (unresolved["resolution_state"], unresolved["blocker"]) == (
        "UNRESOLVED", "WAIVER_CANDIDATE_ID_UNRESOLVED"
    )
    assert (ambiguous["resolution_state"], ambiguous["blocker"]) == (
        "AMBIGUOUS", "WAIVER_CANDIDATE_ID_AMBIGUOUS"
    )
    assert (conflicting["resolution_state"], conflicting["blocker"]) == (
        "CONFLICTING", "WAIVER_CANDIDATE_ID_CONFLICTING"
    )


def test_catalog_identity_index_normalizes_once_and_preserves_duplicate_matches():
    from services.ux_evidence import build_waiver_catalog_name_index

    calls = []
    def counted_normalize(value):
        calls.append(value)
        return normalize(value)

    players = catalog()
    index = build_waiver_catalog_name_index(players, counted_normalize)
    catalog_normalization_count = len(calls)
    exact = resolve_waiver_candidate_identity(
        {"player": "Exact Player", "position": "WR", "nfl_team": "SEA"},
        players, counted_normalize, index,
    )
    ambiguous = resolve_waiver_candidate_identity(
        {"player": "Duplicate Player", "position": "RB"},
        players, counted_normalize, index,
    )

    assert catalog_normalization_count == len(players)
    assert len(calls) == catalog_normalization_count + 2
    assert exact["resolution_state"] == "RESOLVED"
    assert ambiguous["resolution_state"] == "AMBIGUOUS"


def test_candidate_identity_rejects_unknown_direct_id_and_team_conflict():
    unsupported = resolve_waiver_candidate_identity(
        {"player_id": "missing", "player": "Exact Player", "position": "WR"}, catalog(), normalize
    )
    team_conflict = resolve_waiver_candidate_identity(
        {"player": "Exact Player", "position": "WR", "nfl_team": "DEN"}, catalog(), normalize
    )
    assert unsupported["resolution_state"] == "UNSUPPORTED"
    assert unsupported["blocker"] == "WAIVER_CANDIDATE_ID_UNSUPPORTED"
    assert team_conflict["resolution_state"] == "CONFLICTING"


def test_mixed_identity_candidates_publish_only_resolved_unrostered_id_once():
    ownership = {**evidence("ownership"), "owned_player_ids": {"owned"}}
    availability = derived_waiver_availability(
        league_id="league-1",
        ownership=ownership,
        supported_player_ids={"available", "owned"},
        supported_positions={"WR"},
    )
    result = evaluate_waiver_availability(
        [
            {"player_id": "available", "position": "WR"},
            {"player_id": None, "position": "WR"},
            {"player_id": "owned", "position": "WR"},
            {"player_id": "available", "position": "WR"},
        ],
        ownership,
        availability,
    )
    assert result["allowed"] is True
    assert [candidate["player_id"] for candidate in result["candidates"]] == ["available"]


def test_published_candidates_are_limited_after_rostered_exclusion():
    ownership = {**evidence("ownership"), "owned_player_ids": {"rostered"}}
    availability = derived_waiver_availability(
        league_id="league-1",
        ownership=ownership,
        supported_player_ids={"rostered", "available"},
        supported_positions={"WR"},
    )
    evaluated = evaluate_waiver_availability(
        [
            {"player_id": "rostered", "position": "WR"},
            {"player_id": "available", "position": "WR"},
        ],
        ownership,
        availability,
    )
    assert [candidate["player_id"] for candidate in evaluated["candidates"][:1]] == ["available"]


def test_ownership_freshness_stale_blocks():
    now = datetime(2026, 9, 13, 12, tzinfo=timezone.utc)
    result = waiver_ownership_freshness(
        retrieved_at=(now - timedelta(seconds=3601)).isoformat(),
        now=now,
    )
    assert result["freshness_state"] == "STALE"
    assert result["blocker"] == "WAIVER_OWNERSHIP_STALE"
    assert result["allowed"] is False


def test_ownership_freshness_missing_timestamps_blocks():
    result = waiver_ownership_freshness()
    assert result["freshness_state"] == "BLOCKED"
    assert result["blocker"] == "WAIVER_RETRIEVED_AT_MISSING"
    result = waiver_ownership_freshness(source_record_time="2026-09-13T12:00:00+00:00")
    assert result["blocker"] == "WAIVER_RETRIEVED_AT_MISSING"


def test_retrieved_at_is_not_provider_source_time():
    result = waiver_ownership_freshness(
        source_record_time=None,
        retrieved_at="2026-09-13T12:00:00+00:00",
    )
    assert result["source_record_time"] is None
    assert result["age"] is not None
    assert result["freshness_state"] in {"FRESH", "STALE"}


def test_snapshot_fetched_at_is_not_provider_source_time():
    snapshot_fetched_at = "2026-09-13T12:00:00+00:00"
    result = waiver_ownership_freshness(
        source_record_time=None,
        retrieved_at=snapshot_fetched_at,
    )
    assert result["source_record_time"] is None
    assert result["retrieved_at"] == snapshot_fetched_at
    assert result["blocker"] != "WAIVER_SOURCE_TIMESTAMP_MISSING"


def test_missing_provider_source_time_does_not_block_publication():
    ownership = waiver_ownership_freshness(
        source_record_time=None,
        retrieved_at="2026-09-13T12:00:00+00:00",
        now=datetime(
            2026,
            9,
            13,
            12,
            5,
            0,
            tzinfo=timezone.utc,
        ),
    )
    eligibility = {
        **evidence("eligibility"),
        "eligible_player_ids": {"p1"},
    }
    result = evaluate_waiver_availability(
        [{"player_id": "p1"}],
        {**ownership, "owned_player_ids": set()},
        eligibility,
    )
    assert result["allowed"] is True
    assert [candidate["player_id"] for candidate in result["candidates"]] == ["p1"]


def test_active_template_explains_blocked_evidence():
    template = Environment(loader=FileSystemLoader(Path(__file__).parents[1] / "templates")).from_string(
        "{% extends 'waivers.html' %}"
    )
    rendered = template.render(
        title="Waivers",
        url_for=lambda endpoint, **kwargs: "#",
        ux_route_evidence=lambda page, count: {"fields": {}},
        recommendations=[],
        needs=[],
        vacancies=[],
        waiver_evidence={
            "allowed": False,
            "blockers": ["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"],
            "ownership": {"source": "Sleeper API", "freshness_state": "BLOCKED"},
            "eligibility": {"source": "local player catalog", "freshness_state": "UNAVAILABLE"},
        },
    )
    assert "Recommendations blocked" in rendered
    assert "Sleeper API" in rendered
    assert "WAIVER_OWNERSHIP_RETRIEVAL_FAILED" in rendered


def render_waivers(**overrides):
    template = Environment(loader=FileSystemLoader(Path(__file__).parents[1] / "templates")).from_string(
        "{% extends 'waivers.html' %}"
    )
    context = {
        "title": "Waivers",
        "url_for": lambda endpoint, **kwargs: "#",
        "ux_route_evidence": lambda page, count: {"fields": {}},
        "recommendations": [],
        "preliminary_suggestions": [],
        "monitor_candidates": [],
        "health_excluded_diagnostics": {"excluded_count": 0, "reason_counts": {}, "source_freshness_counts": {}},
        "informational_candidates": [],
        "needs": [],
        "vacancies": [],
        "roster": [{"player": "Current Player", "position": "WR"}],
        "grades": {"WR": "B"},
        "wda_roster": [{"player_id": "roster-current", "player": "Current Player", "position": "WR", "projection": 100.0}],
        "wda_candidates": [{"player": "Waiver Candidate", "position": "WR", "projection": 120.0, "need": 1, "recommendation_state": "ACTIONABLE", "recommendation_blockers": []}],
        "waiver_evidence": {
            "allowed": True, "blockers": [], "ranking_confidence": "VERIFIED",
            "ownership": {"source": "Sleeper API", "freshness_state": "FRESH"},
            "eligibility": {"source": "local player catalog", "freshness_state": "FRESH"},
        },
    }
    context.update(overrides)
    return template.render(**context)


def preliminary_candidate(**overrides):
    candidate = {
        "player_id": "sleeper-preliminary",
        "player": "Healthy Candidate",
        "position": "WR",
        "recommendation_state": "PRELIMINARY_SUGGESTION",
        "recommendation_blockers": ["WAIVER_RANKING_SOURCE_UNVERIFIED"],
        "evidence_context": {"health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API", "opportunity": {"state": "AVAILABLE", "reason": "Supported informational opportunity."}, "evidence_coverage": {"label": "Two-week comparison available"}},
        "recent_production": {"state": "AVAILABLE", "rows": []},
        "snap_share": {"state": "UNAVAILABLE", "rows": []},
        "opportunity_metrics": {"state": "AVAILABLE", "rows": []},
        "player_comparison": {"status": "UNAVAILABLE", "summary": [], "what_changed": {"changes": []}, "sample": {"weeks": 0}, "freshness": {"state": "UNAVAILABLE"}},
    }
    candidate.update(overrides)
    return candidate


def test_decision_assistant_dropdown_lists_rostered_players():
    candidate = preliminary_candidate()
    roster_player = {"player_id": "roster-current", "player": "Current Player", "position": "WR", "projection": 100.0}
    rendered = render_waivers(roster=[roster_player], wda_roster=[roster_player], preliminary_suggestions=[candidate], wda_candidates=[candidate])
    assert 'id="wda-player-select"' in rendered
    assert '<option value="roster-current" data-player-id="roster-current" selected>Current Player (WR)</option>' in rendered
    assert "Choose a preliminary candidate" not in rendered
    assert 'id="wda-candidates-data"' not in rendered


def test_ranking_review_separates_pending_checks_from_started_game_records():
    source = {"horizons": {"this_week": {"state": "AVAILABLE", "ranks": {}, "diagnostics": [{"player": "Thursday Player", "classification": "CONFIRMED_STARTED_GAME", "reason": "Game already started", "raw_ecr": 10, "source_date": "2026-10-03", "raw_kickoff": 1790900100}, {"player": "Active Pending Player", "classification": "PENDING_VERIFICATION", "reason": "KICKOFF_CURRENT_TEAM_NOT_SUPPLIED", "raw_ecr": 100, "sleeper_check": {"team": None, "status": "Active", "injury_status": None}}]}}}
    rendered = render_waivers(ranking_source=source)
    assert "Pending verification (1)" in rendered
    assert "Confirmed source/timing exclusions (1)" in rendered
    assert 'id="this_week-confirmed-exclusions"' in rendered
    assert "None listed; not an injury exclusion" in rendered
    assert "Eligible unrostered players remain available for long-term review" in rendered


def test_decision_assistant_blocked_when_evidence_blocked():
    rendered = render_waivers(waiver_evidence={
        "allowed": False, "blockers": ["WAIVER_OWNERSHIP_RETRIEVAL_FAILED"],
        "ownership": {"source": "Sleeper API", "freshness_state": "BLOCKED"},
        "eligibility": {"source": "local player catalog", "freshness_state": "UNAVAILABLE"},
    })
    assert "DECISION ASSISTANT BLOCKED" in rendered
    assert "WAIVER_OWNERSHIP_RETRIEVAL_FAILED" in rendered
    assert 'id="wda-player-select"' not in rendered


def test_decision_assistant_unavailable_when_no_preliminary_candidate_exists():
    rendered = render_waivers(preliminary_suggestions=[], wda_candidates=[])
    assert "MOVE CHECKER UNAVAILABLE" in rendered
    assert 'id="wda-player-select"' not in rendered


def test_decision_assistant_states_use_potential_upgrade_wording():
    candidate = preliminary_candidate()
    rendered = render_waivers(preliminary_suggestions=[candidate], wda_candidates=[candidate])
    assert "These are players to review, not automatic add or drop calls." in rendered
    assert "POTENTIAL UPGRADE" not in rendered


def test_waiver_page_discloses_consensus_role_and_faab_boundary():
    candidate = preliminary_candidate()
    rendered = render_waivers(preliminary_suggestions=[candidate], wda_candidates=[candidate])
    role = rendered[rendered.index('id="waiver-consensus-role"'):]
    assert "orders same-position options and drives the current-week roster comparison" in role
    assert "never converted to points, never compared across positions, and never a FAAB value" in role
    assert "consensus ranks are informational only" not in rendered
    assert "Consensus remains informational only" not in rendered
    assert rendered.count('id="waiver-faab-disclosure"') == 1
    assert "Advanced FAAB valuation is not yet supported." in rendered


def test_waiver_page_renders_action_before_diagnostics_and_separates_horizons():
    candidate = preliminary_candidate(
        candidate_disposition="PRELIMINARY_SUGGESTION",
        acquisition_evaluation={
            "action": "CONSIDER", "evidence_relevance": "MEANINGFUL_COMPARISON", "horizon": "IMMEDIATE", "would_start": "YES",
            "affected_slot": "WR", "roster_fit": "Could fill a supported WR starter-slot shortage; no points improvement is projected.",
            "suggested_drop": {"state": "UNAVAILABLE", "reason": "No supported drop comparison."},
            "reasons": ["One required WR starter slot is uncovered."], "risks": ["Expected role unavailable."],
            "confidence_rationale": "Preliminary roster-fit evidence only.",
            "faab": {"state": "UNAVAILABLE", "rationale": "No supported valuation."},
        },
    )
    rendered = render_waivers(preliminary_suggestions=[candidate], wda_candidates=[candidate])

    positions = [rendered.index(marker) for marker in (
        'id="waiver-title"', 'id="waiver-verdict"', 'id="waiver-priority-moves"', 'id="waiver-hold-positions"',
        'id="waiver-alternatives"', 'id="your-waiver-decisions"', 'id="waiver-player-lookup"',
        '<details class="manager-waiver" id="waiver-data-details">',
        'id="best-waiver-moves-title"', 'id="waiver-decision-assistant"', 'id="selected-waiver-primary"',
        'id="waiver-what-changed-title"', '<details class="waiver-card" id="waiver-diagnostics">',
        'id="waiver-evidence-methodology"',
    )]
    assert positions == sorted(positions)
    assert rendered.count('class="waiver-verdict"') == 1
    assert "YOUR WAIVER PLAN" in rendered
    assert "Best Waiver Moves for Your Team" not in rendered
    assert "Player-to-Roster Checks" in rendered
    assert 'data-acquisition-action="CONSIDER"' in rendered
    assert 'name="wda-focus" value="this_week"' in rendered and 'name="wda-focus" value="rest_of_season"' in rendered
    assert "url.searchParams.set('player_id', selectionControl.value)" in rendered
    assert "url.searchParams.set('focus'" in rendered
    assert '<details class="waiver-card" id="waiver-evidence-methodology">' in rendered


def test_selected_production_check_faab_line_follows_the_comparison_without_a_provisional_band():
    rendered = render_waivers(
        preliminary_suggestions=[{"player_id": "candidate", "player": "Brian Robinson Jr.", "position": "RB", "recommendation_state": "PRELIMINARY_SUGGESTION"}],
        selected_player={"player_id": "selected", "player": "Mike Evans", "position": "WR"},
        selected_focus="this_week",
        selected_result={
            "decision": "ADD", "evidence_level": "PRELIMINARY", "roster_effect": "Improves the supported roster.",
            "comparison_summary": {"candidate_average": 15.13, "selected_average": 11.13, "sample_size": 3, "weeks": [{"season": 2026, "week": week} for week in (2, 3, 4)], "freshness_states": ["FRESH"], "sources": ["automated:nflverse"], "retrieved_at": ["2026-10-06T04:50:51Z"], "disclosure": "Historical evidence, not a forecast."},
            "suggested_drop": {"player": "Mike Evans", "reason": "Selected player is a safe drop."},
            "reasons": ["Supported comparison favors the candidate."], "concerns": ["Role duration unavailable."],
            "faab": {"state": "PROVISIONAL", "low": 1, "high": 3, "remaining": 79, "category": "FLEX_CHALLENGER", "rationale": "Provisional only."},
            "missing_evidence": ["expected role", "duration"],
        },
        selected_comparisons=[{"player_id": "candidate", "player": "Brian Robinson Jr.", "selected_comparison": {"decision": "ADD", "roster_effect": "Improves the supported roster.", "comparison_summary": {"disclosure": "Historical evidence."}}}],
    )

    observed = rendered.index("Observed comparison:")
    suggested = rendered.index('<p class="selected-faab">')
    depth = rendered.index("Sleeper depth chart:")
    assert observed < suggested < depth
    # Without the shared decision's release authority the check's own band and drop are never shown as a claim.
    assert "FAAB:</strong> Not suggested by this informational check.</p>" in rendered
    assert "provisional ·" not in rendered and "→ DROP" not in rendered and "Suggested drop:</strong> None from this informational check." in rendered


def test_pagewide_best_moves_hides_team_need_only_candidate():
    candidate = preliminary_candidate(
        acquisition_evaluation={
            "action": "NO_RECOMMENDATION", "evidence_relevance": "SCREENING_ONLY",
            "horizon": "UNAVAILABLE", "roster_fit": "Addresses a generic depth need only.",
            "faab": {"state": "UNAVAILABLE", "category": "UNAVAILABLE", "rationale": "No bid."},
        },
    )
    rendered = render_waivers(preliminary_suggestions=[candidate], wda_candidates=[])
    best_moves = rendered[rendered.index('id="best-waiver-moves"'):rendered.index('id="waiver-decision-assistant"')]

    assert "NO ACTIONABLE WAIVER PRIORITY" in best_moves
    assert "Team need, health, eligibility, rank, projection, and snap share alone are screening signals." in best_moves
    assert "Healthy Candidate" not in best_moves
    assert 'data-acquisition-action="NO_RECOMMENDATION"' not in best_moves


def test_pagewide_best_move_shows_free_news_and_depth_as_informational():
    candidate = preliminary_candidate(
        acquisition_evaluation={
            "action": "CONSIDER", "evidence_relevance": "DIRECTIONAL_SIGNAL", "horizon": "UNAVAILABLE",
            "roster_fit": "Current opportunity signal merits review.", "suggested_drop": {"reason": "No drop."},
            "reasons": ["Fresh matched opportunity change."], "risks": ["Role duration unavailable."],
            "confidence_rationale": "PRELIMINARY.", "faab": {"state": "NO_BID", "category": "NONE", "rationale": "No bid."},
        },
        sleeper_depth_chart={"state": "AVAILABLE", "team": "ATL", "position": "RB", "order": 2, "retrieved_at": COMPARISON_NOW, "decision_effect": "SCREENING_ONLY"},
        player_news={"state": "AVAILABLE", "freshness_state": "UNVERIFIED", "decision_effect": "INFORMATIONAL_ONLY", "articles": [{"headline": "Current player report", "description": "Dated report text.", "published_at": COMPARISON_NOW, "url": "https://espn.example/news"}], "blockers": []},
    )
    rendered = render_waivers(preliminary_suggestions=[candidate], selected_comparisons=[])
    best_moves = rendered[rendered.index('id="best-waiver-moves"'):rendered.index('id="waiver-decision-assistant"')]

    assert "Current player report" in best_moves
    assert "Dated report text." in best_moves
    assert "ATL RB · order 2" in best_moves
    assert "freshness unverified, informational only" in best_moves
    assert "screening context only" in best_moves


def test_decision_assistant_informational_disclosure_present():
    candidate = preliminary_candidate()
    rendered = render_waivers(preliminary_suggestions=[candidate], wda_candidates=[candidate])
    assert "same position" in rendered
    assert 'id="preliminary-candidates-title"' not in rendered


def test_waiver_page_removes_unreachable_client_renderer_and_json_islands():
    candidates = [preliminary_candidate(player_id=f"candidate-{index}", player=f"Candidate {index}") for index in range(14)]
    roster_player = {"player_id": "roster-current", "player": "Current Player", "position": "WR", "projection": 100.0}
    rendered = render_waivers(wda_roster=[roster_player], preliminary_suggestions=candidates, wda_candidates=candidates, selected_player={**roster_player, "valid": True})
    for island in ("wda-roster-data", "wda-candidates-data", "wda-balance-data", "wda-grades-data"):
        assert f'id="{island}"' not in rendered
    assert 'type="application/json"' not in rendered
    for dead in ("candidateData", "balanceData", "rosterData", "renderCandidates", "var pageSize", 'aria-label="Previous candidates"', "samePosition || flexCandidate", 'id="waiver-board"'):
        assert dead not in rendered
    scripts = re.findall(r"<script>(.*?)</script>", rendered, re.S)
    assert len(scripts) == 2
    assert [script.count("return;") for script in scripts] == [1, 0]
    assert "if (!input || !empty) return;" in scripts[0]
    assert "window.location.assign(url.toString());" in scripts[1]
    assert '<option value="roster-current" data-player-id="roster-current" selected>Current Player (WR)</option>' in rendered


def test_decision_assistant_never_uses_authoritative_drop_or_keep_wording():
    rendered = render_waivers()
    assert "DROP PLAYER" not in rendered
    assert "KEEP PLAYER" not in rendered
    assert "meaningful improvement" not in rendered


def test_decision_assistant_projection_zero_treated_as_missing():
    from owner_operations import wda_projection_or_none
    assert wda_projection_or_none(0.0) is None
    assert wda_projection_or_none(None) is None
    assert wda_projection_or_none(18.4) == 18.4


def test_waiver_roster_comparison_uses_matched_weeks_and_preserves_zero():
    from owner_operations import waiver_roster_comparison
    def player(points):
        return {"position": "WR", "recent_production": {"state": "AVAILABLE", "rows": [{"season": 2026, "week": week, "fantasy_points_ppr": value, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"} for week, value in points]}}
    result = waiver_roster_comparison(player([(1, 30), (2, 0), (3, 20)]), player([(2, 10), (3, 5)]))
    assert result["state"] == "PRELIMINARY"
    assert result["weeks"] == [{"season": 2026, "week": 2}, {"season": 2026, "week": 3}]
    assert result["candidate_average"] == 10
    assert result["roster_average"] == 7.5
    assert result["difference"] == 2.5
    assert result["decision_effect"] == "INFORMATIONAL_ONLY"
    assert waiver_roster_comparison(player([(1, 10)]), player([(2, 5)]))["state"] == "UNAVAILABLE"
    stale = player([(1, 10)])
    stale["recent_production"]["rows"][0]["freshness_state"] = "STALE"
    assert waiver_roster_comparison(stale, player([(1, 5)]))["state"] == "UNAVAILABLE"
    assert waiver_roster_comparison(player([(1, 10), (1, 20)]), player([(1, 5)]))["state"] == "UNAVAILABLE"


def test_live_faab_balance_and_provisional_bid_preserve_actual_budget():
    from owner_operations import waiver_faab_balance, waiver_provisional_bid
    league = {"settings": {"waiver_type": 2, "waiver_budget": 100}}
    users = [{"user_id": "owner", "is_owner": True}]
    rosters = [{"owner_id": "owner", "roster_id": 1, "settings": {"waiver_budget_used": 21}}]
    balance = waiver_faab_balance(league, users, rosters)
    assert balance["remaining"] == 79
    guidance = {"authority": "PROVISIONAL", "this_week": {"action": "REVIEW_ADD"}, "rest_of_season": {"action": "REVIEW_ADD"}}
    bid = waiver_provisional_bid(guidance, balance, False)
    assert (bid["low"], bid["high"]) == (1, 3)
    assert bid["state"] == "PROVISIONAL"
    assert waiver_provisional_bid(guidance, {"state": "UNAVAILABLE"}, False)["high"] is None
    assert waiver_provisional_bid(guidance, {"state": "AVAILABLE", "remaining": 0}, False)["high"] is None
    assert waiver_provisional_bid(guidance, {"state": "AVAILABLE", "remaining": 1}, True)["high"] == 1
    rosters[0]["settings"]["waiver_budget_used"] = 101
    assert waiver_faab_balance(league, users, rosters)["remaining"] is None
    rosters[0]["settings"] = {}
    assert waiver_faab_balance(league, users, rosters)["remaining"] is None
    assert waiver_faab_balance(league, users + users, rosters)["remaining"] is None
    assert waiver_faab_balance({}, users, rosters)["state"] == "NOT_APPLICABLE"


def test_provisional_waiver_guidance_separates_weekly_and_season_decisions():
    from owner_operations import waiver_move_guidance
    def production(points):
        return {"state": "AVAILABLE", "rows": [{"season": 2026, "week": index + 1, "fantasy_points_ppr": value, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"} for index, value in enumerate(points)]}
    candidate = preliminary_candidate(recent_production=production([8, 15, 18]))
    candidate["evidence_context"].update(ownership_state="VERIFIED", eligibility_state="VERIFIED")
    roster_player = {"player_id": "roster", "player": "Bench Player", "position": "WR", "is_starter": False, "recent_production": production([10, 10, 10])}
    guidance = waiver_move_guidance(candidate, roster_player)
    assert guidance["authority"] == "PROVISIONAL"
    assert guidance["this_week"]["action"] == "MONITOR"
    assert guidance["rest_of_season"]["action"] == "MONITOR"
    assert "duration are unavailable" in guidance["rest_of_season"]["reason"]
    assert "No drop suggestion is supported" in guidance["drop_review"]
    assert guidance["faab"] is None
    roster_player["is_starter"] = True
    assert "No drop is supported" in waiver_move_guidance(candidate, roster_player)["drop_review"]
    candidate["recent_production"] = production([30, 20, 0])
    guidance = waiver_move_guidance(candidate, roster_player)
    assert guidance["this_week"]["action"] == "MONITOR"
    assert guidance["rest_of_season"]["action"] == "MONITOR"
    candidate["recent_production"] = production([0, 0, 0])
    guidance = waiver_move_guidance(candidate, roster_player)
    assert guidance["this_week"]["action"] == "KEEP"
    assert guidance["rest_of_season"]["action"] == "MONITOR"


def test_waiver_recent_production_prefers_gsis_identity(monkeypatch):
    observed = {}

    def fake_reader(connection, **kwargs):
        observed.update(kwargs)
        return {"state": "AVAILABLE", "rows": [{"week": 3, "fantasy_points_ppr": 14.8}]}

    monkeypatch.setattr("owner_operations.read_player_production", fake_reader)
    result = waiver_recent_production(
        object(),
        {"player_id": "5045", "sleeper_gsis_id": "00-0034348", "position": "WR"},
        2026,
    )
    assert observed["player_id"] == "00-0034348"
    assert result["state"] == "AVAILABLE"


def test_waiver_recent_production_drops_rows_when_reader_is_blocked(monkeypatch):
    monkeypatch.setattr(
        "owner_operations.read_player_production",
        lambda connection, **kwargs: {"state": "BLOCKED", "rows": [{"week": 3, "fantasy_points_ppr": None}], "blockers": ["PLAYER_WEEK_PRODUCTION_VALUE_UNAVAILABLE"]},
    )
    result = waiver_recent_production(object(), {"player_id": "00-1", "position": "WR"}, 2026)
    assert result["state"] == "BLOCKED"
    assert result["rows"] == []


def test_waiver_candidate_context_reuses_need_and_discloses_projection_only_drop():
    context = waiver_candidate_context(
        {"player": "Add", "position": "WR", "projection": 120.0, "recent_production": {"state": "AVAILABLE"}},
        [{"player": "Roster WR", "position": "WR", "projection": 90.0}],
        {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": ["2 WR option(s) are available against a depth target of 4."]}},
        "VERIFIED",
    )
    assert context["roster_fit"]["label"] == "improves depth"
    assert context["suggested_drop"]["state"] == "UNAVAILABLE"
    assert "No supported ADD/DROP conclusion" in context["suggested_drop"]["reason"]
    assert context["confidence"] == "preliminary observed production evidence; not a forecast"


def test_waiver_candidate_context_preserves_unavailable_news_and_role_reasons():
    context = waiver_candidate_context(
        {"player": "Add", "position": "TE", "recent_production": {"state": "UNAVAILABLE"}},
        [],
        {"TE": {"state": "BLOCKED"}},
        "UNVERIFIED",
    )
    assert "no verified player-news source" in context["news"]["reason"]
    assert "no verified role contract" in context["role"]["reason"]
    assert "No supported ADD/DROP conclusion" in context["suggested_drop"]["reason"]


def test_waiver_candidate_context_states_preserve_identity_and_source_limits():
    identity_limited = waiver_candidate_context({"player": "A", "position": "WR", "projection": 100.0}, [], {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": []}}, "UNVERIFIED")
    assert identity_limited["context_state"] == "PARTIAL_CONTEXT"

    source_limited = waiver_candidate_context({"player": "B", "position": "WR", "opportunity_player_id": "gsis-b", "projection": None}, [], {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": []}}, "UNVERIFIED")
    assert source_limited["context_state"] == "SOURCE_LIMITED"

    full = waiver_candidate_context({"player": "C", "position": "WR", "opportunity_player_id": "gsis-c", "opportunity_metrics": {"state": "AVAILABLE", "rows": [{"target_share": 0.2, "carry_share": 0.1, "touch_share": 0.15}]}, "recent_production": {"state": "AVAILABLE"}}, [], {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": []}}, "VERIFIED")
    assert full["context_state"] == "FULL_CONTEXT"


def test_identity_limited_candidate_with_projection_emits_partial_context():
    result = waiver_candidate_context(
        {"player": "Projection Candidate", "position": "WR", "projection": 120.0},
        [],
        {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": ["Depth target is unmet."]}},
        "UNVERIFIED",
    )
    assert result["context_state"] == "PARTIAL_CONTEXT"
    assert "roster fit" in result["context_reason"]


def test_identity_limited_candidate_without_non_opportunity_evidence_remains_identity_limited():
    result = waiver_candidate_context(
        {"player": "Unknown Candidate", "position": "WR"},
        [],
        {"WR": {"state": "BLOCKED"}},
        "UNVERIFIED",
    )
    assert result["context_state"] == "IDENTITY_LIMITED"


def current_sleeper_health(status):
    return {
        "health_status_available": True,
        "injury_status": status,
        "injury_source": "Sleeper API",
        "health_fetched_at": datetime.now(timezone.utc).isoformat(),
        "health_freshness_state": "FRESH",
    }


def test_waiver_candidate_context_surfaces_existing_contract_states():
    result = waiver_candidate_context(
        {"player": "Healthy Add", "position": "WR", "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", **current_sleeper_health("Healthy")},
        [],
        {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": []}},
        "UNVERIFIED",
    )
    assert result["ownership_state"] == "VERIFIED"
    assert result["eligibility_state"] == "VERIFIED"
    assert result["health_state"] == "HEALTHY"


@pytest.mark.parametrize("status", ["IR", "Injured Reserve", "Injured Reserve - Designated for Return"])
def test_waiver_candidate_context_preserves_injured_reserve_state(status):
    result = waiver_candidate_context(
        current_sleeper_health(status), [], {}, "UNVERIFIED"
    )
    assert result["health_state"] == "IR"
    assert result["health_source"] == "Sleeper API"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("Questionable", "QUESTIONABLE"),
        ("Doubtful", "DOUBTFUL"),
        ("Out", "OUT"),
        ("Suspended", "UNAVAILABLE"),
        ("PUP", "UNAVAILABLE"),
        ("Active", "HEALTHY"),
        ("Healthy", "HEALTHY"),
        ("Healthy / Not listed", "UNAVAILABLE"),
    ],
)
def test_waiver_candidate_context_preserves_supported_live_health_mappings(status, expected):
    result = waiver_candidate_context(
        current_sleeper_health(status), [], {}, "UNVERIFIED"
    )
    assert result["health_state"] == expected


def _waiver_gate_candidate(status="Active"):
    from owner_operations import _waiver_candidate_health
    candidate = _waiver_candidate_health(
        {"injury_status": status}, datetime.now(timezone.utc).isoformat(), True
    )
    candidate.update(
        ownership_state="VERIFIED",
        eligibility_state="VERIFIED",
        player_id="sleeper-1",
        identity_resolution={"resolution_state": "RESOLVED", "resolution_method": "DIRECT_SLEEPER_ID"},
        opportunity_player_id="gsis-1",
        opportunity_identity_state="RESOLVED",
        opportunity_metrics={"state": "AVAILABLE", "rows": [{"week": 3, "target_share": 0.2}]},
    )
    return candidate


def test_waiver_recommendation_gate_keeps_verified_rank_preliminary():
    from owner_operations import waiver_candidate_recommendation_state
    candidate = _waiver_gate_candidate("Active")

    assert candidate["health_freshness_state"] == "FRESH"
    assert waiver_candidate_recommendation_state(candidate, "VERIFIED")["recommendation_state"] == "PRELIMINARY_SUGGESTION"
    assert waiver_candidate_recommendation_state(candidate, "UNVERIFIED")["recommendation_state"] == "PRELIMINARY_SUGGESTION"


@pytest.mark.parametrize("status", ["IR", "Injured Reserve", "Questionable", "Doubtful", "Out"])
def test_waiver_recommendation_gate_blocks_non_actionable_health(status):
    from owner_operations import waiver_candidate_recommendation_state
    assert waiver_candidate_recommendation_state(_waiver_gate_candidate(status), "VERIFIED")["recommendation_state"] == "NON_ACTIONABLE_HEALTH"


@pytest.mark.parametrize("status", [None, "Suspended", "PUP", "Inactive", "Practice Squad"])
def test_waiver_recommendation_gate_fails_closed_for_unverified_health(status):
    from owner_operations import _waiver_candidate_health, waiver_candidate_recommendation_state
    record = {"injury_status": status} if status is not None else {}
    candidate = _waiver_candidate_health(record, datetime.now(timezone.utc).isoformat(), True)
    candidate.update(ownership_state="VERIFIED", eligibility_state="VERIFIED")
    assert waiver_candidate_recommendation_state(candidate, "VERIFIED")["recommendation_state"] == "HEALTH_UNVERIFIED"


def test_preliminary_suggestion_requires_stable_identity_and_supported_evidence():
    from owner_operations import waiver_candidate_recommendation_state
    unresolved = _waiver_gate_candidate("Healthy")
    unresolved["identity_resolution"] = {"resolution_state": "UNRESOLVED"}
    assert waiver_candidate_recommendation_state(unresolved, "UNVERIFIED")["candidate_disposition"] == "HEALTH_BLOCKED"

    zero_only = _waiver_gate_candidate("Healthy")
    zero_only["recent_production"] = {"state": "UNAVAILABLE", "rows": []}
    zero_only["opportunity_metrics"] = {"state": "UNAVAILABLE", "rows": []}
    zero_only["snap_share"] = {"state": "UNAVAILABLE", "rows": []}
    zero_only["projection"] = 0.0
    zero_only["projection_retrieved_at"] = datetime.now(timezone.utc).isoformat()
    zero_only["evidence_context"] = {"roster_fit": {"state": "BLOCKED"}}
    gate = waiver_candidate_recommendation_state(zero_only, "UNVERIFIED")
    assert gate["candidate_disposition"] == "HEALTH_BLOCKED"
    assert "WAIVER_CANDIDATE_EVIDENCE_UNAVAILABLE" in gate["recommendation_blockers"]


def test_waiver_recommendation_gate_rejects_stale_and_contradictory_health():
    from owner_operations import _waiver_candidate_health, waiver_candidate_recommendation_state
    candidate = _waiver_gate_candidate("Healthy")
    candidate["health_freshness_state"] = "STALE"
    assert waiver_candidate_recommendation_state(candidate, "VERIFIED")["recommendation_state"] == "HEALTH_UNVERIFIED"

    stale_source = _waiver_candidate_health(
        {"injury_status": "Active"}, "2026-09-01T00:00:00+00:00", True
    )
    assert stale_source["health_freshness_state"] == "STALE"
    assert waiver_candidate_recommendation_state(stale_source, "VERIFIED")["recommendation_state"] == "HEALTH_UNVERIFIED"
    stale_context = waiver_candidate_context(stale_source, [], {}, "VERIFIED")
    assert stale_context["health_state"] == "UNAVAILABLE"
    assert stale_context["health_freshness_state"] == "STALE"
    assert stale_context["health_source"] == "Sleeper API"

    contradictory = _waiver_candidate_health(
        {"injury_status": "IR", "status": "Active"}, datetime.now(timezone.utc).isoformat(), True
    )
    contradictory.update(ownership_state="VERIFIED", eligibility_state="VERIFIED")
    assert contradictory["health_blocker"] == "WAIVER_HEALTH_STATUS_CONTRADICTORY"
    assert waiver_candidate_recommendation_state(contradictory, "VERIFIED")["recommendation_state"] == "HEALTH_UNVERIFIED"


def test_local_healthy_not_listed_placeholder_cannot_authorize_waiver_health():
    from owner_operations import _waiver_candidate_health
    candidate = _waiver_candidate_health(
        {"injury_status": "Healthy / Not listed"}, datetime.now(timezone.utc).isoformat(), True
    )
    assert candidate["health_status_available"] is False
    assert candidate["health_blocker"] == "WAIVER_HEALTH_STATUS_UNSUPPORTED"


def test_waiver_candidate_context_does_not_trust_local_healthy_placeholder():
    result = waiver_candidate_context(
        {"injury_status": "Healthy / Not listed"}, [], {}, "UNVERIFIED"
    )
    assert result["health_state"] == "UNAVAILABLE"
    assert result["health_source"] == "UNAVAILABLE"


@pytest.mark.parametrize(
    ("catalog_record", "identity_resolved"),
    [
        ({}, True),
        ({"injury_status": "IR"}, False),
        ({"injury_status": "IR", "status": "Active"}, True),
        ({"injury_status": "Practice Squad"}, True),
    ],
)
def test_waiver_candidate_health_fails_closed(catalog_record, identity_resolved):
    from owner_operations import _waiver_candidate_health
    candidate = _waiver_candidate_health(catalog_record, "retrieved-at", identity_resolved)
    context = waiver_candidate_context(candidate, [], {}, "UNVERIFIED")
    assert candidate["health_status_available"] is False
    assert context["health_state"] == "UNAVAILABLE"
    assert context["health_source"] == "UNAVAILABLE"


def test_waiver_template_collapses_repeated_limitations():
    rendered = render_waivers(
        preliminary_suggestions=[{
            "player_id": "sleeper-healthy",
            "player": "Healthy Candidate",
            "position": "WR",
            "recommendation_state": "PRELIMINARY_SUGGESTION",
            "ownership_state": "VERIFIED",
            "eligibility_state": "VERIFIED",
            "health_fetched_at": COMPARISON_NOW,
            "evidence_context": {"health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API", "opportunity": {"state": "AVAILABLE", "reason": "Targets: 7."}, "opportunity_strength": {"state": "LIMITED"}, "usage_stability": {"state": "STABLE"}, "opportunity_trend": {"state": "STABLE", "drivers": []}, "evidence_coverage": {"label": "Two-week comparison available"}, "ranking": {"state": "UNVERIFIED"}},
            "recent_production": {"state": "UNAVAILABLE", "rows": []},
            "snap_share": {"state": "UNAVAILABLE", "rows": [], "blockers": ["SNAP_SHARE_READER_NO_ROWS"]},
            "opportunity_metrics": {"state": "AVAILABLE", "rows": []},
            "player_comparison": {"status": "UNAVAILABLE", "summary": [], "what_changed": {"changes": []}, "sample": {"weeks": 0}, "freshness": {"state": "UNAVAILABLE"}, "limitations": []},
        }],
        waiver_opportunity_status={"state": "PRELIMINARY", "impact": "research only", "candidate_count": 1},
        wda_candidates=[{"player_id": "sleeper-healthy", "player": "Healthy Candidate", "position": "WR", "recommendation_state": "PRELIMINARY_SUGGESTION", "recommendation_blockers": []}],
    )
    assert "What Changed" in rendered
    assert "Evidence limitations" in rendered
    assert "Role:</strong>" not in rendered
    assert "Duration:</strong>" not in rendered
    assert "Latest News:</strong>" not in rendered
    assert "Ranking:</strong>" not in rendered
    assert rendered.count("Role classification unavailable") == 1
    assert rendered.count("Opportunity duration unavailable") == 1
    assert rendered.count("Latest news unavailable") == 1
    assert rendered.count("Ranking authority unavailable") == 1
    assert rendered.count("Advanced FAAB valuation is not yet supported") == 2


def test_fresh_opportunity_panel_is_informational_without_refresh_blocker():
    rendered = render_waivers(
        waiver_opportunity_status={"state": "PRELIMINARY", "impact": "Research only; no ranking, FAAB, or ADD/DROP authority.", "candidate_count": 1},
        opportunity_view={"current": {"authoritative": False, "recommendation_impact": "Opportunity evidence cannot support a recommendation until refreshed and verified."}},
        preliminary_suggestions=[{"player_id": "sleeper-1", "player": "Fresh Candidate", "position": "WR", "recommendation_state": "PRELIMINARY_SUGGESTION", "evidence_context": {"health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API", "opportunity": {"state": "AVAILABLE", "reason": "Fresh published rows are available."}, "evidence_coverage": {"label": "Two-week comparison available"}}}],
        wda_candidates=[{"player_id": "sleeper-1", "player": "Fresh Candidate", "position": "WR", "recommendation_state": "PRELIMINARY_SUGGESTION", "recommendation_blockers": []}],
    )
    assert "Fresh published opportunity evidence is available for informational research (1 candidates)." in rendered
    assert "does not authorize ranking, FAAB, or ADD/DROP conclusions" in rendered
    assert "until refreshed and verified" not in rendered


def test_stale_opportunity_panel_preserves_stale_blocker():
    rendered = render_waivers(
        waiver_opportunity_status={"state": "STALE", "impact": "Published opportunity evidence is stale and is not presented as current.", "blocker": "OPPORTUNITY_DATA_STALE"},
    )
    assert "STALE: Published opportunity evidence is stale" in rendered
    assert "OPPORTUNITY_DATA_STALE" in rendered
    assert "PRELIMINARY: Fresh published opportunity evidence" not in rendered


def test_waiver_snap_share_is_display_only_and_has_owner_approved_window():
    result = waiver_snap_share(None, {}, 2026)
    assert result["state"] == "UNAVAILABLE"
    assert result["authority_state"] == "INFORMATIONAL_ONLY"
    assert result["decision_effect"] == "NONE"
    assert result["display_max_age_seconds"] == 86400


def test_waiver_snap_share_retains_stale_observation_for_display(monkeypatch):
    monkeypatch.setattr(
        "owner_operations.read_snap_share",
        lambda connection, **kwargs: {"state": "STALE", "rows": [{"week": 1, "snap_share": 0.75, "freshness_state": "STALE"}], "blockers": ["SNAP_SHARE_EVIDENCE_STALE"]},
    )
    result = waiver_snap_share(object(), {"opportunity_player_id": "gsis-1"}, 2026)
    assert result["state"] == "STALE"
    assert result["rows"][0]["snap_share"] == 0.75
    assert result["decision_effect"] == "NONE"
    assert result["authority_state"] == "INFORMATIONAL_ONLY"


def test_waiver_candidate_context_exposes_raw_opportunity_metrics_without_thresholds():
    context = waiver_candidate_context(
        {"player": "Add", "position": "WR", "projection": 120.0, "recent_production": {"state": "AVAILABLE"}, "snap_share": {"state": "AVAILABLE", "rows": [{"snap_share": 0.75}]}},
        [],
        {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": []}},
        "VERIFIED",
    )
    assert context["snap_share"]["state"] == "AVAILABLE"
    assert "High snap" not in str(context)


def test_waiver_candidate_context_describes_evidence_coverage_without_duration_prediction():
    one_week = waiver_candidate_context(
        {"player": "Add", "position": "WR", "opportunity_player_id": "gsis-1", "opportunity_metrics": {"state": "AVAILABLE", "rows": [{"week": 1, "target_share": 0.2}]}, "recent_production": {"state": "AVAILABLE"}},
        [],
        {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": []}},
        "VERIFIED",
    )
    two_week = waiver_candidate_context(
        {"player": "Add", "position": "WR", "opportunity_player_id": "gsis-1", "opportunity_metrics": {"state": "AVAILABLE", "rows": [{"week": 1, "target_share": 0.1}, {"week": 2, "target_share": 0.2}]}, "recent_production": {"state": "AVAILABLE"}},
        [],
        {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": []}},
        "VERIFIED",
    )
    assert one_week["evidence_coverage"]["label"] == "Week 1 evidence available; one observation only"
    assert two_week["evidence_coverage"]["label"] == "Two-week comparison available"
    assert "duration" not in one_week["evidence_coverage"]["label"].lower()


def test_waiver_identity_reuses_unique_espn_crosswalk_for_five_candidates():
    candidates = [{"player_id": str(index), "position": "WR"} for index in range(5)]
    catalog = {str(index): {"espn_id": f"espn-{index}"} for index in range(5)}
    metadata = [{"espn_id": f"espn-{index}", "gsis_id": f"gsis-{index}"} for index in range(5)]
    lineage = {"source": "nflverse.players", "source_authority": "automated:nflverse", "artifact_id": "players", "version": "v1", "checksum": "sha256:test", "retrieved_at": "2026-09-20T00:00:00Z", "coverage_state": "COMPLETE"}
    result = attach_waiver_opportunity_identity(candidates, catalog, metadata, lineage)
    assert [item["opportunity_player_id"] for item in result] == [f"gsis-{index}" for index in range(5)]
    assert all(item["opportunity_identity_method"] == "espn_id" for item in result)


def test_waiver_identity_fails_closed_for_missing_ambiguous_and_conflicting_espn():
    candidates = [{"player_id": "missing"}, {"player_id": "ambiguous"}, {"player_id": "conflict"}]
    catalog = {"missing": {}, "ambiguous": {"espn_id": "e2"}, "conflict": {"gsis_id": "g0", "espn_id": "e3"}}
    metadata = [{"espn_id": "e2", "gsis_id": "g2a"}, {"espn_id": "e2", "gsis_id": "g2b"}, {"espn_id": "e3", "gsis_id": "g3"}]
    lineage = {"source": "nflverse.players", "source_authority": "automated:nflverse", "artifact_id": "players", "version": "v1", "checksum": "sha256:test", "retrieved_at": "2026-09-20T00:00:00Z", "coverage_state": "COMPLETE"}
    result = attach_waiver_opportunity_identity(candidates, catalog, metadata, lineage)
    assert all("opportunity_player_id" not in item for item in result)


def test_waiver_identity_uses_exact_automated_mapping_and_preserves_order_and_bids():
    candidates = [
        {"player_id": "sleeper-1", "priority_score": 71.5, "confidence": "MEDIUM", "faab": 8, "bid_low": 4, "bid_high": 12},
        {"player_id": "sleeper-2", "priority_score": 64.0, "confidence": "LOW", "faab": 3, "bid_low": 1, "bid_high": 5},
    ]
    catalog = {"sleeper-1": {}, "sleeper-2": {}}
    metadata = [{"gsis_id": "gsis-1"}]
    nflverse_lineage = {"source": "nflverse.players", "source_authority": "automated:nflverse", "artifact_id": "players", "version": "v1", "checksum": "sha256:test", "retrieved_at": "2026-10-03T11:00:00Z", "coverage_state": "COMPLETE"}
    source = {
        "state": "AVAILABLE",
        "lineage": {"source": "https://raw.example/db_playerids.csv", "source_authority": "automated:DynastyProcess", "artifact_id": "db_playerids.csv", "version": "abc", "checksum": "sha256:test", "source_recorded_at": "2026-10-02T05:57:53Z", "retrieved_at": "2026-10-03T11:00:00Z", "completeness_state": "COMPLETE"},
        "mappings": [
            {"source_player_id": "sleeper-1", "gsis_id": "gsis-1", "state": "RESOLVED"},
            {"source_player_id": "sleeper-2", "gsis_id": None, "state": "UNRESOLVED", "blocker": "DYNASTYPROCESS_GSIS_ID_UNAVAILABLE"},
        ],
    }

    result = attach_waiver_opportunity_identity(candidates, catalog, metadata, nflverse_lineage, identity_source=source)

    assert [item["player_id"] for item in result] == ["sleeper-1", "sleeper-2"]
    assert result[0]["opportunity_player_id"] == "gsis-1"
    assert result[0]["opportunity_identity_method"] == "dynastyprocess_gsis_id"
    assert result[0]["opportunity_identity_lineage"]["identity_source"] == source["lineage"]
    assert "opportunity_player_id" not in result[1]
    for before, after in zip(candidates, result):
        for field in ("priority_score", "confidence", "faab", "bid_low", "bid_high"):
            assert after[field] == before[field]


def test_waiver_identity_blocks_duplicate_and_contradictory_external_mappings():
    candidates = [{"player_id": "duplicate"}, {"player_id": "conflict"}]
    catalog = {"duplicate": {}, "conflict": {}}
    metadata = [{"gsis_id": "gsis-1"}, {"gsis_id": "gsis-2"}]
    lineage = {"source": "nflverse.players", "source_authority": "automated:nflverse", "artifact_id": "players", "version": "v1", "checksum": "sha256:test", "retrieved_at": "2026-10-03T11:00:00Z", "coverage_state": "COMPLETE"}
    source = {"state": "AVAILABLE", "mappings": [
        {"source_player_id": "duplicate", "gsis_id": None, "state": "AMBIGUOUS", "blocker": "DYNASTYPROCESS_IDENTITY_DUPLICATE"},
        {"source_player_id": "conflict", "gsis_id": None, "state": "CONTRADICTORY", "blocker": "DYNASTYPROCESS_IDENTITY_CONTRADICTORY"},
    ]}

    result = attach_waiver_opportunity_identity(candidates, catalog, metadata, lineage, identity_source=source)

    assert [item["opportunity_identity_state"] for item in result] == ["AMBIGUOUS", "CONTRADICTORY"]
    assert all("opportunity_player_id" not in item for item in result)


def test_waiver_trust_panel_renders_evidence_and_unavailable_fields():
    templates = Environment(loader=FileSystemLoader(Path(__file__).parents[1] / "templates"))
    rendered = templates.get_template("_waiver_trust_panel.html").render(
        waiver_evidence={
            "ownership": {
                "source": "Sleeper API",
                "freshness_state": "FRESH",
                "retrieved_at": "2026-09-13T12:00:00+00:00",
                "completeness_state": "COMPLETE",
            },
            "eligibility": {
                "source": "Derived from current Sleeper rosters and supported player pool",
                "authority_state": "DERIVED",
                "freshness_state": "FRESH",
                "derivation": "supported pool minus rostered IDs",
                "identity_diagnostics": {
                    "total_source_candidates": 2,
                    "uniquely_canonical_resolved_count": 1,
                    "unresolved_count": 1,
                    "ambiguous_count": 0,
                    "rostered_exclusion_count": 0,
                },
            },
        },
        waiver_candidates=[{"player": "Available", "position": "WR", "need": 1, "projection": None, "faab": None}],
    )
    for text in (
        "Sleeper API",
        "FRESH",
        "2026-09-13 12:00:00 UTC",
        "Derived from current Sleeper rosters and supported player pool",
        "Authority: DERIVED",
        "Roster fit: Not supported",
        "Expected role: Unavailable",
        "FAAB: Unavailable",
        "Identity diagnostics",
        "Source candidates: 2",
    ):
        assert text in rendered


COMPARISON_NOW = "2026-09-20T18:00:00+00:00"


def comparison_rows(*weeks):
    return [
        {"week": week, "targets": targets, "target_share": share, "receptions": receptions, "receiving_yards": yards, "receiving_tds": 0,
         "freshness_state": "FRESH", "source": "automated:nflverse", "retrieved_at": "2026-09-20T12:00:00+00:00"}
        for week, targets, share, receptions, yards in weeks
    ]


def resolved_candidate(**updates):
    candidate = {
        "player": "Avail WR", "position": "WR", "player_id": "s-wr", "opportunity_player_id": "gsis-wr",
        "opportunity_identity_state": "RESOLVED", "opportunity_identity_method": "gsis_id",
        "opportunity_metrics": {"state": "AVAILABLE", "rows": comparison_rows((1, 4, 0.2, 3, 40), (2, 7, 0.27, 5, 71)), "blockers": []},
    }
    candidate.update(updates)
    return candidate


def test_player_comparison_uses_resolved_identity_and_is_informational():
    from owner_operations import waiver_player_comparison
    comparison = waiver_player_comparison(resolved_candidate())
    assert comparison["status"] == "PRELIMINARY"
    assert comparison["decision_effect"] == "NONE"
    assert comparison["comparison_identity"] == {"state": "RESOLVED", "opportunity_player_id": "gsis-wr", "method": "gsis_id"}
    assert comparison["what_changed"]["state"] == "AVAILABLE"
    assert "Target Share (Wk 2): 27%" in comparison["summary"]
    assert not {"rank", "score", "priority", "recommendation", "faab", "confidence"} & set(comparison)


def test_player_comparison_is_unavailable_when_evidence_missing_and_never_zero():
    from owner_operations import waiver_player_comparison
    missing = waiver_player_comparison(resolved_candidate(opportunity_metrics={"state": "UNAVAILABLE", "rows": [], "blockers": ["OPPORTUNITY_READER_NO_ROWS"]}))
    absent = waiver_player_comparison(resolved_candidate(opportunity_metrics=None))
    for comparison in (missing, absent):
        assert comparison["status"] == "UNAVAILABLE"
        assert comparison["usage"] == {} and comparison["production"] == {} and comparison["summary"] == []
        assert comparison["what_changed"] == {"state": "INSUFFICIENT_EVIDENCE", "changes": []}
    assert missing["blockers"] == ["OPPORTUNITY_READER_NO_ROWS"]


def test_player_comparison_identity_ambiguity_fails_closed():
    from owner_operations import waiver_player_comparison
    for state in ("AMBIGUOUS", "CONTRADICTORY", "BLOCKED"):
        comparison = waiver_player_comparison(resolved_candidate(opportunity_identity_state=state, opportunity_identity_blockers=["GSIS_NFLVERSE_ID_DUPLICATE"]))
        assert comparison["status"] == "BLOCKED"
        assert comparison["usage"] == {}
        assert comparison["comparison_identity"]["opportunity_player_id"] is None
    # A raw catalog GSIS ID without a resolved crosswalk is not trusted.
    unresolved = waiver_player_comparison(resolved_candidate(opportunity_identity_state="UNRESOLVED"))
    assert unresolved["status"] == "UNAVAILABLE" and unresolved["usage"] == {}


def test_player_comparison_fallback_is_deterministic():
    from owner_operations import waiver_player_comparison
    assert waiver_player_comparison(resolved_candidate()) == waiver_player_comparison(resolved_candidate())
    assert waiver_player_comparison({"player": "No Identity", "position": "RB"}) == waiver_player_comparison({"player": "No Identity", "position": "RB"})
    assert waiver_player_comparison(resolved_candidate(position="K"))["status"] == "NOT_APPLICABLE"


def test_waiver_template_does_not_publish_preliminary_comparison_or_faab_fields():
    from owner_operations import waiver_player_comparison
    base = {"position": "WR", "priority_score": None, "tier": None, "projection": 100.0, "faab": None, "bid_low": None, "bid_high": None, "need": 1, "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "recommendation_state": "PRELIMINARY_SUGGESTION", "recent_production": {"state": "UNAVAILABLE", "rows": []}, "evidence_context": {"health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API", "opportunity": {"reason": "Supported informational opportunity."}, "evidence_coverage": {"label": "Two-week comparison available"}}}
    available = {**base, "player": "Shown WR", "player_comparison": waiver_player_comparison(resolved_candidate())}
    unavailable = {**base, "player": "Missing WR", "faab": 7, "player_comparison": waiver_player_comparison({"player": "Missing WR", "position": "WR"})}
    rendered = render_waivers(preliminary_suggestions=[available, unavailable], wda_candidates=[available, unavailable])
    assert "Informational comparison:" not in rendered
    assert 'id="wda-candidates-data"' not in rendered
    assert 'id="preliminary-candidates-title"' not in rendered
    assert "$7" not in rendered


class WaiverRouteCursor:
    def __init__(self, pool_rows, executed_queries, evidence_rows=None):
        self.pool_rows = pool_rows
        self.executed_queries = executed_queries
        self.evidence_rows = evidence_rows or {}

    def execute(self, query, params=None):
        self.query = query
        self.params = params
        self.executed_queries.append(query)

    def fetchone(self):
        return None

    def fetchall(self):
        query = getattr(self, "query", "")
        for marker, rows in self.evidence_rows.items():
            if marker in query:
                return list(rows)
        if "ORDER BY ranking" not in query:
            return []
        rows = list(self.pool_rows)
        return rows[:self.params[-1]] if "LIMIT %s" in self.query and self.params else rows

    def close(self):
        pass


class WaiverRouteConnection:
    def __init__(self, pool_rows, evidence_rows=None):
        self.pool_rows = pool_rows
        self.evidence_rows = evidence_rows
        self.executed_queries = []

    def cursor(self):
        return WaiverRouteCursor(self.pool_rows, self.executed_queries, self.evidence_rows)

    def close(self):
        pass


SCHEDULE_QUERY_COLUMNS = ("home_team", "away_team", "game_time_pacific", "source", "source_recorded_at", "retrieved_at", "game_time_utc")
BYE_QUERY_COLUMNS = ("team", "bye_week", "source", "source_recorded_at", "retrieved_at", "imported_at")


def waiver_route_week_evidence():
    """Fresh week-3 schedule (every game still to kick off) and 32-team bye rows in the route's database column order."""
    from services.team_codes import CANONICAL_TEAMS
    now = datetime.now(timezone.utc)
    recorded = now - timedelta(hours=1)
    teams = sorted(CANONICAL_TEAMS)
    schedule = [{"home_team": home, "away_team": away, "game_time_pacific": "2026-09-27 10:00:00", "source": "automated:nflverse-schedules:games.csv.gz:sha256:test",
                 "source_recorded_at": recorded, "retrieved_at": recorded, "game_time_utc": now + timedelta(days=2)} for home, away in zip(teams[0::2], teams[1::2])]
    byes = [{"team": team, "bye_week": 9, "source": "automated:nflverse-schedules:derived-bye:test", "source_recorded_at": recorded, "retrieved_at": recorded,
             "imported_at": recorded} for team in teams]
    return schedule, byes


def render_waiver_route(monkeypatch, *, rosters_available=True, disable_comparison=False, candidate_health=None, include_missing_candidate=False, ranking_source_verified=False, extra_candidate_count=0, production_rows=None, faab_settings=None, consensus=None, request_method="GET", testing=True, selected_player_id=None, extra_rostered_player=None, selected_focus="all", extra_pool_candidates=(), explain_player=None, roster_positions=None, schedule_rows=(), bye_rows=(), catalog_records=None, other_roster_players=(), catalog_available=True, local_rows=(), league_overrides=None, roster_overrides=None, market_rows=None, role_reads=None, extra_nflverse_ids=(), app_config=None):
    from flask import Flask
    import owner_operations
    catalog = {
        "s-owned": {"full_name": "Owned WR", "position": "WR", "team": "KC", "gsis_id": "gsis-owned"},
        "s-wr": {"full_name": "Avail WR", "position": "WR", "team": "DEN", "gsis_id": "gsis-wr", "injury_status": "Healthy"},
        "s-rb": {"full_name": "Avail RB", "position": "RB", "team": "LV", "gsis_id": None},
    }
    for player_id, health_fields in (candidate_health or {}).items():
        catalog[player_id].update(health_fields)
    if extra_rostered_player:
        catalog[extra_rostered_player["player_id"]] = {
            "full_name": extra_rostered_player["player"],
            "position": extra_rostered_player["position"],
            "team": extra_rostered_player.get("team", "KC"),
            "gsis_id": extra_rostered_player.get("gsis_id"),
            "injury_status": extra_rostered_player.get("injury_status", "Healthy"),
        }
    pool_rows = [
        ("Owned WR", "WR", "KC", 1, 150.0, 1, 10.0, 9, None),
        ("Avail WR", "WR", "DEN", 2, 120.0, 2, 20.0, 9, None),
        ("Avail RB", "RB", "LV", 3, 110.0, 3, 30.0, 9, None),
    ]
    if include_missing_candidate:
        catalog["s-te"] = {"full_name": "Avail TE", "position": "TE", "team": "SEA", "gsis_id": None}
        pool_rows.append(("Avail TE", "TE", "SEA", 4, 90.0, 4, 40.0, 9, None))
    for index, candidate in enumerate(extra_pool_candidates):
        player_id = candidate["player_id"]
        catalog[player_id] = {
            "full_name": candidate["name"],
            "position": candidate["position"],
            "team": candidate["team"],
            "gsis_id": candidate.get("gsis_id"),
            "injury_status": candidate.get("injury_status", "Healthy"),
        }
        pool_rows.append((
            candidate["name"], candidate["position"], candidate["team"], index + 100,
            candidate.get("projection"), candidate.get("tier"), None, None, None,
        ))
    for index in range(extra_candidate_count):
        name = f"Deep Candidate {index}"
        status = ("Healthy", "Out", "IR", "Questionable")[index % 4]
        catalog[f"s-deep-{index}"] = {"full_name": name, "position": "WR", "team": "SEA", "injury_status": status}
        pool_rows.append((name, "WR", "SEA", index + 5, 80.0, 4, 50.0, 9, None))
    for record in catalog.values():
        # Sleeper publishes an `active` flag on every player record.
        record.setdefault("active", True)
    catalog.update(catalog_records or {})
    pool_rows.extend((name, position, team, 900 + index, None, None, None, None, None) for index, (name, position, team) in enumerate(local_rows))
    readers = {"gsis-wr": {"state": "AVAILABLE", "rows": comparison_rows((1, 4, 0.2, 3, 40), (2, 7, 0.27, 5, 71)), "blockers": [], "supported_weeks": [1, 2]}}
    captured = {}
    real_render = owner_operations.render_template

    def capture(name, **kwargs):
        captured.update(kwargs)
        return real_render(name, **kwargs)

    monkeypatch.setattr(owner_operations, "render_template", capture)
    # The playoff push reads Sleeper matchups and the bracket only outside TESTING; record them and never touch the network.
    push_reads = []
    monkeypatch.setattr(owner_operations, "get_matchups", lambda league_id, week: push_reads.append(("matchups", league_id, week)) or [])
    monkeypatch.setattr(owner_operations, "get_winners_bracket", lambda league_id: push_reads.append(("bracket", league_id)) or [])
    monkeypatch.setattr(owner_operations, "enrich_players", lambda cur, roster, week, **kwargs: roster)
    monkeypatch.setattr(owner_operations, "current_week", lambda cur: 3)
    monkeypatch.setattr(owner_operations, "read_player_opportunity", lambda connection, player_id, season, **kwargs: dict(readers.get(player_id) or {"state": "UNAVAILABLE", "rows": [], "blockers": ["OPPORTUNITY_READER_NO_ROWS"]}))
    production_reads = []
    def read_production(*args, **kwargs):
        player_id = kwargs.get("player_id")
        production_reads.append(player_id)
        return {"state": "AVAILABLE", "rows": (production_rows or {})[player_id], "blockers": []} if player_id in (production_rows or {}) else {"state": "UNAVAILABLE", "rows": [], "blockers": ["PLAYER_WEEK_PRODUCTION_UNAVAILABLE"]}
    monkeypatch.setattr(owner_operations, "read_player_production", read_production)
    monkeypatch.setattr(owner_operations, "read_snap_share", lambda *args, **kwargs: {"state": "UNAVAILABLE", "rows": [], "blockers": ["SNAP_SHARE_UNAVAILABLE"]})
    if ranking_source_verified:
        original_contract = owner_operations.weekly_evidence_contract
        def verified_ranking_contract(**kwargs):
            result = original_contract(**kwargs)
            if kwargs.get("domain") == "waiver ranking inputs":
                result.update(authoritative=True, blocker=None)
            return result
        monkeypatch.setattr(owner_operations, "weekly_evidence_contract", verified_ranking_contract)
    if disable_comparison:
        monkeypatch.setattr(owner_operations, "waiver_player_comparison", lambda candidate: {})
    league = {"name": "Controlled", "total_rosters": 2, "roster_positions": list(roster_positions or ["QB", "RB", "WR", "WR", "TE", "K", "DEF", "BN"])}
    rosters = [
        {"roster_id": 1, "owner_id": "owner", "players": ["s-owned"], "starters": ["s-owned"]},
        {"roster_id": 2, "owner_id": "other", "players": [], "starters": []},
    ]
    if extra_rostered_player:
        rosters[0]["players"].append(extra_rostered_player["player_id"])
    rosters[1]["players"].extend(other_roster_players)
    league.update(league_overrides or {})
    for roster_index, fields in (roster_overrides or {}).items():
        rosters[roster_index].update(fields)
    if faab_settings is not None:
        league["settings"] = {"waiver_type": 2, "waiver_budget": faab_settings[0]}
        rosters[0]["settings"] = {"waiver_budget_used": faab_settings[1]}
    connection = WaiverRouteConnection(pool_rows, {
        "SELECT " + ", ".join(SCHEDULE_QUERY_COLUMNS) + " FROM nfl_schedule": [tuple(row.get(column) for column in SCHEDULE_QUERY_COLUMNS) for row in schedule_rows],
        "SELECT " + ", ".join(BYE_QUERY_COLUMNS) + " FROM bye_weeks": [tuple(row.get(column) for column in BYE_QUERY_COLUMNS) for row in bye_rows],
        "SELECT player_name, UPPER(position), nfl_team FROM players": [row[:3] for row in pool_rows],
        **({"FROM sleeper_api_snapshots": market_rows} if market_rows is not None else {}),
        **(w6_role_markers(role_reads) if role_reads is not None else {}),
    })
    source_reads = {"league": 0, "users": 0, "rosters": 0, "catalog": 0}

    def read_league(league_id):
        source_reads["league"] += 1
        return league

    def read_users(league_id):
        source_reads["users"] += 1
        return [{"user_id": "owner", "is_owner": True}]

    def read_rosters(league_id):
        source_reads["rosters"] += 1
        return rosters if rosters_available else None

    def read_catalog():
        source_reads["catalog"] += 1
        return catalog if catalog_available else None

    blueprint = owner_operations.create_owner_operations_blueprint(
        lambda: connection,
        read_league,
        read_users,
        read_rosters,
        read_catalog,
        lambda value: str(value).lower().replace(" ", ""),
    )
    app = Flask(__name__, root_path=str(Path(__file__).resolve().parents[1]), template_folder="templates")
    from services.authoritative_week import build_sleeper_week_contract
    app.config["WEEK_AUTHORITY_ACQUIRER"] = lambda season: build_sleeper_week_contract({"season": str(season), "week": 3}, season=season)
    app.config.update(
        TESTING=testing, SLEEPER_LEAGUE_ID="controlled",
        NFLVERSE_PLAYER_METADATA=[{"gsis_id": "gsis-wr", "player_id": "gsis-wr"}, {"gsis_id": "gsis-owned", "player_id": "gsis-owned"}, *([{"gsis_id": extra_rostered_player["gsis_id"], "player_id": extra_rostered_player["gsis_id"]}] if extra_rostered_player and extra_rostered_player.get("gsis_id") else []), *({"gsis_id": gsis, "player_id": gsis} for gsis in extra_nflverse_ids)],
        NFLVERSE_PLAYER_METADATA_LINEAGE={"source": "nflverse", "source_authority": "automated:nflverse", "artifact_id": "players", "version": "v1", "retrieved_at": COMPARISON_NOW, "coverage_state": "COMPLETE"},
    )
    app.config.update(app_config or {})
    app.register_blueprint(blueprint)
    if consensus is not None:
        app.config["DYNASTYPROCESS_RANKINGS"] = consensus
        league["scoring_settings"] = {"rec": 1}
    app.jinja_env.globals["url_for"] = lambda *args, **kwargs: "/"
    app.jinja_env.globals["ux_roster_lineage"] = lambda roster: []
    from services.ux_evidence import route_payload_evidence
    app.jinja_env.globals["ux_route_evidence"] = route_payload_evidence
    query = {"player_id": selected_player_id, "focus": selected_focus}
    if explain_player:
        query["explain_player"] = explain_player
    response = app.test_client().open("/waivers", method=request_method, query_string=query)
    captured["executed_queries"] = list(connection.executed_queries)
    captured["source_reads"] = source_reads
    captured["production_reads"] = production_reads
    captured["push_reads"] = push_reads
    return response, captured


def test_waiver_route_get_uses_cached_rankings_without_refresh(monkeypatch):
    import owner_operations

    cached = {"cache_missing": False, "last_successful_refresh": "2026-10-03T10:00:00+00:00", "cache_age_seconds": 7200, "cache_freshness_state": "AGING", "horizons": {}}
    reads = []
    monkeypatch.setattr(owner_operations, "get_nfl_state", lambda: {"season": 2026, "season_type": "regular", "week": 4})
    monkeypatch.setattr(owner_operations, "read_cached_rankings", lambda *args, **kwargs: reads.append(args[0]) or cached)
    monkeypatch.setattr(owner_operations, "refresh_rankings", lambda *args, **kwargs: pytest.fail("GET refreshed rankings despite a cache"))

    response, _ = render_waiver_route(monkeypatch, testing=False)

    assert response.status_code == 200
    assert len(reads) == 1
    assert "Cache age:</strong> 2h 0m" in response.get_data(as_text=True)
    assert "Freshness:</strong> AGING" in response.get_data(as_text=True)


def test_waiver_route_missing_cache_refreshes_once_and_discloses_failure(monkeypatch):
    import owner_operations

    calls = []
    missing = {"cache_missing": True, "cache_age_seconds": None, "cache_freshness_state": "UNAVAILABLE", "horizons": {}}
    failed = {**missing, "refresh_error": "Ranking refresh failed: OSError"}
    monkeypatch.setattr(owner_operations, "get_nfl_state", lambda: {"season": 2026, "season_type": "regular", "week": 4})
    monkeypatch.setattr(owner_operations, "read_cached_rankings", lambda *args, **kwargs: missing)
    monkeypatch.setattr(owner_operations, "refresh_rankings", lambda *args, **kwargs: calls.append(kwargs) or failed)

    response, _ = render_waiver_route(monkeypatch, testing=False)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert len(calls) == 1
    assert "Ranking refresh failed: OSError" in html
    assert "Freshness:</strong> UNAVAILABLE" in html
    assert "No current verified ranks" in html


def test_waiver_route_renders_the_plan_before_the_playoff_push_without_live_sleeper_reads_under_test(monkeypatch):
    response, captured = render_waiver_route(monkeypatch)
    html = response.get_data(as_text=True)
    push = captured["waiver_playoff_push"]
    assert response.status_code == 200 and captured["push_reads"] == []
    assert (push["contract_id"], push["submits_transactions"], push["faab"]["value_bid"]) == ("waiver.playoff_push.v1", False, "VALUE-BASED BID UNAVAILABLE")
    # Action first (Batch W1): the Waiver Plan precedes the playoff-push center; one <main> landmark per page.
    assert html.index('id="waiver-plan"') < html.index('id="waiver-playoff-push"') < html.index('id="waiver-diagnostics"')
    assert html.count("<main") == 1 and "Waiver Plan below" not in html
    # Without a bracket or matchups the facts stay unavailable instead of being guessed.
    assert push["playoffs"]["state"] == push["opponent"]["state"] == "UNAVAILABLE"


def test_waiver_route_reads_matchups_and_bracket_only_live(monkeypatch):
    import owner_operations

    monkeypatch.setattr(owner_operations, "get_nfl_state", lambda: {"season": 2026, "season_type": "regular", "week": 3})
    monkeypatch.setattr(owner_operations, "read_cached_rankings", lambda *args, **kwargs: {"cache_missing": False, "horizons": {}})

    response, captured = render_waiver_route(monkeypatch, testing=False)

    assert response.status_code == 200
    # The bracket is read once, before the waiver decision, so the decision and the playoff push share one final fantasy week.
    assert captured["push_reads"] == [("bracket", "controlled"), ("matchups", "controlled", 3)]


def test_waiver_route_passes_the_bracket_aware_final_week_to_the_waiver_decision(monkeypatch):
    import owner_operations

    monkeypatch.setattr(owner_operations, "get_nfl_state", lambda: {"season": 2026, "season_type": "regular", "week": 3})
    monkeypatch.setattr(owner_operations, "read_cached_rankings", lambda *args, **kwargs: {"cache_missing": False, "horizons": {}})
    calls = []

    def final_week(settings, bracket=None):
        calls.append(bracket)
        return 3 if bracket is not None else 99
    monkeypatch.setattr(owner_operations, "final_fantasy_week", final_week)
    response, captured = render_waiver_route(monkeypatch, testing=False)
    assert response.status_code == 200
    # The Sleeper bracket read for the playoff push is the one the decision's final week is computed from (read once).
    assert calls == [[]] and captured["waiver_decision"]["final_week"] == 3
    assert [read for read in captured["push_reads"] if read[0] == "bracket"] == [("bracket", "controlled")]


def test_waiver_route_reads_observed_team_statistics_only_from_the_stored_file_and_only_live(monkeypatch):
    import owner_operations

    reads = []

    def stored_file(path, **kwargs):
        reads.append((str(path), kwargs.get("season")))
        return {"currency": "UNAVAILABLE", "reason": "No team statistics are stored yet; the scheduled nflverse refresh publishes them."}

    monkeypatch.setattr(owner_operations, "read_team_defense", stored_file)
    with monkeypatch.context() as patch:
        response, captured = render_waiver_route(patch)
    assert response.status_code == 200 and reads == [] and captured["waiver_playoff_push"]["state"] == "AVAILABLE"
    with monkeypatch.context() as patch:
        patch.setattr(owner_operations, "get_nfl_state", lambda: {"season": 2026, "season_type": "regular", "week": 3})
        patch.setattr(owner_operations, "read_cached_rankings", lambda *args, **kwargs: {"cache_missing": False, "horizons": {}})
        response, captured = render_waiver_route(patch, testing=False)
    # A live page view reads the refresh's published file once and nothing else: no nflverse request and no database write.
    assert response.status_code == 200 and [path.rsplit("/", 1)[-1] for path, _ in reads] == ["nflverse-team-defense.json"]
    assert all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])


def test_waiver_route_manual_refresh_redirects_without_rendering_page(monkeypatch):
    import owner_operations

    calls = []
    monkeypatch.setattr(owner_operations, "get_nfl_state", lambda: {"season": 2026, "season_type": "regular", "week": 4})
    monkeypatch.setattr(owner_operations, "refresh_rankings", lambda path, state, **kwargs: calls.append((path, state, kwargs)))

    response, _ = render_waiver_route(monkeypatch, request_method="POST")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/waivers")
    assert len(calls) == 1
    assert calls[0][2]["force"] is True


def published_view(recommendations):
    return [(item.get("player"), item.get("faab"), item.get("bid_low"), item.get("bid_high"), item.get("priority_score"), (item.get("evidence_context") or {}).get("confidence")) for item in recommendations]


def test_waiver_route_attaches_comparison_only_to_published_candidates(monkeypatch):
    response, captured = render_waiver_route(monkeypatch)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert captured["recommendations"] == []
    assert captured["source_reads"] == {"league": 1, "users": 1, "rosters": 1, "catalog": 1}
    suggestions = captured["preliminary_suggestions"]
    assert [item["player"] for item in suggestions] == ["Avail WR"]
    assert all("player_comparison" in item for item in suggestions)
    by_name = {item["player"]: item["player_comparison"] for item in suggestions}
    assert by_name["Avail WR"]["status"] == "PRELIMINARY"
    assert by_name["Avail WR"]["status"] == "PRELIMINARY"
    assert all(item["recommendation_state"] == "PRELIMINARY_SUGGESTION" for item in suggestions)
    assert all(item["priority_score"] is None and item["faab"] is None and item["bid_low"] is None and item["bid_high"] is None for item in suggestions)
    preliminary_ids = {str(item["player_id"]) for item in suggestions}
    move_checker_ids = {str(item["player_id"]) for item in captured["wda_candidates"]}
    assert move_checker_ids == preliminary_ids
    assert all("roster_comparisons" in item for item in captured["wda_candidates"])
    roster_ids = {str(item.get("player_id")) for item in captured["wda_roster"] if item.get("player_id")}
    selected = re.search(r'<option value="([^"]+)" data-player-id="([^"]+)" selected>', html)
    selector_ids = {value for value, player_id in re.findall(r'<option value="([^"]+)" data-player-id="([^"]+)"', html) if value == player_id}
    assert selector_ids == roster_ids
    assert selected and selected.group(1) == selected.group(2) and selected.group(1) in roster_ids
    assert 'id="wda-candidates-data"' not in html
    assert "rostered player to see healthy waiver candidates at the same position" in html
    assert 'id="preliminary-candidates-title"' not in html
    assert '<td>Visible Preliminary Candidate Count</td><td>1</td>' in html
    assert "Consensus remains informational only" not in html
    assert 'id="waiver-consensus-role"' in html


def test_selected_player_id_reaches_reader_and_recomputes_comparison(monkeypatch):
    def rows(points):
        return [{"season": 2026, "week": week, "fantasy_points_ppr": value, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"} for week, value in zip((3, 4), points)]

    production = {"gsis-owned": rows((20, 21)), "gsis-owned-2": rows((5, 6)), "gsis-wr": rows((14, 15))}
    extra = {"player_id": "s-owned-2", "player": "Second Owned WR", "position": "WR", "team": "SF", "gsis_id": "gsis-owned-2"}
    first_response, first = render_waiver_route(monkeypatch, selected_player_id="s-owned", selected_focus="this_week", extra_rostered_player=extra, production_rows=production)
    monkeypatch.undo()
    second_response, second = render_waiver_route(monkeypatch, selected_player_id="s-owned-2", selected_focus="this_week", extra_rostered_player=extra, production_rows=production)

    assert first_response.status_code == second_response.status_code == 200
    assert first["selected_player"]["player_id"] == "s-owned"
    assert second["selected_player"]["player_id"] == "s-owned-2"
    assert first["selected_result"]["decision"] == "HOLD"
    assert second["selected_result"]["decision"] == "HOLD"
    assert (first["selected_result"]["decision_label"], second["selected_result"]["decision_label"]) == ("KEEP Owned WR (current starter)", "KEEP Second Owned WR")
    assert first["selected_result"]["comparison_summary"]["selected_average"] == 20.5
    assert second["selected_result"]["comparison_summary"]["selected_average"] == 5.5
    assert "coverage" in second["selected_result"]["roster_effect"]
    assert "gsis-owned-2" in second["production_reads"]
    assert len(second["selected_comparisons"]) <= 5
    assert second["selected_focus"] == "this_week"
    second_html = second_response.get_data(as_text=True)
    assert "Second Owned WR" in second_html
    assert "<h4>KEEP Second Owned WR · observed production, informational</h4>" in second_html
    assert "MONITOR" in second_html and "Avail WR" in second_html
    assert 'id="wda-candidates-data"' not in second_html
    assert len(second["wda_candidates"]) <= 5


def test_selected_route_joins_sleeper_depth_and_espn_news_by_stable_ids(monkeypatch):
    import owner_operations

    monkeypatch.setattr(owner_operations, "read_espn_nfl_news", lambda: {
        "state": "AVAILABLE", "source": "ESPN public NFL news JSON", "retrieved_at": COMPARISON_NOW,
        "articles": [{"article_id": "article-1", "headline": "Candidate update", "description": "Dated report text.", "published_at": COMPARISON_NOW, "last_modified_at": COMPARISON_NOW, "url": "https://espn.example/article-1", "espn_athlete_ids": ["espn-wr"], "freshness_state": "UNVERIFIED", "decision_effect": "INFORMATIONAL_ONLY"}],
        "blockers": [],
    })
    response, captured = render_waiver_route(
        monkeypatch,
        selected_player_id="s-owned",
        candidate_health={"s-wr": {"espn_id": "espn-wr", "depth_chart_position": "WR", "depth_chart_order": 2}},
        production_rows={
            "gsis-owned": [{"season": 2026, "week": week, "fantasy_points_ppr": 5.0, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"} for week in (2, 3, 4)],
            "gsis-wr": [{"season": 2026, "week": week, "fantasy_points_ppr": 15.0, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"} for week in (2, 3, 4)],
        },
    )
    html = response.get_data(as_text=True)
    comparison = next(candidate["selected_comparison"] for candidate in captured["selected_comparisons"] if candidate["player_id"] == "s-wr")

    assert response.status_code == 200
    assert comparison["decision"] == "HOLD"
    assert comparison["news_context"]["candidate"]["articles"][0]["article_id"] == "article-1"
    assert comparison["news_context"]["candidate"]["freshness_state"] == "UNVERIFIED"
    assert comparison["news_context"]["candidate"]["decision_effect"] == "INFORMATIONAL_ONLY"
    assert comparison["depth_chart_context"]["candidate"]["position"] == "WR"
    assert comparison["depth_chart_context"]["candidate"]["order"] == 2
    assert comparison["depth_chart_context"]["candidate"]["decision_effect"] == "SCREENING_ONLY"
    assert "Candidate update" in html
    assert "not an expected role or duration claim" in html


def test_waiver_route_restates_the_shared_decision_on_a_production_check_add(monkeypatch):
    import owner_operations

    # The observed-production check itself is stubbed to its ADD outcome; the route, the shared decision, and the release check are real.
    production_add = selected_comparison_fixture()
    assert production_add["decision"] == "ADD" and production_add["faab"]["state"] == "PROVISIONAL"
    monkeypatch.setattr(owner_operations, "waiver_selected_player_comparison", lambda *args, **kwargs: dict(production_add))
    bench = {"player_id": "s-bench", "player": "Bench WR", "position": "WR", "team": "NYJ", "gsis_id": "gsis-bench"}
    response, captured = render_waiver_route(monkeypatch, selected_player_id="s-bench", extra_rostered_player=bench)
    html = response.get_data(as_text=True)
    result = captured["selected_result"]
    assert response.status_code == 200 and captured["waiver_decision"]["moves"] == []
    assert result["release_authority"]["state"] == "NOT_AUTHORIZED" and result["decision_label"] == "PRODUCTION EDGE OVER Bench WR"
    assert result["release_authority"]["text"].startswith("The waiver decision does not release Bench WR")
    checker = html[html.index('id="selected-waiver-primary"'):]
    checker = checker[:checker.index("</section>")]
    assert "PRODUCTION EDGE OVER Bench WR ·" in checker and "observed production, informational</h4>" in checker
    assert "→ DROP" not in checker and "provisional" not in checker and "FAAB:</strong> Not suggested by this informational check." in checker


def test_selected_roster_player_with_no_relevant_candidates_returns_no_actionable_upgrade(monkeypatch):
    te = {"player_id": "s-owned-te", "player": "Rostered TE", "position": "TE", "team": "SEA", "gsis_id": "gsis-owned-te"}
    response, captured = render_waiver_route(monkeypatch, selected_player_id="s-owned-te", extra_rostered_player=te)

    assert response.status_code == 200
    assert captured["selected_player"]["player_id"] == "s-owned-te"
    assert captured["selected_result"]["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert captured["selected_result"]["candidate_id"] is None
    assert "NO ACTIONABLE UPGRADE" in response.get_data(as_text=True)


def test_invalid_selected_player_id_does_not_fall_back_to_default_roster_player(monkeypatch):
    response, captured = render_waiver_route(monkeypatch, selected_player_id="not-rostered")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert captured["selected_player"]["player_id"] == "not-rostered"
    assert captured["selected_player"]["valid"] is False
    assert captured["selected_result"]["decision"] == "BLOCKED"
    assert '<option value="" selected disabled>Requested roster player unavailable</option>' in html


def test_selected_workflow_does_not_render_full_candidate_evidence_dump(monkeypatch):
    response, captured = render_waiver_route(monkeypatch, extra_candidate_count=200, selected_player_id="s-owned")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert len(captured["selected_comparisons"]) <= 5
    assert len(captured["wda_candidates"]) <= 5
    assert 'id="wda-candidates-data"' not in html
    assert "Deep Candidate 196" not in html
    assert "Health verification needed" in html
    assert "Excluded health diagnostics" in html


def test_waiver_route_comparison_never_changes_order_count_faab_or_confidence(monkeypatch):
    with_comparison = render_waiver_route(monkeypatch)[1]["preliminary_suggestions"]
    monkeypatch.undo()
    without_comparison = render_waiver_route(monkeypatch, disable_comparison=True)[1]["preliminary_suggestions"]
    assert published_view(with_comparison) == published_view(without_comparison)
    assert len(with_comparison) == len(without_comparison) == 1


def test_waiver_route_discovers_deep_available_healthy_players_without_caps(monkeypatch):
    response, captured = render_waiver_route(monkeypatch, extra_candidate_count=200)
    assert response.status_code == 200
    suggestions = captured["preliminary_suggestions"]
    names = {candidate["player"] for candidate in suggestions}
    assert len(suggestions) == 51
    assert "Deep Candidate 196" in names
    assert "Owned WR" not in names
    assert all(f"Deep Candidate {index}" not in names for index in range(200) if index % 4)
    assert all(candidate["evidence_context"]["health_state"] == "HEALTHY" for candidate in suggestions)
    assert all(candidate["faab"] is None and candidate["priority_score"] is None for candidate in suggestions)
    assert len(captured["wda_candidates"]) <= 5
    assert all(candidate.get("selected_comparison", {}).get("selected_player_id") == captured["selected_player"]["player_id"] for candidate in captured["wda_candidates"])
    assert 'id="wda-candidates-data"' not in response.get_data(as_text=True)
    assert not any("ORDER BY ranking" in query for query in captured["executed_queries"])
    lineage_query = next(query for query in captured["executed_queries"] if "SELECT player_name, UPPER(position), nfl_team FROM players" in query)
    assert "LIMIT" not in lineage_query.upper()
    universe = captured["waiver_universe"]
    assert universe["uses_local_players_table_for_discovery"] is False
    assert universe["counts"]["candidate"] == 202 and universe["reconciles"] is True


def test_waiver_route_reuses_resolved_roster_identity_for_selected_comparison(monkeypatch):
    import owner_operations
    original = owner_operations.attach_waiver_opportunity_identity
    def attach(candidates, *args, **kwargs):
        candidates = original(candidates, *args, **kwargs)
        for candidate in candidates:
            if candidate.get("player_id") == "s-owned":
                candidate.update(opportunity_player_id="resolved-owned", opportunity_identity_state="RESOLVED")
        return candidates
    monkeypatch.setattr(owner_operations, "attach_waiver_opportunity_identity", attach)
    common = {"season": 2026, "week": 3, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"}
    response, captured = render_waiver_route(monkeypatch, production_rows={"resolved-owned": [{**common, "fantasy_points_ppr": 5.0}], "gsis-wr": [{**common, "fantasy_points_ppr": 12.0}]})
    assert response.status_code == 200
    comparison = captured["wda_candidates"][0]["roster_comparisons"]["s-owned"]
    assert comparison["state"] == "PRELIMINARY"
    assert comparison["roster_average"] == 5.0
    assert comparison["candidate_average"] == 12.0
    assert comparison["difference"] == 7.0
    assert comparison["decision_effect"] == "INFORMATIONAL_ONLY"


def test_waiver_route_publishes_live_balance_and_provisional_bid_only_for_add_review(monkeypatch):
    rows = lambda points: [{"season": 2026, "week": week, "fantasy_points_ppr": points, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"} for week in (1, 2, 3)]
    response, captured = render_waiver_route(monkeypatch, faab_settings=(100, 21), production_rows={"gsis-owned": rows(5), "gsis-wr": rows(12)})
    assert response.status_code == 200
    assert captured["faab_budget"] == 79
    assert captured["faab_balance"]["spent"] == 21
    guidance = captured["wda_candidates"][0]["roster_guidance"]["s-owned"]
    assert guidance["this_week"]["action"] == "REVIEW_ADD"
    assert guidance["rest_of_season"]["action"] == "MONITOR"
    assert guidance["provisional_bid"]["state"] == "PROVISIONAL"
    assert (guidance["provisional_bid"]["low"], guidance["provisional_bid"]["high"]) == (3, 4)
    assert "No drop is supported" in guidance["drop_review"]
    assert "$79" in response.get_data(as_text=True)
    assert captured["wda_candidates"][0].get("faab") is None


def test_waiver_route_publishes_candidate_health_without_changing_decisions(monkeypatch):
    baseline_response, baseline = render_waiver_route(monkeypatch, include_missing_candidate=True)
    monkeypatch.undo()
    response, captured = render_waiver_route(
        monkeypatch,
        candidate_health={
            "s-wr": {"injury_status": "IR"},
            "s-rb": {"injury_status": "Healthy"},
        },
        include_missing_candidate=True,
    )
    html = response.get_data(as_text=True)
    recommendations = captured["preliminary_suggestions"]

    assert baseline_response.status_code == response.status_code == 200
    assert [item["player"] for item in recommendations] == ["Avail RB"]
    assert captured["wda_candidates"] == []
    assert 'id="wda-candidates-data"' not in html
    assert captured["selected_result"]["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert "NO ACTIONABLE UPGRADE" in html
    assert 'id="preliminary-candidates-title"' not in html
    assert captured["health_excluded_diagnostics"]["excluded_count"] == 1
    assert [item["player"] for item in captured["monitor_candidates"]] == ["Avail TE"]
    assert "Health verification needed" in html
    assert all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])


def test_waiver_recommendation_gate_retains_missing_health_for_verification():
    from owner_operations import _waiver_candidate_health, waiver_candidate_recommendation_state
    candidate = _waiver_candidate_health({}, datetime.now(timezone.utc).isoformat(), True)
    candidate.update(ownership_state="VERIFIED", eligibility_state="VERIFIED", player_id="sleeper-missing", identity_resolution={"resolution_state": "RESOLVED"})
    result = waiver_candidate_recommendation_state(candidate, "UNVERIFIED")
    assert result["candidate_disposition"] == "MONITOR"
    assert result["recommendation_state"] == "HEALTH_UNVERIFIED"
    assert result["normalized_health_state"] == "HEALTH_UNVERIFIED"


def test_waiver_candidate_health_verifies_active_player_without_injury_label():
    from owner_operations import _waiver_candidate_health, waiver_candidate_recommendation_state
    candidate = _waiver_candidate_health({"status": "Active", "injury_status": None}, datetime.now(timezone.utc).isoformat(), True)
    candidate.update(ownership_state="VERIFIED", eligibility_state="VERIFIED", player_id="sleeper-active", identity_resolution={"resolution_state": "RESOLVED"}, evidence_context={"roster_fit": {"state": "AVAILABLE"}})
    assert candidate["health_status_available"] is True
    assert waiver_candidate_recommendation_state(candidate, "UNVERIFIED")["candidate_disposition"] == "PRELIMINARY_SUGGESTION"


def test_waiver_route_actionable_requires_fresh_healthy_and_verified_ranking(monkeypatch):
    response, captured = render_waiver_route(
        monkeypatch,
        ranking_source_verified=True,
        candidate_health={"s-wr": {"injury_status": "Healthy"}, "s-rb": {"injury_status": "IR"}},
    )
    assert response.status_code == 200
    assert captured["recommendations"] == []
    suggestions = captured["preliminary_suggestions"]
    assert [item["player"] for item in suggestions] == ["Avail WR"]
    assert suggestions[0]["recommendation_state"] == "PRELIMINARY_SUGGESTION"
    assert all(suggestions[0].get(field) is None for field in ("priority_score", "faab", "bid_low", "bid_high"))
    assert suggestions[0]["acquisition_evaluation"]["action"] == "NO_RECOMMENDATION"
    assert suggestions[0]["acquisition_evaluation"]["evidence_relevance"] == "SCREENING_ONLY"
    assert all(item["player"] != "Avail RB" for item in captured["preliminary_suggestions"])
    assert captured["health_excluded_diagnostics"]["excluded_count"] >= 1


def test_waiver_route_ir_candidate_stays_informational_when_ranking_is_verified(monkeypatch):
    response, captured = render_waiver_route(
        monkeypatch,
        ranking_source_verified=True,
        candidate_health={"s-wr": {"injury_status": "IR"}},
    )
    assert response.status_code == 200
    assert captured["recommendations"] == []
    assert all(item["player"] != "Avail WR" for item in captured["preliminary_suggestions"])
    assert all(item["player"] != "Avail WR" for item in captured["monitor_candidates"])
    assert all(item["player"] != "Avail WR" for item in captured["wda_candidates"])
    assert "Avail WR" not in response.get_data(as_text=True)
    assert captured["health_excluded_diagnostics"]["excluded_count"] >= 1
    assert "Avail WR" not in str(captured["health_excluded_diagnostics"])
    template = (Path(__file__).parents[1] / "templates" / "waivers.html").read_text(encoding="utf-8")
    assert "POTENTIAL UPGRADE" not in template


def test_legacy_suggested_faab_card_is_not_rendered():
    rendered = render_waivers(
        recommendations=[{"player": "Zero Bid", "position": "WR", "recommendation_state": "ACTIONABLE", "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "priority_score": 0, "tier": 1, "projection": None, "faab": 0, "bid_low": 0, "bid_high": 0, "need": 0, "evidence_context": {"health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"}}],
        preliminary_suggestions=[{"player": "Preliminary Healthy", "position": "RB", "recommendation_state": "PRELIMINARY_SUGGESTION", "recommendation_blockers": ["WAIVER_RANKING_SOURCE_UNVERIFIED"], "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "evidence_context": {"health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API", "opportunity": {"reason": "Unavailable"}, "evidence_coverage": {"label": "Unavailable"}}}],
    )
    # The legacy "Actionable Adds" / "Suggested FAAB" card was retired (Batch W1): FAAB is stated only by the Waiver Plan,
    # never as an unexplained per-candidate number.
    assert "Suggested FAAB" not in rendered
    assert "actionable-adds-title" not in rendered


def test_unverified_ranking_template_hides_all_authoritative_actions():
    informational = [{
        "player": "Research Candidate", "position": "WR", "recommendation_state": "INFORMATIONAL_ONLY",
        "recommendation_blockers": ["WAIVER_RANKING_SOURCE_UNVERIFIED"],
        "evidence_context": {
            "health_state": "HEALTHY", "health_source": "Sleeper API", "health_freshness_state": "FRESH",
            "eligibility_state": "VERIFIED", "ownership_state": "VERIFIED",
            "opportunity": {"state": "AVAILABLE", "reason": "Supported week 3 usage."},
            "evidence_coverage": {"label": "Two-week comparison available"},
        },
    }]
    rendered = render_waivers(
        waiver_evidence={"allowed": True, "blockers": [], "warnings": ["WAIVER_RANKING_SOURCE_UNVERIFIED"], "ranking_confidence": "UNVERIFIED"},
        recommendations=[{"player": "Unsafe payload", "position": "WR", "recommendation_state": "ACTIONABLE", "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "priority_score": 99, "tier": 1, "projection": 130, "faab": 25, "bid_low": 22, "bid_high": 30, "evidence_context": {"health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"}}], preliminary_suggestions=informational,
        vacancies=["WR"],
        wda_candidates=[{"player": "Research Candidate", "position": "WR", "projection": 120, "recommendation_state": "INFORMATIONAL_ONLY", "recommendation_blockers": ["WAIVER_RANKING_SOURCE_UNVERIFIED"]}],
    )
    for unsupported in ("RECOMMENDATIONS READY", "Top priority", "POTENTIAL UPGRADE", "NO PROJECTED UPGRADE FOUND", "Make the claim decision", "Priority score", "Suggested FAAB", "Recommended Add"):
        assert unsupported not in rendered
    assert 'data-verdict="INSUFFICIENT_EVIDENCE"' in rendered
    assert 'id="preliminary-candidates-title"' not in rendered
    assert "Waiver Move Checker" in rendered
    assert "Roster-need context only" in rendered
    assert "Prioritize adds" not in rendered
    assert "Research Candidate" in rendered
    assert "Unsafe payload" not in rendered
    assert "FAAB: $25" not in rendered
    assert "Priority score 99" not in rendered
    assert "$25" not in rendered
    assert "Priority score 99" not in rendered


def test_waiver_route_keeps_consensus_ranks_informational_and_blocks_missing_rank_data(monkeypatch):
    def rank(value):
        return {"position": "WR", "ecr": value, "source_date": "2026-10-03"}
    consensus = {"source": "FantasyPros consensus via DynastyProcess", "horizons": {"this_week": {"state": "AVAILABLE", "ranks": {"s-wr": rank(10), "s-owned": rank(20)}}, "rest_of_season": {"state": "AVAILABLE", "ranks": {"s-wr": rank(30), "s-owned": rank(15)}}}}
    response, context = render_waiver_route(monkeypatch, faab_settings=(100, 21), consensus=consensus)
    guidance = context["wda_candidates"][0]["roster_guidance"]["s-owned"]
    assert response.status_code == 200
    assert guidance["this_week"]["action"] != "REVIEW_ADD" or "mean expert rank" not in guidance["this_week"]["reason"]
    assert guidance["rest_of_season"]["action"] == "MONITOR"
    assert context["recommendations"] == []
    assert context["wda_candidates"][0]["source_rankings"]["this_week"]["ecr"] == 10
    assert context["wda_candidates"][0]["acquisition_evaluation"]["horizon"] == "UNAVAILABLE"
    assert context["wda_candidates"][0]["acquisition_evaluation"]["evidence_relevance"] == "SCREENING_ONLY"
    monkeypatch.undo()
    response, context = render_waiver_route(monkeypatch, faab_settings=(100, 21), consensus={"horizons": {}})
    guidance = context["wda_candidates"][0]["roster_guidance"]["s-owned"]
    assert guidance["rest_of_season"]["action"] == "MONITOR"
    assert guidance["provisional_bid"]["high"] is None


def test_waiver_acquisition_evaluation_uses_roster_need_not_player_rank():
    from owner_operations import waiver_acquisition_evaluation

    settings = {"state": "AVAILABLE", "full_ppr": True, "flex_eligible_positions": ["RB", "WR", "TE"]}
    available = {
        "candidate_disposition": "PRELIMINARY_SUGGESTION",
        "recommendation_state": "PRELIMINARY_SUGGESTION",
        "player_id": "candidate",
        "player": "Candidate",
        "position": "RB",
        "source_rankings": {"this_week": {"ecr": 999}},
        "evidence_context": {"ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"},
    }
    needs = {"RB": {"state": "AVAILABLE", "position": "RB", "starter_shortage": 1, "depth_shortage": 1, "drivers": ["One required RB starter slot is uncovered."]}}
    evaluation = waiver_acquisition_evaluation(available, needs, settings)

    assert evaluation["horizon"] == "UNAVAILABLE"
    assert evaluation["action"] == "NO_RECOMMENDATION"
    assert evaluation["evidence_relevance"] == "SCREENING_ONLY"
    assert evaluation["faab"]["state"] == "NO_BID"
    assert evaluation["faab"]["low"] == evaluation["faab"]["high"] == 0

    supported = waiver_acquisition_evaluation(available, needs, settings, {"comparison": {"state": "PRELIMINARY", "difference": 4.0, "latest_difference": 2.0, "candidate_wins": 3, "weeks": [{"season": 2026, "week": week} for week in (1, 2, 3)], "reason": "Fresh matched Full-PPR comparison favors the candidate."}})
    assert supported["horizon"] == "IMMEDIATE"
    assert supported["action"] == "CONSIDER"
    assert supported["would_start"] == "YES"
    assert supported["affected_slot"] == "RB"
    assert supported["evidence_relevance"] == "MEANINGFUL_COMPARISON"
    assert "no points improvement is projected" in supported["roster_fit"]
    assert supported["faab"]["state"] == "NO_BID"

    directional_candidate = {
        **available,
        "player_comparison": {"what_changed": {"state": "AVAILABLE", "changes": [{"field": "target_share", "direction": "UP"}]}},
        "opportunity_metrics": {"rows": [{"freshness_state": "FRESH"}]},
    }
    monitor = waiver_acquisition_evaluation(directional_candidate, needs, settings, balance={"state": "AVAILABLE", "remaining": 79})
    assert monitor["action"] == "CONSIDER"
    assert monitor["evidence_relevance"] == "DIRECTIONAL_SIGNAL"
    assert monitor["faab"]["state"] == "NO_BID"

    no_need = {"RB": {"state": "AVAILABLE", "position": "RB", "starter_shortage": 0, "depth_shortage": 0}}
    informational_rank_only = waiver_acquisition_evaluation(available, no_need, settings)
    assert informational_rank_only["action"] == "NO_RECOMMENDATION"
    assert informational_rank_only["evidence_relevance"] == "SCREENING_ONLY"
    assert informational_rank_only["horizon"] == "UNAVAILABLE"
    no_need_wr = waiver_acquisition_evaluation({**available, "position": "WR", "source_rankings": {"this_week": {"ecr": 1}}}, {"WR": {"state": "AVAILABLE", "position": "WR", "starter_shortage": 0, "depth_shortage": 0}}, settings)
    assert available["source_rankings"]["this_week"]["ecr"] > 1
    assert evaluation["sort_group"] == no_need_wr["sort_group"]


def test_waiver_value_ranking_uses_shared_fresh_te_stats_not_name_order():
    from owner_operations import waiver_value_ranking

    def candidate(player_id, player, target_share, routes, ppr):
        return {
            "player_id": player_id,
            "player": player,
            "position": "TE",
            "candidate_disposition": "PRELIMINARY_SUGGESTION",
            "identity_resolution": {"resolution_state": "RESOLVED"},
            "opportunity_identity_state": "RESOLVED",
            "evidence_context": {
                "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED",
                "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API",
            },
            "opportunity_metrics": {
                "state": "AVAILABLE",
                "rows": [
                    {"season": 2026, "week": week, "freshness_state": "FRESH", "target_share": target_share,
                     "route_participation": routes, "targets": 5, "fantasy_points_ppr": ppr}
                    for week in (3, 4)
                ],
            },
        }

    result = waiver_value_ranking(
        [candidate("z-player", "Z Player", .30, .80, 12), candidate("a-player", "A Player", .10, .40, 4)],
        position="TE", season=2026, current_week=5, need={"state": "AVAILABLE", "depth_shortage": 1},
    )

    assert result["z-player"]["position_rank"] == 1
    assert result["a-player"]["position_rank"] == 2
    assert result["z-player"]["positive_reasons"]
    assert result["z-player"]["roster_need"]["depth_shortage"] == 1
    starter_need = {"state": "AVAILABLE", "starter_shortage": 1}
    missing_schedule = waiver_value_ranking(
        [candidate("z-player", "Z Player", .30, .80, 12), candidate("a-player", "A Player", .10, .40, 4)],
        position="TE", season=2026, current_week=5, need=starter_need,
    )
    assert missing_schedule["z-player"]["state"] == "INSUFFICIENT_EVIDENCE"
    scheduled_candidates = [
        candidate("z-player", "Z Player", .30, .80, 12),
        candidate("a-player", "A Player", .10, .40, 4),
    ]
    for item in scheduled_candidates:
        item["waiver_game_context"] = {"game_context_state": "AVAILABLE", "week": 5}
        item["waiver_bye_evidence"] = {"authoritative": True, "freshness_state": "FRESH", "is_current_week_bye": False}
    scheduled = waiver_value_ranking(
        scheduled_candidates, position="TE", season=2026, current_week=5, need=starter_need,
    )
    assert scheduled["z-player"]["position_rank"] == 1


def test_waiver_consensus_ranking_uses_fresh_lower_current_ecr_and_never_usage_as_rank():
    from owner_operations import waiver_consensus_ranking

    def candidate(player_id, name, *, usage_value, ownership="VERIFIED"):
        return {
            "player_id": player_id, "player": name, "position": "TE",
            "candidate_disposition": "PRELIMINARY_SUGGESTION",
            "identity_resolution": {"resolution_state": "RESOLVED"},
            "evidence_context": {
                "ownership_state": ownership, "eligibility_state": "VERIFIED",
                "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API",
            },
            "opportunity_metrics": {"state": "AVAILABLE", "usage": usage_value},
        }

    likely = candidate("likely", "Isaiah Likely", usage_value=99)
    barner = candidate("barner", "AJ Barner", usage_value=1)
    def rank(ecr):
        return {
            "position": "TE", "ecr": ecr, "source_date": "2026-10-13",
            "source_age_seconds": 3600, "horizon": "this_week", "scoring": "PPR",
            "season": 2026, "week": 6, "identity_method": "PUBLISHED_PROVIDER_CROSSWALK",
        }

    results = waiver_consensus_ranking(
        [likely, barner], position="TE", horizon="this_week", season=2026, current_week=6,
        horizon_data={"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {"likely": rank(8), "barner": rank(30)}},
    )
    assert results["likely"]["rank"] == 8
    assert results["likely"]["position_rank"] == 1
    assert results["barner"]["rank"] == 30
    assert results["barner"]["position_rank"] == 2
    assert results["likely"]["freshness_state"] == "FRESH"


def test_waiver_consensus_missing_stale_and_ros_horizon_fail_closed():
    from owner_operations import waiver_consensus_ranking

    candidate = {
        "player_id": "kicker", "player": "Kaimi Fairbairn", "position": "K",
        "candidate_disposition": "PRELIMINARY_SUGGESTION",
        "identity_resolution": {"resolution_state": "RESOLVED"},
        "evidence_context": {
            "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED",
            "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API",
        },
    }
    missing = waiver_consensus_ranking(
        [candidate], position="K", horizon="this_week", season=2026, current_week=6,
        horizon_data={"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {}},
    )
    assert missing["kicker"]["state"] == "UNRANKED"
    assert "No fresh this week" in missing["kicker"]["reason"]

    stale_row = {
        "position": "K", "ecr": 4, "source_date": "2026-10-01",
        "source_age_seconds": 999999, "horizon": "this_week", "scoring": "PPR",
        "season": 2026, "week": 6,
    }
    stale = waiver_consensus_ranking(
        [candidate], position="K", horizon="this_week", season=2026, current_week=6,
        horizon_data={"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {"kicker": stale_row}},
    )
    assert stale["kicker"]["state"] == "UNRANKED"
    assert "freshness is stale" in stale["kicker"]["reason"]

    ros_row = {**stale_row, "source_age_seconds": 3600, "horizon": "rest_of_season", "week": None}
    ros = waiver_consensus_ranking(
        [candidate], position="K", horizon="rest_of_season", season=2026, current_week=6,
        horizon_data={"state": "AVAILABLE", "max_age_seconds": 604800, "ranks": {"kicker": ros_row}},
    )
    assert ros["kicker"]["state"] == "RANKED"
    assert ros["kicker"]["horizon"] == "rest_of_season"


def test_waiver_consensus_route_propagates_current_ecr_to_candidate_and_explanation(monkeypatch):
    rank_row = {
        "position": "WR", "ecr": 12, "source_date": "2026-10-13",
        "source_age_seconds": 3600, "horizon": "this_week", "scoring": "PPR",
        "season": 2026, "week": 3, "identity_method": "PUBLISHED_PROVIDER_CROSSWALK",
    }
    consensus = {
        "source": "FantasyPros consensus via DynastyProcess",
        "horizons": {"this_week": {
            "state": "AVAILABLE", "max_age_seconds": 172800,
            "ranks": {"s-wr": rank_row},
        }, "rest_of_season": {"state": "UNAVAILABLE", "max_age_seconds": 604800, "ranks": {}}},
    }
    response, captured = render_waiver_route(monkeypatch, consensus=consensus, explain_player="Avail WR")
    candidate = next(row for row in captured["preliminary_suggestions"] if row["player"] == "Avail WR")
    outcome = next(row for row in captured["waiver_candidate_outcomes"] if row["player"] == "Avail WR")
    assert response.status_code == 200
    assert candidate["waiver_value_result"]["state"] == "RANKED"
    assert candidate["waiver_value_result"]["rank"] == 12
    assert candidate["waiver_value_result"]["horizon"] == "this_week"
    assert "current-week positional consensus rank 12" in outcome["message"]
    assert outcome["details"]["rankings"]["this_week"]["ecr"] == 12


def test_waiver_consensus_route_uses_ros_rank_only_for_explicit_ros_focus(monkeypatch):
    current = {
        "position": "WR", "ecr": 40, "source_date": "2026-10-13",
        "source_age_seconds": 3600, "horizon": "this_week", "scoring": "PPR",
        "season": 2026, "week": 3,
    }
    ros = {
        "position": "WR", "ecr": 6, "source_date": "2026-10-13",
        "source_age_seconds": 3600, "horizon": "rest_of_season", "scoring": "PPR",
        "season": 2026, "week": None,
    }
    response, captured = render_waiver_route(
        monkeypatch,
        selected_focus="rest_of_season",
        explain_player="Avail WR",
        consensus={"source": "FantasyPros consensus via DynastyProcess", "horizons": {
            "this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {"s-wr": current}},
            "rest_of_season": {"state": "AVAILABLE", "max_age_seconds": 604800, "ranks": {"s-wr": ros}},
        }},
    )
    candidate = next(row for row in captured["preliminary_suggestions"] if row["player"] == "Avail WR")
    outcome = next(row for row in captured["waiver_candidate_outcomes"] if row["player"] == "Avail WR")
    assert response.status_code == 200
    assert candidate["waiver_value_result"]["horizon"] == "rest_of_season"
    assert candidate["waiver_value_result"]["rank"] == 6
    assert "rest-of-season positional consensus rank 6" in outcome["message"]


def test_waiver_route_orders_same_position_options_by_lower_fresh_ecr_not_name(monkeypatch):
    def rank(ecr):
        return {
            "position": "WR", "ecr": ecr, "source_date": "2026-10-13",
            "source_age_seconds": 3600, "horizon": "this_week", "scoring": "PPR",
            "season": 2026, "week": 3,
        }

    response, captured = render_waiver_route(
        monkeypatch,
        extra_pool_candidates=[{
            "player_id": "s-zulu", "name": "Zulu WR", "position": "WR", "team": "ARI",
            "projection": 90.0, "tier": 4,
        }],
        consensus={"source": "FantasyPros consensus via DynastyProcess", "horizons": {
            "this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {"s-wr": rank(40), "s-zulu": rank(5)}},
            "rest_of_season": {"state": "UNAVAILABLE", "max_age_seconds": 604800, "ranks": {}},
        }},
    )
    wr_section = next(section for section in captured["waiver_position_sections"] if section["position"] == "WR")
    assert response.status_code == 200
    assert wr_section["options"][0]["candidate"]["player"] == "Zulu WR"
    assert wr_section["options"][0]["value"]["rank"] == 5
    assert wr_section["options"][1]["candidate"]["player"] == "Avail WR"
    assert wr_section["options"][1]["value"]["rank"] == 40
    assert wr_section["label"] == "BEST SUPPORTED OPTION"


def wr_consensus(ranks):
    def rank(ecr, best=None, worst=None):
        return {"position": "WR", "ecr": ecr, "expert_best_rank": best, "expert_worst_rank": worst, "source_date": "2026-10-13",
                "source_age_seconds": 3600, "horizon": "this_week", "scoring": "PPR", "season": 2026, "week": 3}
    return {"source": "FantasyPros consensus via DynastyProcess", "horizons": {
        "this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {player_id: rank(*values) for player_id, values in ranks.items()}},
        "rest_of_season": {"state": "UNAVAILABLE", "max_age_seconds": 604800, "ranks": {}},
    }}


def test_waiver_route_best_supported_option_is_judged_among_ranked_candidates_only(monkeypatch):
    response, captured = render_waiver_route(
        monkeypatch,
        extra_pool_candidates=[
            {"player_id": "s-zulu", "name": "Zulu WR", "position": "WR", "team": "ARI", "projection": 90.0, "tier": 4},
            {"player_id": "s-able", "name": "Able WR", "position": "WR", "team": "ATL", "projection": 95.0, "tier": 4},
        ],
        consensus=wr_consensus({"s-wr": (40,), "s-zulu": (5,)}),
    )
    html = response.get_data(as_text=True)
    wr_section = next(section for section in captured["waiver_position_sections"] if section["position"] == "WR")
    assert response.status_code == 200
    assert [option["candidate"]["player"] for option in wr_section["options"]] == ["Zulu WR", "Avail WR", "Able WR"]
    assert wr_section["label"] == "BEST SUPPORTED OPTION"
    assert (wr_section["ranked_count"], wr_section["unranked_count"]) == (2, 1)
    assert wr_section["rank_disclosure"] == "2 ranked candidate(s) compared; 1 additional player(s) were unranked and were not used to prove superiority."
    assert wr_section["rank_disclosure"] in html
    able = html[html.index("Able WR ·"):]
    assert able.index("Unranked — not compared") < able.index("</li>")


def test_waiver_route_puts_the_roster_decision_verdict_and_priority_move_first(monkeypatch):
    monkeypatch.setenv("SCHEDULE_EVIDENCE_MAX_AGE_SECONDS", "86400")
    schedule, byes = waiver_route_week_evidence()
    response, captured = render_waiver_route(
        monkeypatch, roster_positions=["WR", "BN", "BN"], schedule_rows=schedule, bye_rows=byes,
        consensus=wr_consensus({"s-owned": (30, 25, 40), "s-wr": (10, 5, 20)}),
    )
    html = response.get_data(as_text=True)
    decision = captured["waiver_decision"]
    move = decision["moves"][0]

    assert response.status_code == 200
    assert decision["verdict"]["state"] == "ACT" and decision["submits_transactions"] is False
    assert (move["decision"], move["kind"], move["urgency"], move["add"]["player_id"], move["over"]["player_id"]) == ("ADD", "CURRENT_WEEK_UPGRADE", "MATERIAL", "s-wr", "s-owned")
    assert move["faab"] == {"state": "UNSUPPORTED", "label": "Advanced FAAB valuation is not yet supported."}
    assert 'data-verdict="ACT"' in html and html.count('<article class="waiver-move"') == 1
    start = html.index('<article class="waiver-move" id="waiver-move-1" data-decision="ADD" data-urgency="MATERIAL">')
    article = html[start:html.index("</article>", start)]
    for line in ("ADD:</strong> Avail WR (DEN WR) · at DAL", "DROP:</strong> Not needed — an active roster spot is open.", "OVER:</strong> Owned WR (WR)",
                 "Expert ranges do not overlap: every published expert rank for Avail WR (5–20) is better than every published expert rank for Owned WR (25–40).",
                 "FAAB:</strong> Value-based bid unavailable.", "REST-OF-SEASON VALUE: UNAVAILABLE"):
        assert line in article
    assert html.index('id="waiver-verdict"') < start < html.index('id="waiver-hold-positions"') < html.index('id="your-waiver-decisions"') < html.index('id="waiver-data-details"')
    assert "VALUE-BASED BID" not in html and "ESTIMATED WINNING BID" not in html
    assert decision["move_checker_focus"]["player_id"] == "s-owned" and captured["selected_player"]["player_id"] == "s-owned"


def test_monitor_move_names_a_candidate_instead_of_an_add_instruction():
    move = {"priority": 1, "decision": "MONITOR", "decision_label": "MONITOR", "kind": "CURRENT_WEEK_UPGRADE", "kind_label": "Current-week upgrade",
            "urgency": "MATERIAL", "position": "K", "add": {"player": "Tyler Bass", "team": "BUF", "position": "K"}, "over": {"player": "Jake Bates", "position": "K"},
            "why": "Current-week K consensus rank 3.9 vs 9.8 (lower is better).", "impact": "Current-week upgrade",
            "reason": "CANDIDATE IMPROVES THE ROSTER, BUT NO SAFE DROP IS VERIFIED.", "monitor_detail": "Jake Bates would become surplus.",
            "faab": {"state": "UNSUPPORTED"}, "fallbacks": [], "disclosures": []}
    html = render_waivers(waiver_decision={"verdict": {"state": "OPTIONAL", "headline": "OPTIONAL"}, "moves": [move]})
    start = html.index('<article class="waiver-move"')
    article = html[start:html.index("</article>", start)]
    assert "1. MONITOR · K · Current-week upgrade · CLEAR EDGE" in article
    assert "CANDIDATE:</strong> Tyler Bass (BUF K)" in article and "ADD:</strong>" not in article and "DROP:</strong>" not in article
    assert "CANDIDATE IMPROVES THE ROSTER, BUT NO SAFE DROP IS VERIFIED." in article and "Save FAAB." not in html


def test_waiver_route_verdict_is_blocked_when_ownership_cannot_be_verified(monkeypatch):
    response, captured = render_waiver_route(monkeypatch, rosters_available=False)
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert captured["waiver_decision"]["verdict"]["state"] == "BLOCKED" and captured["waiver_decision"]["moves"] == []
    assert 'data-verdict="BLOCKED"' in html and '<article class="waiver-move"' not in html and "Save FAAB." not in html
    assert html.index('id="waiver-verdict"') < html.index("Recommendations blocked.") < html.index('id="waiver-priority-moves"')


def test_waiver_route_has_no_transaction_path(monkeypatch):
    import requests
    original_request = requests.sessions.Session.request

    def read_only_request(self, method, url, *args, **kwargs):
        if str(method).upper() != "GET":
            pytest.fail(f"waiver route attempted {method} {url}")
        return original_request(self, method, url, *args, **kwargs)

    monkeypatch.setattr(requests.sessions.Session, "request", read_only_request)
    monkeypatch.setenv("SCHEDULE_EVIDENCE_MAX_AGE_SECONDS", "86400")
    schedule, byes = waiver_route_week_evidence()
    response, captured = render_waiver_route(monkeypatch, roster_positions=["WR", "BN", "BN"], schedule_rows=schedule, bye_rows=byes,
                                             consensus=wr_consensus({"s-owned": (30, 25, 40), "s-wr": (10, 5, 20)}))
    html = response.get_data(as_text=True)

    assert response.status_code == 200 and captured["waiver_decision"]["moves"]
    assert (captured["waiver_decision"]["submits_transactions"], captured["waiver_decision"]["decision_effect"]) == (False, "RECOMMENDATION_ONLY")
    assert all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])
    assert re.findall(r"<form[^>]*>", html) == ['<form method="get" action="/waivers">', '<form method="post" action="/waivers">']
    assert "sleeper.app" not in html.lower() and "api.sleeper" not in html.lower()


@pytest.mark.parametrize("status,injury_status,expected", [
    ("Active", "Questionable", "QUESTIONABLE"), ("Active", "Doubtful", "DOUBTFUL"), ("Active", "Out", "OUT"),
    ("Injured Reserve", "IR", "IR"), ("Active", None, "HEALTHY"),
])
def test_active_roster_status_reports_the_game_designation_instead_of_a_contradiction(status, injury_status, expected):
    from owner_operations import _waiver_candidate_health, _waiver_health_state
    health = _waiver_candidate_health({"status": status, "injury_status": injury_status}, datetime.now(timezone.utc).isoformat(), True)
    assert health["health_status_available"] is True and health["health_blocker"] is None
    assert _waiver_health_state(health["injury_status"]) == expected


def test_active_roster_status_with_ir_designation_stays_contradictory():
    from owner_operations import _waiver_candidate_health
    health = _waiver_candidate_health({"status": "Active", "injury_status": "IR"}, datetime.now(timezone.utc).isoformat(), True)
    assert health["health_status_available"] is False and health["health_blocker"] == "WAIVER_HEALTH_STATUS_CONTRADICTORY"


def sleeper_record(player_id, name, position, team, *, active=True, status="Active", injury=None, gsis=None):
    """A current Sleeper catalog record with no row in the local `players` table."""
    first, _, last = name.partition(" ")
    return {"player_id": player_id, "full_name": name, "first_name": first, "last_name": last, "position": position, "team": team,
            "active": active, "status": status, "injury_status": injury, "gsis_id": gsis}


def position_consensus(position, ranks, **row_overrides):
    def rank(ecr, best=None, worst=None):
        return {"position": position, "ecr": ecr, "expert_best_rank": best, "expert_worst_rank": worst, "source_date": "2026-10-13",
                "source_age_seconds": 3600, "horizon": "this_week", "scoring": "PPR", "season": 2026, "week": 3, **row_overrides}
    return {"source": "FantasyPros consensus via DynastyProcess", "horizons": {
        "this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {player_id: rank(*values) for player_id, values in ranks.items()}},
        "rest_of_season": {"state": "UNAVAILABLE", "max_age_seconds": 604800, "ranks": {}},
    }}


def render_live_universe_route(monkeypatch, **kwargs):
    monkeypatch.setenv("SCHEDULE_EVIDENCE_MAX_AGE_SECONDS", "86400")
    schedule, byes = waiver_route_week_evidence()
    kwargs.setdefault("roster_positions", ["WR", "BN", "BN"])
    return render_waiver_route(monkeypatch, schedule_rows=schedule, bye_rows=byes, **kwargs)


def test_w2_sleeper_only_candidates_reach_the_roster_decision_and_lookup(monkeypatch):
    response, captured = render_live_universe_route(
        monkeypatch,
        catalog_records={"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI"), "s-trade": sleeper_record("s-trade", "Traded Vet", "WR", "PHI")},
        local_rows=[("Traded Vet", "WR", "DAL")],
        consensus=position_consensus("WR", {"s-owned": (30, 25, 40), "s-new": (8, 4, 12), "s-trade": (15, 10, 20), "s-wr": (20, 15, 26)}),
        explain_player="Rookie Star",
    )
    html = response.get_data(as_text=True)
    universe, decision = captured["waiver_universe"], captured["waiver_decision"]
    by_id = {candidate["player_id"]: candidate for candidate in captured["preliminary_suggestions"]}
    move = decision["moves"][0]

    assert response.status_code == 200
    assert universe["universe_state"] == "AVAILABLE" and universe["uses_local_players_table_for_discovery"] is False
    assert (universe["counts"]["candidate"], universe["counts"]["sleeper_only_candidates"], universe["counts"]["prior_pool_candidates"]) == (3, 2, 1)
    assert {"s-new", "s-trade", "s-wr"} <= set(by_id)
    assert by_id["s-new"]["opportunity_identity_state"] != "RESOLVED" and by_id["s-new"]["opportunity_metrics"]["state"] == "UNAVAILABLE"
    assert by_id["s-trade"]["nfl_team"] == "PHI" and by_id["s-trade"]["candidate_discovery"]["local_lineage"]["local_team"] == "DAL"
    assert (decision["verdict"]["state"], move["decision"], move["add"]["player_id"], move["over"]["player_id"]) == ("ACT", "ADD", "s-new", "s-owned")
    assert [backup["player_id"] for backup in move["fallbacks"]] == ["s-trade", "s-wr"] and move["fallbacks"][0]["team"] == "PHI"
    outcome = next(outcome for outcome in captured["waiver_candidate_outcomes"] if outcome["player_id"] == "s-new")
    assert outcome["state"] == "AVAILABLE · RANKED" and outcome["details"]["discovery_state"] == "CURRENT CANDIDATE"
    assert outcome["details"]["local_lineage_note"].startswith("No local preseason row resolves to this player")
    assert 'data-universe-state="AVAILABLE"' in html and "3 available players</strong> from Sleeper" in html and "Discovery: CURRENT CANDIDATE" in html
    assert captured["waiver_universe_funnel"]["reconciles"] is True and captured["source_reads"]["catalog"] == 1
    assert all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])
    assert not any("ORDER BY ranking" in query for query in captured["executed_queries"])


def test_w2_player_rostered_anywhere_in_the_league_is_never_published(monkeypatch):
    response, captured = render_live_universe_route(
        monkeypatch,
        catalog_records={"s-elite": sleeper_record("s-elite", "Elite Rostered", "WR", "BUF")}, other_roster_players=["s-elite"],
        consensus=position_consensus("WR", {"s-owned": (30, 25, 40), "s-elite": (1, 1, 2)}), explain_player="Elite Rostered",
    )
    decision = captured["waiver_decision"]
    assert response.status_code == 200
    assert all(candidate["player_id"] != "s-elite" for candidate in [*captured["preliminary_suggestions"], *captured["monitor_candidates"]])
    assert all((move.get("add") or {}).get("player_id") != "s-elite" for move in decision["moves"]) and decision["verdict"]["state"] != "ACT"
    assert captured["waiver_universe"]["stage_by_player"]["s-elite"] == "ROSTERED"
    [outcome] = captured["waiver_candidate_outcomes"]
    assert (outcome["state"], outcome["message"], outcome["details"]["ownership"]) == ("ROSTERED", "Rostered by another team in this league; not available.", "ROSTERED")
    mine = render_live_universe_route(monkeypatch, explain_player="Owned WR")[1]["waiver_candidate_outcomes"]
    assert [(outcome["state"], outcome["message"]) for outcome in mine] == [("ROSTERED", "Already rostered; not an available waiver candidate.")]


def test_w2_catalog_failure_blocks_without_restoring_the_stale_local_pool(monkeypatch):
    response, captured = render_live_universe_route(monkeypatch, catalog_available=False, consensus=position_consensus("WR", {"s-wr": (5, 4, 6)}))
    html = response.get_data(as_text=True)
    universe = captured["waiver_universe"]
    assert response.status_code == 200
    assert universe["universe_state"] == "BLOCKED" and universe["blockers"] == ["WAIVER_PLAYER_CATALOG_RETRIEVAL_FAILED"]
    assert captured["preliminary_suggestions"] == [] and captured["waiver_decision"]["verdict"]["state"] == "BLOCKED"
    assert 'data-verdict="BLOCKED"' in html and "CANDIDATE UNIVERSE BLOCKED." in html and "Avail WR" not in html
    assert not any("ORDER BY ranking" in query for query in captured["executed_queries"])


@pytest.mark.parametrize("rank_override,ranked", [({}, True), ({"source_age_seconds": 999999}, False), ({"week": 2}, False), ({"scoring": "STD"}, False), (None, False)])
def test_w2_live_candidate_ranks_only_with_fresh_current_week_ppr_consensus(monkeypatch, rank_override, ranked):
    ranks = {"s-owned": (30, 25, 40)}
    consensus = position_consensus("WR", ranks)
    if rank_override is not None:
        consensus["horizons"]["this_week"]["ranks"]["s-new"] = {**position_consensus("WR", {"s-new": (8, 4, 12)})["horizons"]["this_week"]["ranks"]["s-new"], **rank_override}
    response, captured = render_live_universe_route(monkeypatch, catalog_records={"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI")}, consensus=consensus)
    candidate = next(candidate for candidate in captured["preliminary_suggestions"] if candidate["player_id"] == "s-new")
    decision, funnel = captured["waiver_decision"], captured["waiver_universe_funnel"]
    assert response.status_code == 200
    assert candidate["waiver_value_result"]["state"] == ("RANKED" if ranked else "UNRANKED") and funnel["ranked"] == (1 if ranked else 0)
    if ranked:
        assert decision["verdict"]["state"] == "ACT" and decision["moves"][0]["add"]["player_id"] == "s-new"
    else:
        # Unranked is never treated as worse: no PASS and no "save FAAB" claim is made over an unranked candidate.
        assert decision["positions"]["WR"]["status"] == "INSUFFICIENT_EVIDENCE" and decision["verdict"]["state"] == "INSUFFICIENT_EVIDENCE"
        assert decision["verdict"]["save_faab"] is False


@pytest.mark.parametrize("injury,group,move_decision", [(None, "healthy_eligible", "ADD"), ("Questionable", "questionable_monitor_only", "MONITOR"), ("Out", "health_non_actionable", None)])
def test_w2_sleeper_health_designations_keep_w1_semantics(monkeypatch, injury, group, move_decision):
    response, captured = render_live_universe_route(
        monkeypatch, catalog_records={"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI", injury=injury)},
        consensus=position_consensus("WR", {"s-owned": (30, 25, 40), "s-new": (8, 4, 12)}),
    )
    funnel, decision = captured["waiver_universe_funnel"], captured["waiver_decision"]
    # Avail WR is the other healthy live candidate in this league; Avail RB has no lineup slot here.
    expected_health = {"healthy_eligible": 1, "questionable_monitor_only": 0, "health_non_actionable": 0, "health_unverified": 0}
    expected_health[group] += 1
    assert response.status_code == 200 and funnel["health"] == expected_health and funnel["reconciles"] is True
    moves = [move for move in decision["moves"] if (move.get("add") or {}).get("player_id") == "s-new"]
    assert [move["decision"] for move in moves] == ([move_decision] if move_decision else [])
    if injury == "Questionable":
        assert moves[0]["reason"] == "HEALTH DESIGNATION PREVENTS A SUPPORTED ADD."
    assert (injury is None) == any(candidate["player_id"] == "s-new" for candidate in captured["preliminary_suggestions"])


@pytest.mark.parametrize("verdict,ranks,options", [
    ("ACT", {"s-owned": (30, 25, 40), "s-new": (8, 4, 12)}, {}),
    ("OPTIONAL", {"s-owned": (30, 25, 40), "s-new": (20, 10, 35)}, {}),
    ("PASS", {"s-owned": (8, 5, 10), "s-new": (40, 35, 45), "s-wr": (50, 45, 55)}, {}),
    ("INSUFFICIENT_EVIDENCE", None, {}),
    ("BLOCKED", {"s-owned": (30, 25, 40), "s-new": (8, 4, 12)}, {"rosters_available": False}),
])
def test_w2_every_w1_verdict_survives_live_candidate_input(monkeypatch, verdict, ranks, options):
    consensus = position_consensus("WR", ranks) if ranks else {"source": "FantasyPros consensus via DynastyProcess", "horizons": {}}
    response, captured = render_live_universe_route(monkeypatch, catalog_records={"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI")}, consensus=consensus, **options)
    decision = captured["waiver_decision"]
    assert response.status_code == 200 and decision["verdict"]["state"] == verdict
    assert f'data-verdict="{verdict}"' in response.get_data(as_text=True) and decision["submits_transactions"] is False
    if verdict in {"ACT", "OPTIONAL"}:
        assert decision["moves"][0]["add"]["player_id"] == "s-new"
    if verdict == "PASS":
        # This fixture publishes no rest-of-season ranks, so the pass is current-week only and "Save FAAB" is withheld (W3).
        assert decision["verdict"]["save_faab"] is False and decision["moves"] == []
    if verdict == "BLOCKED":
        assert captured["preliminary_suggestions"] == [] and captured["waiver_universe"]["universe_state"] == "BLOCKED"


def test_w2_defense_identity_and_ownership_flow_through_the_roster_decision(monkeypatch):
    defenses = {team: {"player_id": team, "first_name": first, "last_name": last, "position": "DEF", "team": team, "active": True, "injury_status": None}
                for team, first, last in (("SF", "San Francisco", "49ers"), ("SEA", "Seattle", "Seahawks"), ("NE", "New England", "Patriots"))}
    response, captured = render_live_universe_route(
        monkeypatch, roster_positions=["DEF", "BN", "BN"], catalog_records=defenses, other_roster_players=["NE"],
        roster_overrides={0: {"players": ["s-owned", "SF"], "starters": ["SF"]}},
        consensus=position_consensus("DEF", {"SF": (20, 15, 25), "SEA": (5, 3, 8), "NE": (1, 1, 2)}),
    )
    decision = captured["waiver_decision"]
    defense_candidates = [candidate for candidate in captured["preliminary_suggestions"] if candidate["position"] == "DEF"]
    assert response.status_code == 200
    assert [(candidate["player_id"], candidate["player"], candidate["nfl_team"]) for candidate in defense_candidates] == [("SEA", "Seattle Seahawks", "SEA")]
    assert captured["waiver_universe"]["stage_by_player"]["NE"] == captured["waiver_universe"]["stage_by_player"]["SF"] == "ROSTERED"
    assert (decision["moves"][0]["add"]["player_id"], decision["moves"][0]["over"]["player_id"], decision["moves"][0]["position"]) == ("SEA", "SF", "DEF")


def test_w2_large_live_universe_keeps_the_manager_page_compact(monkeypatch):
    ranks = {"s-owned": (30, 25, 40), **{f"s-deep-{index}": (40 + index, 35 + index, 45 + index) for index in range(0, 200, 4)}}
    response, captured = render_live_universe_route(monkeypatch, extra_candidate_count=200, consensus=position_consensus("WR", ranks))
    html = response.get_data(as_text=True)
    funnel = captured["waiver_universe_funnel"]
    assert response.status_code == 200 and captured["source_reads"]["catalog"] == 1
    # 200 deep WRs plus Avail WR; Avail RB has no lineup slot in this WR-only league.
    assert captured["waiver_universe"]["counts"]["candidate"] == funnel["published"] == 201 and funnel["reconciles"] is True
    assert captured["waiver_universe"]["counts"]["position_not_in_league"] == 1
    assert html.count('<article class="waiver-move"') <= 3 and len(captured["waiver_more_available"]) <= 12
    assert all(len(section["options"]) <= 3 for section in captured["waiver_position_sections"])
    assert '<article class="manager-outcome"' not in html and "Deep Candidate 199" not in html
    assert all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])


def test_waiver_value_ranking_ties_and_fails_closed_for_stale_or_unsupported_positions():
    from owner_operations import waiver_value_ranking

    def candidate(player_id, value, freshness="FRESH", position="TE"):
        return {
            "player_id": player_id,
            "position": position,
            "candidate_disposition": "PRELIMINARY_SUGGESTION",
            "identity_resolution": {"resolution_state": "RESOLVED"},
            "opportunity_identity_state": "RESOLVED",
            "evidence_context": {
                "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED",
                "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API",
            },
            "opportunity_metrics": {"state": "AVAILABLE", "rows": [
                {"season": 2026, "week": week, "freshness_state": freshness, "target_share": .2,
                 "route_participation": .6, "fantasy_points_ppr": value}
                for week in (3, 4)
            ]},
        }

    tied = waiver_value_ranking(
        [candidate("first", 8), candidate("second", 8)],
        position="TE", season=2026, current_week=5, need={},
    )
    assert tied["first"]["state"] == tied["second"]["state"] == "TIED"
    assert tied["first"]["position_rank"] == tied["second"]["position_rank"] == 1

    route_first = candidate("route-first", 12)
    production_first = candidate("production-first", 8)
    for row in route_first["opportunity_metrics"]["rows"]:
        row.update(target_share=.1, route_participation=.9)
    for row in production_first["opportunity_metrics"]["rows"]:
        row.update(target_share=.3, route_participation=.5)
    tradeoff = waiver_value_ranking(
        [route_first, production_first],
        position="TE", season=2026, current_week=5, need={},
    )
    assert tradeoff["route-first"]["state"] == tradeoff["production-first"]["state"] == "INCOMPARABLE"
    assert tradeoff["route-first"]["recommendation"] == "NO_CLEAR_WINNER"

    stale = waiver_value_ranking(
        [candidate("first", 12, freshness="STALE"), candidate("second", 8, freshness="STALE")],
        position="TE", season=2026, current_week=5, need={},
    )
    assert stale["first"]["position_rank"] is None
    assert any("matching fresh completed weeks" in reason for reason in stale["first"]["missing_important_statistics"])

    defenses = waiver_value_ranking(
        [candidate("kc", 12, position="DEF"), candidate("ari", 8, position="DEF")],
        position="DEF", season=2026, current_week=5, need={},
    )
    assert defenses["kc"]["position_rank"] is None
    assert defenses["kc"]["state"] == "INSUFFICIENT_EVIDENCE"


def test_waiver_qb_value_ranking_uses_published_passing_production_and_usage():
    from owner_operations import waiver_value_ranking

    candidate = {
        "player_id": "qb-1",
        "position": "QB",
        "candidate_disposition": "PRELIMINARY_SUGGESTION",
        "identity_resolution": {"resolution_state": "RESOLVED"},
        "opportunity_identity_state": "RESOLVED",
        "evidence_context": {
            "ownership_state": "VERIFIED", "eligibility_state": "VERIFIED",
            "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API",
        },
        "opportunity_metrics": {"state": "AVAILABLE", "rows": [
            {"season": 2026, "week": week, "freshness_state": "FRESH", "fantasy_points_ppr": 20,
             "carries": 3, "snap_share": .95}
            for week in (3, 4)
        ]},
        "recent_production": {"state": "AVAILABLE", "rows": [
            {"season": 2026, "week": week, "freshness_state": "FRESH", "passing_yards": 250 + week,
             "passing_tds": 2, "passing_interceptions": 1, "rushing_yards": 15}
            for week in (3, 4)
        ]},
    }
    result = waiver_value_ranking(
        [candidate], position="QB", season=2026, current_week=5, need={},
    )

    assert result["qb-1"]["state"] == "RANKED"
    assert "passing_yards" in {stat["field"] for stat in result["qb-1"]["statistics_used"]}


def test_waiver_bid_contracts_do_not_call_budget_guardrail_a_winning_bid():
    from owner_operations import waiver_bid_estimates

    estimates = waiver_bid_estimates({"player": "Candidate"}, {"state": "AVAILABLE", "remaining": 79, "budget": 100})
    assert estimates["value_based_bid"]["state"] == "UNAVAILABLE"
    assert estimates["estimated_winning_bid"]["state"] == "UNAVAILABLE"
    assert estimates["maximum_bid"]["state"] == "UNAVAILABLE"
    assert estimates["maximum_bid"]["remaining_faab"] == 79
    assert estimates["market_demand"]["likely_competitors"] == []


def test_waiver_acquisition_evaluation_keeps_flex_duration_and_faab_states_distinct():
    from owner_operations import waiver_acquisition_evaluation

    candidate = {
        "candidate_disposition": "PRELIMINARY_SUGGESTION",
        "recommendation_state": "PRELIMINARY_SUGGESTION",
        "player_id": "candidate",
        "player": "Candidate",
        "position": "WR",
        "projection": None,
        "evidence_context": {"ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"},
    }
    needs = {
        "WR": {"state": "AVAILABLE", "position": "WR", "starter_shortage": 0, "depth_shortage": 0},
        "FLEX": {"state": "AVAILABLE", "position": "FLEX", "starter_shortage": 1, "depth_shortage": 1, "drivers": ["One FLEX starter slot is uncovered."]},
    }
    settings = {"state": "AVAILABLE", "full_ppr": True, "flex_eligible_positions": ["RB", "WR", "TE"]}
    guidance = {"comparison": {"state": "PRELIMINARY", "difference": 4.0, "latest_difference": 2.0, "candidate_wins": 3, "weeks": [{"season": 2026, "week": week} for week in (1, 2, 3)], "reason": "Fresh matched Full-PPR comparison favors the candidate."}, "provisional_bid": {"state": "PROVISIONAL", "low": 4, "high": 8, "reason": "4-8% of remaining FAAB. Not a projected winning bid."}}
    evaluation = waiver_acquisition_evaluation(candidate, needs, settings, guidance, {"state": "AVAILABLE", "remaining": 79})

    assert evaluation["horizon"] == "IMMEDIATE"
    assert evaluation["affected_slot"] == "FLEX"
    assert evaluation["would_start"] == "YES"
    assert evaluation["suggested_drop"]["player"] is None
    assert evaluation["faab"]["state"] == "NO_BID"
    assert evaluation["faab"]["category"] == "NONE"
    assert evaluation["faab"]["remaining"] == 79
    assert evaluation["faab"]["low"] == evaluation["faab"]["high"] == 0

    missing_full_ppr = waiver_acquisition_evaluation(candidate, needs, {**settings, "full_ppr": None})
    assert missing_full_ppr["horizon"] == "UNAVAILABLE"
    assert missing_full_ppr["would_start"] == "UNCERTAIN"
    assert "FULL_PPR_SETTINGS_UNAVAILABLE" in missing_full_ppr["blockers"]


def test_pagewide_directional_gate_requires_fresh_position_relevant_change():
    from owner_operations import waiver_acquisition_evaluation

    candidate = {
        "candidate_disposition": "PRELIMINARY_SUGGESTION",
        "recommendation_state": "PRELIMINARY_SUGGESTION",
        "player_id": "candidate", "player": "RB Candidate", "position": "RB",
        "evidence_context": {"ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"},
        "opportunity_metrics": {"state": "AVAILABLE", "rows": [{"freshness_state": "FRESH"}]},
        "player_comparison": {"what_changed": {"state": "AVAILABLE", "changes": [{"field": "snap_share", "direction": "UP"}]}},
    }
    need = {"RB": {"state": "AVAILABLE", "position": "RB", "starter_shortage": 0, "depth_shortage": 1}}
    settings = {"state": "AVAILABLE", "full_ppr": True}
    irrelevant = waiver_acquisition_evaluation(candidate, need, settings)
    stale = waiver_acquisition_evaluation({**candidate, "opportunity_metrics": {"state": "AVAILABLE", "rows": [{"freshness_state": "STALE"}]}}, need, settings)

    assert irrelevant["evidence_relevance"] == "SCREENING_ONLY"
    assert irrelevant["action"] == "NO_RECOMMENDATION"
    assert stale["evidence_relevance"] == "SCREENING_ONLY"
    assert stale["action"] == "NO_RECOMMENDATION"


def selected_comparison_fixture(selected_points=(10, 10, 10), candidate_points=(15, 15, 15), *, selected_starter=False, candidate_position="WR", selected_snap=None, candidate_snap=None, selected_weeks=(1, 2, 3), candidate_weeks=(1, 2, 3), selected_production_state="AVAILABLE", roster_coverage_complete=True, current_position_count=5, flex_need=False, focus="all", selected_changes=None, candidate_changes=None, selected_opportunity=None, candidate_opportunity=None, include_guidance=True):
    from owner_operations import waiver_selected_player_comparison

    def production(points, weeks, state="AVAILABLE"):
        return {"state": state, "rows": [
            {"season": 2026, "week": week, "fantasy_points_ppr": points[index], "scoring_format": "FULL_PPR", "freshness_state": "FRESH"}
            for index, week in enumerate(weeks)
        ] if state == "AVAILABLE" else [], "blockers": [] if state == "AVAILABLE" else ["OPPORTUNITY_DATA_STALE"]}

    def snap(value):
        return {"state": "AVAILABLE", "rows": [{"season": 2026, "week": 3, "snap_share": value, "freshness_state": "FRESH"}], "blockers": []} if value is not None else {"state": "UNAVAILABLE", "rows": [], "blockers": ["SNAP_SHARE_UNAVAILABLE"]}

    selected = {"source_player_id": "s-selected", "player_id": "s-selected", "player": "Selected WR", "position": "WR", "sleeper_current_starter": selected_starter,
                "recent_production": production(selected_points, selected_weeks, selected_production_state), "snap_share": snap(selected_snap),
                "player_comparison": {"what_changed": {"state": "AVAILABLE" if selected_changes else "INSUFFICIENT_EVIDENCE", "changes": selected_changes or []}},
                "opportunity_metrics": selected_opportunity or {"state": "UNAVAILABLE", "rows": [], "blockers": ["OPPORTUNITY_READER_NO_ROWS"]}}
    candidate = {
        "player_id": "s-candidate", "player": "Available WR", "position": candidate_position,
        "candidate_disposition": "PRELIMINARY_SUGGESTION", "recommendation_state": "PRELIMINARY_SUGGESTION",
        "identity_resolution": {"resolution_state": "RESOLVED"},
        "evidence_context": {"ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"},
        "recent_production": production(candidate_points, candidate_weeks), "snap_share": snap(candidate_snap),
        "player_comparison": {"what_changed": {"state": "AVAILABLE" if candidate_changes else "INSUFFICIENT_EVIDENCE", "changes": candidate_changes or []}},
        "opportunity_metrics": candidate_opportunity or {"state": "UNAVAILABLE", "rows": [], "blockers": ["OPPORTUNITY_READER_NO_ROWS"]},
        "roster_guidance": {"s-selected": {"authority": "PROVISIONAL", "this_week": {"action": "REVIEW_ADD"}, "rest_of_season": {"action": "MONITOR"}, "provisional_bid": {"state": "PROVISIONAL", "low": 4, "high": 8, "reason": "4-8% remaining FAAB. Not a projected winning bid."}}},
    }
    if not include_guidance:
        candidate.pop("roster_guidance", None)
    roster = [selected] + [{"position": "WR"} for _ in range(current_position_count - 1)]
    needs = {"WR": {"state": "AVAILABLE", "position": "WR", "required_starters": 2, "depth_target": 4}}
    if flex_need:
        needs["FLEX"] = {"state": "AVAILABLE", "position": "FLEX", "starter_shortage": 1}
    settings = {"state": "AVAILABLE", "full_ppr": True, "flex_eligible_positions": ["RB", "WR", "TE"]}
    result = waiver_selected_player_comparison(selected, candidate, needs, settings, {"state": "AVAILABLE", "remaining": 79}, roster_coverage_complete, roster, 2026, focus)
    return result


def test_selected_player_comparison_adds_better_bench_player_with_safe_budgeted_drop():
    result = selected_comparison_fixture()

    assert result["selected_player_id"] == "s-selected"
    assert result["candidate_id"] == "s-candidate"
    assert result["decision"] == "ADD"
    assert result["suggested_drop"]["player_id"] == "s-selected"
    assert result["comparison_summary"]["candidate_average"] == 15.0
    assert result["comparison_summary"]["selected_average"] == 10.0
    assert result["comparison_summary"]["difference"] == 5.0
    assert result["comparison_summary"]["sample_size"] == 3
    assert result["faab"]["state"] == "PROVISIONAL"
    assert result["faab"]["high"] <= result["faab"]["remaining"] == 79
    assert {"expected role", "acquisition duration", "player news"} <= set(result["missing_evidence"])
    assert result["evidence_level"] == "PRELIMINARY"

    season_focus = selected_comparison_fixture(focus="rest_of_season")
    assert season_focus["decision"] == "MONITOR"
    assert season_focus["faab"]["state"] == "NO_BID"
    assert season_focus["suggested_drop"]["player_id"] is None

    missing_bid_inputs = selected_comparison_fixture(include_guidance=False)
    assert missing_bid_inputs["decision"] == "ADD"
    assert missing_bid_inputs["faab"]["state"] == "PROVISIONAL"
    assert missing_bid_inputs["faab"]["high"] <= missing_bid_inputs["faab"]["remaining"]


def test_selected_player_comparison_holds_better_selected_player_and_preserves_zero():
    result = selected_comparison_fixture(selected_points=(0, 10, 20), candidate_points=(0, 5, 10))

    assert result["decision"] == "HOLD"
    assert result["comparison_summary"]["weeks"] == [{"season": 2026, "week": week} for week in (1, 2, 3)]
    assert result["comparison_summary"]["candidate_average"] == 5.0
    assert result["comparison_summary"]["selected_average"] == 10.0
    assert result["faab"] == {"state": "NO_BID", "low": 0, "high": 0, "category": "NONE", "rationale": "No bid is suggested for HOLD."}


def test_selected_player_comparison_treats_snap_only_as_screening_and_blocks_unsafe_drop():
    partial = selected_comparison_fixture(
        selected_production_state="BLOCKED", selected_snap=None, candidate_snap=0.91,
    )
    matched_usage = selected_comparison_fixture(
        selected_production_state="BLOCKED", selected_snap=0.86, candidate_snap=0.91,
    )
    unsafe_drop = selected_comparison_fixture(current_position_count=4)
    starter = selected_comparison_fixture(selected_starter=True)

    assert partial["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert partial["comparison_summary"]["state"] == "SCREENING_ONLY"
    assert matched_usage["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert matched_usage["comparison_summary"]["state"] == "SCREENING_ONLY"
    assert unsafe_drop["decision"] == "HOLD"
    assert unsafe_drop["suggested_drop"]["player_id"] is None
    assert starter["decision"] == "HOLD"
    assert starter["suggested_drop"]["player_id"] is None


def test_selected_player_comparison_allows_directional_matched_position_opportunity_monitor():
    selected_usage = {"state": "AVAILABLE", "rows": [{"season": 2026, "week": 4, "target_share": 0.20, "touch_share": 0.18, "freshness_state": "FRESH"}]}
    candidate_usage = {"state": "AVAILABLE", "rows": [{"season": 2026, "week": 4, "target_share": 0.31, "touch_share": 0.28, "freshness_state": "FRESH"}]}
    result = selected_comparison_fixture(
        selected_production_state="BLOCKED",
        selected_opportunity=selected_usage,
        candidate_opportunity=candidate_usage,
    )

    assert result["decision"] == "MONITOR"
    assert result["relevance_class"] == "DIRECTIONAL_SIGNAL"
    assert result["comparison_summary"]["metric"] == "matched_position_opportunity"
    assert result["comparison_summary"]["delta"]["target_share"] == pytest.approx(0.11)
    assert result["faab"]["state"] == "NO_BID"


def test_selected_player_comparison_adds_supported_flex_candidate_with_matched_full_ppr():
    result = selected_comparison_fixture(candidate_position="RB", flex_need=True)

    assert result["decision"] == "ADD"
    assert result["candidate_position"] == "RB"
    assert result["comparison_summary"]["candidate_average"] == 15.0
    assert result["comparison_summary"]["selected_average"] == 10.0
    assert result["suggested_drop"]["player_id"] == "s-selected"
    assert "CANDIDATE_POSITION_NOT_RELEVANT_TO_SELECTED_PLAYER" not in result["blockers"]
    assert result["faab"]["state"] == "PROVISIONAL"
    assert result["faab"]["category"] == "FLEX_CHALLENGER"
    assert result["faab"]["remaining"] == 79
    assert result["faab"]["high"] <= 79


def test_cross_position_snap_share_alone_is_screening_not_a_named_monitor():
    result = selected_comparison_fixture(
        candidate_position="RB", candidate_snap=0.72, selected_snap=0.5,
        selected_production_state="BLOCKED", flex_need=True,
    )

    assert result["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert result["comparison_summary"]["state"] == "SCREENING_ONLY"
    assert "no direct cross-position points comparison" in result["comparison_summary"]["disclosure"].lower()


def test_selected_player_comparison_uses_separate_cohorts_without_direct_difference():
    result = selected_comparison_fixture(selected_weeks=(1, 2), candidate_weeks=(3, 4))

    assert result["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert result["comparison_summary"]["state"] == "SCREENING_ONLY"
    assert "difference" not in result["comparison_summary"]
    assert "candidate_average" not in result["comparison_summary"]
    assert "selected_average" not in result["comparison_summary"]
    assert "screening-only evidence" in result["comparison_summary"]["reason"]


def test_selected_player_comparison_uses_what_changed_from_both_players_as_monitor_context():
    result = selected_comparison_fixture(
        selected_production_state="BLOCKED",
        selected_changes=[{"field": "carry_share", "direction": "DOWN", "label": "Carry Share", "display": "carry share down"}],
        candidate_changes=[{"field": "target_share", "direction": "UP", "label": "Target Share", "display": "target share up"}],
    )

    assert result["decision"] == "MONITOR"
    assert result["comparison_summary"]["state"] == "PARTIAL"
    assert "difference" not in result["comparison_summary"]
    assert any("Candidate: target share up" in reason for reason in result["reasons"])
    assert result["comparison_summary"]["selected_changes"][0]["display"] == "carry share down"


def test_selected_player_decline_alone_does_not_make_every_candidate_monitor():
    result = selected_comparison_fixture(
        selected_production_state="BLOCKED",
        selected_changes=[{"field": "carry_share", "direction": "DOWN", "label": "Carry Share", "display": "carry share down"}],
    )

    assert result["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert result["relevance_class"] == "SCREENING_ONLY"
    assert result["candidate_id"] == "s-candidate"
    assert not any("Selected player" in reason for reason in result["reasons"])


def test_selected_comparison_shows_exact_stale_production_blocker():
    result = selected_comparison_fixture(selected_production_state="BLOCKED")

    assert result["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert "selected player recent_production: OPPORTUNITY_DATA_STALE" in result["missing_evidence"]


def test_news_identity_uses_only_unique_lineage_complete_gsis_espn_crosswalk():
    from owner_operations import resolve_espn_news_identity

    player = {"sleeper_espn_id": None, "opportunity_identity_state": "RESOLVED", "opportunity_player_id": "gsis-1"}
    lineage = {"source_authority": "automated:nflverse", "retrieved_at": COMPARISON_NOW, "coverage_state": "COMPLETE"}
    resolved = resolve_espn_news_identity(player, [{"gsis_id": "gsis-1", "espn_id": "4241474"}], lineage)
    ambiguous = resolve_espn_news_identity(player, [{"gsis_id": "gsis-1", "espn_id": "4241474"}, {"gsis_id": "gsis-1", "espn_id": "4241475"}], lineage)
    unverified = resolve_espn_news_identity(player, [{"gsis_id": "gsis-1", "espn_id": "4241474"}], {**lineage, "coverage_state": "PARTIAL"})

    assert resolved == {"state": "RESOLVED", "espn_id": "4241474", "method": "NFLVERSE_UNIQUE_GSIS_ESPN_CROSSWALK", "blockers": []}
    assert ambiguous["state"] == "UNAVAILABLE"
    assert ambiguous["blockers"] == ["ESPN_NEWS_IDENTITY_AMBIGUOUS"]
    assert unverified["state"] == "UNAVAILABLE"
    assert unverified["blockers"] == ["ESPN_NEWS_IDENTITY_CROSSWALK_UNVERIFIED"]


def test_selected_player_comparison_blocks_identity_ownership_and_irrelevant_positions():
    from owner_operations import waiver_selected_player_comparison

    candidate = {
        "player_id": "bad", "position": "K", "candidate_disposition": "PRELIMINARY_SUGGESTION",
        "identity_resolution": {"resolution_state": "AMBIGUOUS", "blocker": "WAIVER_CANDIDATE_ID_AMBIGUOUS"},
        "evidence_context": {"ownership_state": "UNAVAILABLE", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"},
    }
    result = waiver_selected_player_comparison({"source_player_id": "selected", "player": "Selected", "position": "WR"}, candidate, {}, {}, roster_coverage_complete=True)

    assert result["decision"] == "BLOCKED"
    assert result["suggested_drop"]["player_id"] is None
    assert "WAIVER_CANDIDATE_ID_AMBIGUOUS" in result["blockers"]
    assert "WAIVER_CANDIDATE_OWNERSHIP_UNVERIFIED" in result["blockers"]
    assert "CANDIDATE_POSITION_NOT_RELEVANT_TO_SELECTED_PLAYER" in result["blockers"]


def test_waiver_candidate_confidence_does_not_depend_on_consensus_verification():
    from owner_operations import waiver_candidate_context

    candidate = preliminary_candidate(recent_production={"state": "AVAILABLE", "rows": [{"week": 3, "fantasy_points_ppr": 8.0, "scoring_format": "FULL_PPR", "freshness_state": "FRESH"}]})
    needs = {"WR": {"state": "AVAILABLE", "strategic_need": "ADD_DEPTH", "drivers": ["WR depth is below target."]}}
    verified = waiver_candidate_context(candidate, [], needs, "VERIFIED")
    unverified = waiver_candidate_context(candidate, [], needs, "UNVERIFIED")

    assert verified["confidence"] == unverified["confidence"]
    assert verified["risk"] == unverified["risk"]
    assert "ranking" not in verified["confidence"].lower()


def test_waiver_route_ownership_blocked_publishes_no_candidates_or_comparisons(monkeypatch):
    response, captured = render_waiver_route(monkeypatch, rosters_available=False)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert captured["waiver_evidence"]["allowed"] is False
    assert captured["recommendations"] == []
    assert "Recommendations blocked" in html
    assert "Player comparison \u00b7 informational context" not in html


def render_trust_panel(candidates):
    templates = Environment(loader=FileSystemLoader(Path(__file__).parents[1] / "templates"))
    return templates.get_template("_waiver_trust_panel.html").render(waiver_evidence={"ownership": {}, "eligibility": {}}, waiver_candidates=candidates)


def trust_panel_article(rendered, player):
    start = rendered.index(f"<h4>{player} ")
    return rendered[start:rendered.index("</article>", start)]


def supported_trust_candidate():
    from owner_operations import waiver_player_comparison
    candidate = resolved_candidate(
        need=1, projection=120.0, faab=9,
        recent_production={"state": "AVAILABLE", "rows": [{"week": 2, "fantasy_points_ppr": 0.0}, {"week": 1, "fantasy_points_ppr": 14.2}]},
        evidence_context={
            "roster_fit": {"state": "AVAILABLE", "label": "addresses an active need"},
            "opportunity": {"state": "AVAILABLE", "reason": "Targets: 7; carries: 0; target share: 0.27."},
            "confidence": "supported evidence",
            "risk": ["no additional evidence-backed risk identified"],
            "suggested_drop": {"state": "INFORMATIONAL_ONLY", "player": "Bench WR"},
            "role": {"state": "UNAVAILABLE"}, "duration": {"state": "UNAVAILABLE"},
        },
    )
    candidate["player_comparison"] = waiver_player_comparison(candidate)
    return candidate


def test_trust_panel_displays_supported_candidate_evidence():
    article = trust_panel_article(render_trust_panel([supported_trust_candidate()]), "Avail WR")
    assert "<strong>Recent Production:</strong> Wk 2: 0.0 Full-PPR pts (2 supported weeks)" in article
    assert "<strong>Usage Evidence:</strong> Targets: 7; carries: 0; target share: 0.27." in article
    assert "<strong>What Changed:</strong> +3 targets" in article
    assert "Confidence: supported evidence" in article
    assert "Roster fit: addresses an active need" in article
    assert "Suggested drop: Unavailable" in article
    assert "FAAB: Unavailable" in article
    assert "Bench WR" not in article
    assert "$9" not in article
    assert "UNAVAILABLE" not in article
    assert "Expected role: Unavailable" in article and "Opportunity duration: Unavailable" in article


def test_trust_panel_keeps_missing_candidate_evidence_unavailable():
    article = trust_panel_article(render_trust_panel([{"player": "Bare RB", "position": "RB", "need": None, "projection": None, "faab": None}]), "Bare RB")
    for text in (
        "<strong>Recent Production:</strong> UNAVAILABLE",
        "<strong>Usage Evidence:</strong> UNAVAILABLE",
        "<strong>What Changed:</strong> UNAVAILABLE",
        "Confidence: Unavailable",
        "Risk: Unavailable",
        "Suggested drop: Unavailable",
        "Roster fit: Not supported",
        "FAAB: Unavailable",
    ):
        assert text in article


def test_trust_panel_shows_partial_evidence_field_by_field():
    candidate = supported_trust_candidate()
    candidate["recent_production"] = {"state": "BLOCKED", "rows": [{"week": 2, "fantasy_points_ppr": 9.0}]}
    candidate["evidence_context"] = {**candidate["evidence_context"], "opportunity": {"state": "UNAVAILABLE", "reason": "no row"}}
    candidate["player_comparison"] = {"what_changed": {"state": "INSUFFICIENT_EVIDENCE", "changes": []}}
    article = trust_panel_article(render_trust_panel([candidate]), "Avail WR")
    assert "<strong>Recent Production:</strong> UNAVAILABLE" in article
    assert "<strong>Usage Evidence:</strong> UNAVAILABLE" in article
    assert "<strong>What Changed:</strong> UNAVAILABLE" in article
    assert "Confidence: supported evidence" in article and "Roster fit: addresses an active need" in article


def test_waiver_route_trust_panel_uses_candidate_evidence_without_changing_publication(monkeypatch):
    response, captured = render_waiver_route(monkeypatch)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    panel = html[html.index('<section class="card waiver-trust-panel">'):]
    wr = trust_panel_article(panel, "Avail WR")
    assert "<strong>Usage Evidence:</strong> Targets:" in wr
    assert "<strong>What Changed:</strong> +3 targets" in wr
    assert "Confidence: " in wr and "Confidence: Unavailable" not in wr
    assert "Avail RB" not in panel
    assert "<strong>Recent Production:</strong> UNAVAILABLE" in wr
    view = published_view(captured["preliminary_suggestions"])
    monkeypatch.undo()
    assert view == published_view(render_waiver_route(monkeypatch)[1]["preliminary_suggestions"])
    assert len(view) == 1


def test_manager_waiver_view_does_not_promote_alphabetical_options():
    options = [
        {"candidate": {"player": "Arizona Cardinals", "nfl_team": "ARI", "position": "DEF"},
         "claim": None, "game_context": {"game_context_state": "UNAVAILABLE"},
         "bye_evidence": {"authoritative": False}},
        {"candidate": {"player": "Atlanta Falcons", "nfl_team": "ATL", "position": "DEF"},
         "claim": None, "game_context": {"game_context_state": "UNAVAILABLE"},
         "bye_evidence": {"authoritative": False}},
        {"candidate": {"player": "Baltimore Ravens", "nfl_team": "BAL", "position": "DEF"},
         "claim": None, "game_context": {"game_context_state": "UNAVAILABLE"},
         "bye_evidence": {"authoritative": False}},
    ]
    section = {
        "position": "DEF", "label": "PLAYERS TO CONSIDER",
        "need": {"state": "AVAILABLE", "strategic_need": "NO_ACTION"},
        "need_message": "No current DEF starter or depth shortage is verified.",
        "explanation": "These are comparable verified options. The display order is not a quality ranking.",
        "options": options, "more_options": [], "available_count": 3,
        "priority_need": False,
    }
    html = render_waivers(waiver_position_sections=[section])
    primary = html[html.index('id="your-waiver-decisions"'):html.index('<details class="manager-waiver"')]
    assert "Arizona Cardinals" in primary and "Atlanta Falcons" in primary and "Baltimore Ravens" in primary
    assert "comparable verified options" in primary
    assert "display order is not a quality ranking" in primary
    assert "BEST SUPPORTED OPTION" not in primary
    assert 'id="waiver-data-details"' in html
    assert '<details class="manager-waiver" id="waiver-data-details">' in html


def test_manager_waiver_view_explains_slot_fill_and_keeps_bid_and_drop_qualified():
    claim = {
        "candidate": "Free K", "candidate_team": "SEA", "candidate_position": "K",
        "manager_reason": "Fills the verified required K starter slot; no player-value advantage is claimed.",
        "faab": {"state": "PROVISIONAL", "recommended": 2, "low": 1, "high": 3, "remaining": 79, "rationale": "Small provisional one-week guardrail."},
        "conditional_drop": {"state": "CONDITIONAL", "reason": "Only if a roster slot must be opened."},
    }
    option = {
        "candidate": {"player": "Free K", "nfl_team": "SEA", "position": "K"},
        "claim": claim,
        "game_context": {"game_context_state": "AVAILABLE", "week": 6, "venue": "HOME", "opponent": "SF"},
        "bye_evidence": {"authoritative": True, "freshness_state": "FRESH", "is_current_week_bye": False},
    }
    fallback = {
        "candidate": {"player": "Fallback K", "nfl_team": "CHI", "position": "K"},
        "claim": {
            "candidate": "Fallback K", "candidate_team": "CHI", "candidate_position": "K",
            "faab": {"state": "PROVISIONAL", "recommended": 1, "low": 1, "high": 2},
        },
        "game_context": {"game_context_state": "AVAILABLE", "week": 6, "venue": "AWAY", "opponent": "ATL"},
        "bye_evidence": {"authoritative": True, "freshness_state": "FRESH", "is_current_week_bye": False},
    }
    section = {
        "position": "K", "label": "SLOT-FILL OPTION",
        "need": {"state": "AVAILABLE", "strategic_need": "ADD_STARTER", "starter_shortage": 1},
        "need_message": "1 required K starter slot needs filling.",
        "explanation": "This fills a verified one-week starter need.",
        "options": [option, fallback], "more_options": [], "available_count": 2,
        "priority_need": True,
    }
    html = render_waivers(waiver_position_sections=[section])
    primary = html[html.index('id="your-waiver-decisions"'):html.index('<details class="manager-waiver"')]
    assert "ACTION:</strong> SLOT-FILL OPTION" in primary
    assert "Week 6" in primary and "Home vs SF" in primary and "Not on bye" in primary
    assert "Fills the verified required K starter slot" in primary
    assert "VALUE-BASED BID" not in html
    assert "ESTIMATED WINNING BID" not in html
    assert "PROVISIONAL SLOT-FILL GUARDRAIL:</strong> $2 ($1–$3)" in primary
    assert "This is not an estimated winning bid." in primary
    assert html.count("Advanced FAAB valuation is not yet supported.") == 1
    assert "Separate contingent claims; bids are not cumulative." in primary
    assert "$1 provisional slot-fill guardrail; not a winning-bid estimate" in primary
    assert "Conditional only (not automatic):" in primary and "not an automatic drop" in primary


def test_manager_waiver_view_shows_searchable_player_specific_outcome():
    html = render_waivers(waiver_candidate_outcomes=[{
        "player_id": "s-likely", "player": "Isaiah Likely", "team": "NYG", "position": "TE",
        "message": "Available, but there is not enough current evidence to rank this player above alternatives.",
    }], waiver_explain_player="Isaiah Likely")
    assert 'placeholder="For example, Isaiah Likely"' in html
    assert 'data-player="isaiah likely"' in html
    assert "Available, but there is not enough current evidence to rank this player above alternatives." in html
    assert 'class="manager-outcome" data-player="isaiah likely"' in html


def test_live_waiver_route_exposes_isaiah_likely_specific_outcome(monkeypatch):
    response, captured = render_waiver_route(
        monkeypatch,
        include_missing_candidate=True,
        extra_pool_candidates=[{
            "player_id": "s-likely", "name": "Isaiah Likely", "position": "TE",
            "team": "NYG", "projection": 90.0, "tier": 4,
        }],
        explain_player="Isaiah Likely",
    )
    assert response.status_code == 200
    outcome = next(row for row in captured["waiver_candidate_outcomes"] if row["player"] == "Isaiah Likely")
    assert outcome["message"].startswith("Available, but unranked for current-week:")
    assert outcome["details"]["waiver_value"]["state"] == "UNRANKED"
    assert outcome["details"]["waiver_value"]["horizon"] == "this_week"
    html = response.get_data(as_text=True)
    assert 'data-player="isaiah likely"' in html
    assert outcome["message"] in html
    assert "matching recent production and position-relevant usage across these alternatives are unavailable.." not in html.lower()


def test_live_waiver_route_always_returns_explicit_outcome_for_kaimi_fairbairn(monkeypatch):
    response, captured = render_waiver_route(
        monkeypatch,
        explain_player="Kaimi Fairbairn",
        consensus={"source": "FantasyPros consensus via DynastyProcess", "horizons": {}},
    )
    assert response.status_code == 200
    outcomes = captured["waiver_candidate_outcomes"]
    assert len(outcomes) == 1
    assert outcomes[0]["player"] == "Kaimi Fairbairn"
    assert outcomes[0]["message"] == "No player with this name is in Sleeper's current player catalog; ownership, health, and rank could not be checked."
    assert outcomes[0]["details"]["ownership"] == "NOT_EVALUATED"
    assert outcomes[0]["details"]["identity"]["resolution_state"] == "UNRESOLVED"
    assert outcomes[0]["details"]["ranking_horizon"] == "this_week"

SLOT_NOW = "2026-10-13T00:00:00+00:00"


FAAB_BALANCE = {"state": "AVAILABLE", "budget": 100, "remaining": 79, "min_bid": 0}


def game_context(**overrides):
    base = {"contract_id": "schedule.game_context.v1", "season": 2026, "week": 6, "team": "SEA", "opponent": "SF", "venue": "HOME", "display_matchup": "vs SF",
            "kickoff_pacific": "2026-10-18 13:05:00", "schedule_source": "automated:nflverse-schedules:games.csv.gz:sha256:x", "schedule_retrieved_at": SLOT_NOW,
            "schedule_freshness": "FRESH", "game_context_state": "AVAILABLE", "blocker": None}
    return {**base, **overrides}


def slot_fill_fixture(position="K", *, starter=True, bye=None, health="HEALTHY", shortage=0, candidate_overrides=None, settings_state="AVAILABLE", candidate_bye="default", empty_slots=None, game="default", balance="default", roster_extra=0):
    from owner_operations import waiver_selected_player_comparison
    selected = {"source_player_id": "s-sel", "player_id": "s-sel", "player": f"Rostered {position}", "position": position, "team": "MIN",
                "sleeper_current_starter": starter, "lineup_slot": position if starter else None, "empty_required_slots": empty_slots, "health_state": health, "health_freshness_state": "FRESH",
                "recent_production": {"state": "UNAVAILABLE", "rows": [], "blockers": ["PLAYER_WEEK_PRODUCTION_INPUT_UNAVAILABLE:x"]},
                "opportunity_metrics": {"state": "STALE", "rows": [], "blockers": ["OPPORTUNITY_DATA_STALE"]}}
    candidate = {"player_id": "s-cand", "player": f"Free {position}", "position": position, "team": "SEA", "candidate_disposition": "PRELIMINARY_SUGGESTION",
                 "recommendation_state": "PRELIMINARY_SUGGESTION", "identity_resolution": {"resolution_state": "RESOLVED"},
                 "evidence_context": {"ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"},
                 "recent_production": {"state": "UNAVAILABLE", "rows": []}, "opportunity_metrics": {"state": "UNAVAILABLE", "rows": []}, **(candidate_overrides or {})}
    need = {position: {"state": "AVAILABLE", "position": position, "required_starters": 1, "starter_shortage": shortage, "depth_target": 1}}
    settings = {"state": settings_state, "starter_slots": {position: 1}, "flex_eligible_positions": ["RB", "WR", "TE"]}
    return waiver_selected_player_comparison(selected, candidate, need, settings, FAAB_BALANCE if balance == "default" else balance, True, [selected] + [{"position": "WR"}] * roster_extra, 2026, "all", bye_evidence=bye,
                                              candidate_game_context=game_context() if game == "default" else game, roster_capacity=14,
                                              candidate_bye_evidence=bye_contract(team="SEA", bye_week=9, is_current_week_bye=False) if candidate_bye == "default" else candidate_bye)


def bye_contract(**overrides):
    base = {"domain": "bye", "team": "MIN", "season": 2026, "bye_week": 6, "current_week": 6, "is_current_week_bye": True, "authoritative": True,
            "authority_mode": "SEASON_STATIC", "contract_id": "bye.season_static.v1", "freshness_state": "FRESH", "completeness_state": "COMPLETE", "blocker": None, "source": "automated:nflverse-schedules:derived-bye", "retrieved_at": SLOT_NOW}
    return {**base, **overrides}


@pytest.mark.parametrize("position", ["K", "DEF"])
def test_mandatory_slot_on_authoritative_bye_is_preliminary_recommendation(position):
    result = slot_fill_fixture(position, bye=bye_contract())
    assert result["decision"] == "PRELIMINARY_RECOMMENDATION" and result["authority"] == "PRELIMINARY"
    assert result["decision_basis"] == "MANDATORY_STARTER_SLOT" and result["evidence_level"] == "PRELIMINARY"
    assert result["disclosure"] and result["evidence_used"] and result["missing_evidence"] and result["recommendation_impact"] and result["manager_reason"]
    assert result["faab"]["state"] == "PROVISIONAL" and result["suggested_drop"]["player"] is None and result["conditional_drop"]["state"] == "UNAVAILABLE"
    assert not any(key in result for key in ("rank", "priority_score", "confidence", "expected_gain"))
    assert "production and opportunity comparison: NOT_APPLICABLE for K/DEF" in result["missing_evidence"]
    assert not any("OPPORTUNITY_DATA_STALE" in item for item in result["missing_evidence"])


def test_empty_required_slot_and_unusable_health_trigger_without_bye():
    assert slot_fill_fixture("K", starter=False, shortage=1)["decision"] == "PRELIMINARY_RECOMMENDATION"
    assert slot_fill_fixture("K", health="OUT")["decision_basis"] == "MANDATORY_STARTER_SLOT"


def test_usable_starter_not_on_bye_stays_no_actionable_upgrade():
    assert slot_fill_fixture("K")["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert slot_fill_fixture("K", bye=bye_contract(is_current_week_bye=False, bye_week=9))["decision"] == "NO_ACTIONABLE_UPGRADE"


@pytest.mark.parametrize("bye", [
    bye_contract(authoritative=False, freshness_state="UNAVAILABLE", blocker="BYE_TEAM_COVERAGE_INCOMPLETE", is_current_week_bye=False),
    bye_contract(authoritative=False, freshness_state="UNAVAILABLE", blocker="BYE_SOURCE_TIMESTAMP_UNVERIFIED", is_current_week_bye=False),
    bye_contract(authoritative=False, freshness_state="BLOCKED", blocker="BYE_WEEK_CONFLICT", is_current_week_bye=False),
    bye_contract(authoritative=False, completeness_state="INCOMPLETE", is_current_week_bye=False),
    bye_contract(team="SEA"),
])
def test_non_authoritative_or_mismatched_bye_cannot_trigger(bye):
    assert slot_fill_fixture("DEF", bye=bye)["decision"] == "NO_ACTIONABLE_UPGRADE"


def test_unverified_candidate_or_league_slot_truth_stays_blocked_or_unchanged():
    unverified = slot_fill_fixture("K", bye=bye_contract(), candidate_overrides={"evidence_context": {"ownership_state": "UNAVAILABLE", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"}})
    assert unverified["decision"] == "BLOCKED"
    assert slot_fill_fixture("K", bye=bye_contract(), settings_state="UNAVAILABLE")["decision"] == "NO_ACTIONABLE_UPGRADE"


def test_preliminary_slot_fill_renders_without_authoritative_language():
    result = slot_fill_fixture("K", bye=bye_contract())
    candidate = {"player": "Free K", "player_id": "s-cand", "position": "K", "selected_comparison": result}
    html = render_waivers(preliminary_suggestions=[{"player_id": "s-cand", "player": "Free K", "position": "K", "recommendation_state": "PRELIMINARY_SUGGESTION"}], wda_roster=[{"player_id": "s-sel", "player": "Rostered K", "position": "K"}], selected_result=result, selected_comparisons=[candidate], selected_player={"player": "Rostered K", "position": "K", "player_id": "s-sel", "valid": True},
                          selected_screened_summary={"count": 0, "reason_counts": {}}, selected_focus="all")
    assert "PRELIMINARY RECOMMENDATION" in html and "Mandatory Starter Slot" in html and "MIN bye week 6" in html
    assert "ADD Free K" not in html and "NO ACTIONABLE UPGRADE" not in html


def test_unavailable_bye_state_is_visible_without_recommendation():
    result = slot_fill_fixture("K", bye=bye_contract(authoritative=False, freshness_state="UNAVAILABLE", blocker="BYE_TEAM_COVERAGE_INCOMPLETE", is_current_week_bye=False, recommendation_impact="Bye evidence is present but does not cover every NFL team."))
    html = render_waivers(preliminary_suggestions=[{"player_id": "s-cand", "player": "Free K", "position": "K", "recommendation_state": "PRELIMINARY_SUGGESTION"}], wda_roster=[{"player_id": "s-sel", "player": "Rostered K", "position": "K"}], selected_result=result, selected_comparisons=[], selected_player={"player": "Rostered K", "position": "K", "player_id": "s-sel", "valid": True},
                          selected_screened_summary={"count": 0, "reason_counts": {}}, selected_focus="all")
    assert "NO ACTIONABLE UPGRADE" in html and "BYE_TEAM_COVERAGE_INCOMPLETE" in html


def test_season_static_bye_contract_drives_slot_fill_without_age_threshold(monkeypatch):
    from services.schedule_bye_evidence import team_bye_evidence
    monkeypatch.delenv("BYE_EVIDENCE_MAX_AGE_SECONDS", raising=False)
    teams = [f"T{index:02d}" for index in range(31)] + ["MIN"]
    rows = [{"season": 2026, "team": team, "bye_week": 6, "source": "automated:nflverse-schedules:derived-bye:games.csv.gz:sha256:x",
             "source_recorded_at": "2026-10-04T08:36:32+00:00", "retrieved_at": "2026-10-04T09:57:59+00:00"} for team in teams]
    bye = team_bye_evidence(rows, season=2026, team="MIN", week=6, now=SLOT_NOW)
    result = slot_fill_fixture("DEF", bye=bye)
    assert bye["authoritative"] and result["decision"] == "PRELIMINARY_RECOMMENDATION" and result["slot_trigger"] == "BYE_WEEK"


@pytest.mark.parametrize("candidate_bye", [None, bye_contract(team="SEA", bye_week=6, is_current_week_bye=True), bye_contract(team="SEA", authoritative=False, is_current_week_bye=False, blocker="BYE_TEAM_COVERAGE_INCOMPLETE")])
def test_candidate_on_bye_or_unverified_bye_cannot_fill_the_slot(candidate_bye):
    result = slot_fill_fixture("K", bye=bye_contract(), candidate_bye=candidate_bye)
    assert result["decision"] == "NO_ACTIONABLE_UPGRADE"


def test_sleeper_empty_lineup_slot_with_unusable_only_player_triggers_slot_fill():
    from owner_operations import sleeper_empty_required_slots
    positions = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF", "BN", "BN"]
    starters = ["1", "2", "3", "4", "5", "6", "7", "0", "0"]
    assert sleeper_empty_required_slots(starters, positions) == ["K", "DEF"]
    assert sleeper_empty_required_slots(starters[:-1], positions) is None
    result = slot_fill_fixture("K", starter=False, bye=bye_contract(), empty_slots=["K", "DEF"])
    assert result["decision"] == "PRELIMINARY_RECOMMENDATION" and result["slot_trigger"] == "BYE_WEEK"
    assert slot_fill_fixture("K", starter=False, empty_slots=["K"])["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert slot_fill_fixture("K", starter=False, bye=bye_contract(), empty_slots=[])["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert slot_fill_fixture("K", starter=False, bye=bye_contract(), empty_slots=None)["decision"] == "NO_ACTIONABLE_UPGRADE"


def test_team_defense_health_is_not_applicable_but_unknown_player_health_stays_unavailable():
    from owner_operations import _waiver_candidate_health, _waiver_health_state
    now = datetime.now(timezone.utc).isoformat()
    defense = _waiver_candidate_health({"position": "DEF", "injury_status": None, "status": None}, now, True)
    assert defense["health_status_available"] and _waiver_health_state(defense["injury_status"]) == "HEALTHY" and defense["health_blocker"] is None
    player = _waiver_candidate_health({"position": "K", "injury_status": None, "status": None}, now, True)
    assert player["health_status_available"] is False


def plan_inputs(position="K", candidates=None, **kw):
    roster_player = {"player_id": "s-sel", "source_player_id": "s-sel", "player": f"Rostered {position}", "position": position, "team": "MIN", "is_starter": False, "lineup_slot": None,
                     "empty_required_slots": [position], "health_state": "HEALTHY", "health_freshness_state": "FRESH"}
    def cand(pid, name, team):
        return {"player_id": pid, "player": name, "position": position, "team": team, "candidate_disposition": "PRELIMINARY_SUGGESTION", "recommendation_state": "PRELIMINARY_SUGGESTION",
                "identity_resolution": {"resolution_state": "RESOLVED"}, "recommendation_blockers": [],
                "evidence_context": {"ownership_state": "VERIFIED", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"},
                "recent_production": {"state": "UNAVAILABLE", "rows": []}, "opportunity_metrics": {"state": "UNAVAILABLE", "rows": []}}
    cands = [cand(*c) for c in (candidates or [("c2", "Zed Kicker", "SEA"), ("c1", "Abe Kicker", "NE"), ("c3", "Mid Kicker", "KC")])]
    bye_rows = [{"season": 2026, "team": team, "bye_week": 6 if team in ("MIN", "KC") else 9, "source": "automated:nflverse-schedules:derived-bye:x", "source_recorded_at": SLOT_NOW, "retrieved_at": SLOT_NOW}
                for team in ["MIN", "SEA", "NE", "KC"] + [f"T{i:02d}" for i in range(28)]]
    games = [{"home_team": "SEA", "away_team": "SF", "game_time_pacific": "2026-10-18 13:05:00", "source": "automated:nflverse-schedules:games.csv.gz:sha256:x", "source_recorded_at": SLOT_NOW, "retrieved_at": SLOT_NOW},
             {"home_team": "DEN", "away_team": "NE", "game_time_pacific": "2026-10-18 10:00:00", "source": "automated:nflverse-schedules:games.csv.gz:sha256:x", "source_recorded_at": SLOT_NOW, "retrieved_at": SLOT_NOW}]
    needs = {position: {"state": "AVAILABLE", "position": position, "required_starters": 1, "starter_shortage": 0, "depth_target": 1, "rostered": 1}}
    settings = {"state": "AVAILABLE", "starter_slots": {position: 1}}
    from owner_operations import build_waiver_plan
    args = dict(wda_roster=[roster_player], wda_candidates=cands, team_needs=needs, league_settings=settings, faab_balance=FAAB_BALANCE, roster=[roster_player] * 14, season=2026, week=6,
                bye_rows=bye_rows, schedule_rows=games, roster_capacity=14)
    args.update(kw)
    return build_waiver_plan(**args)


def test_plan_k_and_def_show_team_opponent_home_away_and_reject_bye_candidates():
    plan = plan_inputs("K")
    names = [c["candidate"] for c in plan["problems"][0]["claims"]]
    assert names == ["Abe Kicker", "Zed Kicker"] and "Mid Kicker" not in names
    by_name = {c["candidate"]: c["game_context"] for c in plan["problems"][0]["claims"]}
    assert by_name["Zed Kicker"]["display_matchup"] == "vs SF" and by_name["Zed Kicker"]["venue"] == "HOME"
    assert by_name["Abe Kicker"]["display_matchup"] == "at DEN" and by_name["Abe Kicker"]["venue"] == "AWAY"
    assert plan_inputs("DEF", candidates=[("d1", "Seattle Seahawks", "SEA")])["problems"][0]["claims"][0]["game_context"]["opponent"] == "SF"


def test_plan_ordering_is_not_input_order_and_is_labeled_equivalent():
    plan = plan_inputs("K")
    problem = plan["problems"][0]
    assert problem["claims"][0]["candidate"] == "Abe Kicker" and problem["ordering"] == "VERIFIED_EQUIVALENT_OPTIONS"
    assert "Verified equivalent slot-fill options" in problem["ordering_note"] and problem["fallback_count"] == 1


def test_plan_missing_schedule_blocks_publication_and_renders_no_supported_claim():
    plan = plan_inputs("K", schedule_rows=[])
    problem = plan["problems"][0]
    assert plan["state"] == "NO_SUPPORTED_CLAIM" and problem["claims"] == [] and problem["state"] == "NO_SUPPORTED_CLAIM"
    html = render_waivers(waiver_plan=plan)
    assert "NO SUPPORTED CLAIM" in html


def test_plan_pass_when_no_mandatory_slot_problem():
    plan = plan_inputs("K", wda_roster=[{"player_id": "te", "player": "TE One", "position": "TE", "team": "SEA"}])
    assert plan["state"] == "PASS" and plan["problems"] == [] and "NO K/DEF SLOT-FILL NEED." in render_waivers(waiver_plan=plan)


def test_team_game_context_fails_closed_on_missing_conflict_and_identity():
    from services.schedule_bye_evidence import team_game_context
    row = {"home_team": "SEA", "away_team": "SF", "source": "automated:nflverse-schedules:x", "source_recorded_at": SLOT_NOW, "retrieved_at": SLOT_NOW}
    ok = team_game_context([row], season=2026, week=6, team="SF")
    assert ok["display_matchup"] == "at SEA" and ok["venue"] == "AWAY" and ok["game_context_state"] == "AVAILABLE"
    assert team_game_context([row], season=2026, week=None, team="SF")["blocker"] == "SCHEDULE_WEEK_UNVERIFIED"
    assert team_game_context([row], season=2026, week=6, team="DEN")["blocker"] == "SCHEDULE_GAME_NOT_FOUND"
    assert team_game_context([row, dict(row)], season=2026, week=6, team="SF")["game_context_state"] == "BLOCKED"
    assert team_game_context([{**row, "away_team": "SEA"}], season=2026, week=6, team="SEA")["blocker"] == "SCHEDULE_TEAM_IDENTITY_MISMATCH"
    assert team_game_context([{**row, "source": "csv:x"}], season=2026, week=6, team="SF")["blocker"] == "SCHEDULE_SOURCE_NOT_AUTOMATED"
    assert team_game_context([{**row, "retrieved_at": None}], season=2026, week=6, team="SF")["game_context_state"] == "UNAVAILABLE"


@pytest.mark.parametrize("position,remaining,alternatives", [("K", 79, 0), ("K", 250, 3), ("DEF", 79, 0), ("DEF", 400, 1), ("DEF", 400, 2), ("K", 10, 0), ("K", 1, 0)])
def test_slot_fill_faab_derives_from_remaining_and_stays_conservative(position, remaining, alternatives):
    from owner_operations import slot_fill_faab
    f = slot_fill_faab(position, {"state": "AVAILABLE", "budget": 500, "remaining": remaining, "min_bid": 0}, one_week_rental=True, equivalent_alternatives=alternatives)
    percent = 2 if position == "DEF" and alternatives < 2 else 1
    assert f["state"] == "PROVISIONAL" and f["recommended"] == max(1, int(remaining * percent / 100 + 0.5)) if remaining > 1 else f["recommended"] == 1
    assert 1 <= f["recommended"] <= f["high"] <= remaining and f["low"] <= f["recommended"]
    assert f["high"] <= max(f["recommended"], int(remaining * 0.03)) and f["posture"] == "CONSERVATIVE_ONE_WEEK_RENTAL"
    assert "winning bid" in f["rationale"] and "confidence" not in f


def test_slot_fill_faab_unavailable_not_zero_for_unknown_conflicting_or_exhausted_budget():
    from owner_operations import slot_fill_faab
    for balance in (None, {}, {"state": "UNAVAILABLE", "remaining": None, "min_bid": 0}, {"state": "AVAILABLE", "budget": 10, "remaining": 20, "min_bid": 0},
                    {"state": "AVAILABLE", "budget": 100, "remaining": 50, "min_bid": None}, {"state": "AVAILABLE", "budget": 100, "remaining": 0, "min_bid": 0}):
        f = slot_fill_faab("K", balance, one_week_rental=True)
        assert f["state"] == "UNAVAILABLE" and f["recommended"] is None
    assert slot_fill_faab("TE", FAAB_BALANCE, one_week_rental=True)["state"] == "UNAVAILABLE"


def test_plan_totals_count_primary_claims_only_and_never_fallbacks():
    plan = plan_inputs("K")
    primary = plan["problems"][0]["claims"][0]["faab"]["recommended"]
    assert plan["total_recommended_faab"] == primary and plan["projected_remaining_faab"] == 79 - primary
    unknown = plan_inputs("K", faab_balance={"state": "UNAVAILABLE"})
    assert unknown["total_recommended_faab"] is None and unknown["projected_remaining_faab"] is None


def test_conditional_drop_and_rental_wording_and_no_unsupported_claims():
    claim = plan_inputs("DEF", candidates=[("d1", "Seattle Seahawks", "SEA")])["problems"][0]["claims"][0]
    drop = claim["conditional_drop"]
    assert drop["label"] == "CONDITIONAL DROP FOR THIS CLAIM" and drop["roster_full"] is True and "not an automatic transaction" in drop["reason"]
    assert claim["rental"] == {"status": "ONE_WEEK_RENTAL", "reason": "Fills the required Week 6 slot. Reevaluate after the bye."}
    html = render_waivers(waiver_plan=plan_inputs("K"))
    for forbidden in ("Waiver Score", "ROS value", "confidence %", "Floor", "Ceiling", "Vegas", "implied"):
        assert forbidden not in html
    assert "YOUR WAIVER PLAN" in html and "PROVISIONAL SLOT-FILL FAAB" in html and "<details><summary>Technical details" in html


def test_candidate_without_schedule_context_cannot_fill_slot_and_blockers_stay():
    assert slot_fill_fixture("K", bye=bye_contract(), game=game_context(game_context_state="UNAVAILABLE", blocker="SCHEDULE_GAME_NOT_FOUND", opponent=None))["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert slot_fill_fixture("K", bye=bye_contract(), game=game_context(team="DEN"))["decision"] == "NO_ACTIONABLE_UPGRADE"
    assert slot_fill_fixture("K", bye=bye_contract(), balance={"state": "UNAVAILABLE"})["faab"]["state"] == "UNAVAILABLE"
    blocked = slot_fill_fixture("K", bye=bye_contract(), candidate_overrides={"evidence_context": {"ownership_state": "UNAVAILABLE", "eligibility_state": "VERIFIED", "health_state": "HEALTHY", "health_freshness_state": "FRESH", "health_source": "Sleeper API"}})
    assert blocked["decision"] == "BLOCKED"


# W3: fresh rest-of-season value and safe drop decisions on the /waivers route.

def ros_consensus(position, this_week, rest_of_season, *, source_date="2026-10-12", age=3600, freshness="FRESH"):
    """Current-week consensus plus a rest-of-season horizon shaped like dynastyprocess_rankings.evaluate output.

    Each rest-of-season value is an ECR, or (ECR, best expert rank, worst expert rank) when the expert range is published.
    """
    consensus = position_consensus(position, this_week)

    def row(value):
        ecr, best, worst = value if isinstance(value, tuple) else (value, None, None)
        return {"position": position, "ecr": ecr, "expert_best_rank": best, "expert_worst_rank": worst, "source_date": source_date, "source_age_seconds": age,
                "horizon": "rest_of_season", "scoring": "PPR", "season": 2026, "week": None, "identity_method": "PUBLISHED_PROVIDER_CROSSWALK"}

    rows = {player_id: row(value) for player_id, value in rest_of_season.items()}
    fresh = freshness == "FRESH"
    consensus["horizons"]["rest_of_season"] = {"state": "AVAILABLE" if fresh else "UNAVAILABLE", "max_age_seconds": 604800, "ranks": rows if fresh else {},
                                               "latest_source_date": source_date, "latest_source_age_seconds": age, "freshness_state": freshness}
    return consensus


def render_full_roster_ros_route(monkeypatch, **kwargs):
    """My roster: Owned WR starting plus Bench WR, so the two-spot roster is full; Rookie Star is a Sleeper-only candidate."""
    kwargs.setdefault("explain_player", "Bench WR")
    return render_live_universe_route(
        monkeypatch, roster_positions=["WR", "BN"], extra_rostered_player={"player_id": "s-bench", "player": "Bench WR", "position": "WR", "team": "NYJ"},
        catalog_records={"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI"), "s-elite": sleeper_record("s-elite", "Elite Rostered", "WR", "BUF")},
        other_roster_players=["s-elite"], **kwargs)


def move_article(html, priority=1):
    start = html.index(f'<article class="waiver-move" id="waiver-move-{priority}"')
    return start, html[start:html.index("</article>", start)]


WEEK_RANKS = {"s-owned": (30, 25, 40), "s-new": (8, 4, 12), "s-bench": (45, 40, 50), "s-elite": (1, 1, 2)}


def test_w3_route_renders_a_ros_supported_add_drop_before_any_diagnostics(monkeypatch):
    response, captured = render_full_roster_ros_route(
        monkeypatch, consensus=ros_consensus("WR", {**WEEK_RANKS, "s-wr": (20, 15, 25)},
                                             {"s-owned": (12, 10, 14), "s-new": (20, 17, 23), "s-bench": (60, 55, 66), "s-elite": (1, 1, 2)}))
    html = response.get_data(as_text=True)
    decision, funnel = captured["waiver_decision"], captured["waiver_universe_funnel"]
    move = decision["moves"][0]

    assert response.status_code == 200
    assert (decision["verdict"]["state"], move["decision"], move["add"]["player_id"], move["drop"]["player_id"]) == ("ACT", "ADD_DROP", "s-new", "s-bench")
    assert decision["ros_value"]["candidates"]["s-new"]["evidence_state"] == "RANKED" and "s-elite" not in decision["ros_value"]["candidates"]
    assert all((item.get("add") or {}).get("player_id") != "s-elite" for item in decision["moves"])
    assert (funnel["reconciles"], funnel["ros"]["ranked"] + funnel["ros"]["unranked"], funnel["ros"]["ranked"]) == (True, funnel["published"], 1)
    start, article = move_article(html)
    lines = ["ADD:</strong> Rookie Star (PHI WR)", "DROP:</strong> Bench WR (WR)</p>",
             "CURRENT WEEK:</strong> Rookie Star ECR 8.0 vs Owned WR ECR 30.0: Rookie Star is stronger this week.",
             "REST OF SEASON:</strong> Rookie Star ranks ahead of Bench WR for the rest of the season (WR ROS ECR 20.0 vs 60.0; lower is better). · consensus published 2026-10-12 (fresh)",
             "ROS MATERIALITY:</strong> CLEAR ROS EDGE — Expert ranges do not overlap (Rookie Star 17–23 vs Bench WR 55–66).",
             "REPLACEMENT CONTEXT:</strong> REPLACEMENT DEPTH LIMITED — Only Rookie Star (WR ROS ECR 20.0, experts 17–23) reaches Bench WR&#39;s rest-of-season expert range (55–66)",
             "DROP SAFETY:</strong> SUPPORTED — Bench WR is your weakest releasable WR for the rest of the season (WR ROS ECR 60.0 vs 20.0; expert ranges 55–66 vs 17–23 do not overlap); "
             "every starting slot, including FLEX, can still be filled this week and for the rest of the season.",
             "EVIDENCE:</strong>", "FAAB:</strong> Value-based bid unavailable."]
    positions = [article.index(line) for line in lines]
    assert positions == sorted(positions) and "1. ADD + DROP · WR · Current-week upgrade · RECOMMENDED" in article
    assert "BACKUP:</strong> Avail WR (DEN WR, ECR 20.0; ROS vs Bench WR: MATERIALITY UNVERIFIED)" in article
    assert "The DROP above is verified only with Rookie Star, not with a backup." in article
    assert start < html.index('id="waiver-ros-status"') < html.index('id="your-waiver-decisions"') < html.index('id="waiver-data-details"') < html.index('id="waiver-diagnostics"')
    assert ("REST OF SEASON: FRESH</strong> — FantasyPros consensus via DynastyProcess: Fresh rest-of-season consensus published 2026-10-12 "
            "(1 hour old; limit 7 days).") in html and "REST-OF-SEASON VALUE: UNAVAILABLE" not in html
    assert "newest upstream source date 2026-10-12 (fresh; limit 7 days)" in html
    assert move["faab"] == {"state": "UNSUPPORTED", "label": "Advanced FAAB valuation is not yet supported."}
    assert 'id="waiver-faab-disclosure">Advanced FAAB valuation is not yet supported.' in html and "ESTIMATED WINNING BID" not in html
    [outcome] = captured["waiver_candidate_outcomes"]
    assert "CURRENT WEEK:</strong> RANKED — WR ECR 45.0 · published 2026-10-13 · fresh" in html
    assert "REST OF SEASON:</strong> RANKED — WR ROS ECR 60.0 · published 2026-10-12 · fresh" in html
    assert outcome["details"]["drop_status"]["state"] == "SAFE" and "DROP STATUS:</strong> VERIFIED DROP — Verified drop for ADD Rookie Star: Bench WR is your weakest" in html
    assert decision["submits_transactions"] is False and decision["decision_effect"] == "RECOMMENDATION_ONLY"
    assert all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])
    assert html.count('method="post"') == 1 and '<form method="post" action="/waivers"><button type="submit">Refresh Waiver Intelligence</button></form>' in html


def test_w3_stale_ros_is_never_presented_as_current(monkeypatch):
    stale = ros_consensus("WR", WEEK_RANKS, {"s-owned": 12, "s-new": 20, "s-bench": 60}, source_date="2026-10-04", age=777600, freshness="STALE")
    response, captured = render_full_roster_ros_route(monkeypatch, consensus=stale, explain_player="Avail WR")
    html = response.get_data(as_text=True)
    move = captured["waiver_decision"]["moves"][0]
    reason = "The newest rest-of-season consensus was published 2026-10-04, 9 days ago; the limit is 7 days."

    assert response.status_code == 200
    assert (move["decision"], move["drop"], move["drop_blocker"], captured["waiver_decision"]["verdict"]["state"]) == ("MONITOR", None, "ROS_VALUE_UNAVAILABLE", "OPTIONAL")
    _, article = move_article(html)
    assert "1. MONITOR — ROS VALUE UNAVAILABLE · WR · Current-week upgrade · CLEAR EDGE" in article and "CANDIDATE:</strong> Rookie Star (PHI WR)" in article
    assert f"REST OF SEASON:</strong> STALE — {reason}" in article and "(fresh)" not in article and "ADD:</strong>" not in article
    assert f"DROP SAFETY:</strong> NOT SUPPORTED — A safe release cannot be verified because rest-of-season value is unavailable: {reason}" in article
    assert "REST-OF-SEASON VALUE: UNAVAILABLE" in article and "REST OF SEASON: FRESH" not in html
    assert f"REST-OF-SEASON VALUE: UNAVAILABLE</strong> — FantasyPros consensus via DynastyProcess: {reason}" in html and "Use Refresh Waiver Intelligence" in html
    assert "ROS ECR:</strong> STALE — not used." in html and "WR ROS ECR" not in html
    assert "ROS MATERIALITY:</strong> UNAVAILABLE — rest-of-season evidence is not usable, so no rest-of-season edge is claimed." in article
    assert "REPLACEMENT CONTEXT:</strong> UNVERIFIED" in article and "CLEAR ROS EDGE" not in html
    assert "CURRENT WEEK:</strong> UNRANKED — no fresh current-week rank is available for this player" in html
    assert f"REST OF SEASON:</strong> STALE — {reason}" in html.split('id="waiver-player-outcomes"')[1]


def test_w3_fresh_ros_never_reorders_the_current_week_board(monkeypatch):
    extra = [{"player_id": "s-zulu", "name": "Zulu WR", "position": "WR", "team": "ARI", "projection": 90.0, "tier": 4},
             {"player_id": "s-able", "name": "Able WR", "position": "WR", "team": "ATL", "projection": 95.0, "tier": 4}]
    response, captured = render_live_universe_route(
        monkeypatch, extra_pool_candidates=extra,
        consensus=ros_consensus("WR", {"s-owned": (30, 25, 40), "s-zulu": (5, 4, 6), "s-wr": (40, 35, 45)}, {"s-zulu": 50, "s-wr": 3, "s-able": 1}))
    html = response.get_data(as_text=True)
    wr_section = next(section for section in captured["waiver_position_sections"] if section["position"] == "WR")
    move = captured["waiver_decision"]["moves"][0]

    assert response.status_code == 200
    assert [option["candidate"]["player"] for option in wr_section["options"]] == ["Zulu WR", "Avail WR", "Able WR"]
    assert [option["ros_value"]["ros_ecr"] for option in wr_section["options"]] == [50.0, 3.0, 1.0]
    assert (move["kind"], move["add"]["player_id"], move["decision"]) == ("CURRENT_WEEK_UPGRADE", "s-zulu", "ADD")
    assert "THIS WEEK ECR:</strong> 5.0 (#1 at WR)" in html
    assert "ROS ECR:</strong> 50.0 · published 2026-10-12 · fresh · used for bench depth and drop safety, not the current-week order." in html
    avail = html[html.index("Avail WR ·", html.index("ALTERNATIVES:")):]
    assert avail.index("Ranked alternative · this-week ECR 40.0 (rank #2)") < avail.index("ROS ECR 3.0") < avail.index("</li>")
    able = html[html.index("Able WR ·", html.index("ALTERNATIVES:")):]
    assert able.index("Unranked — not compared") < able.index("ROS ECR 1.0") < able.index("</li>")


def test_w3_ros_driven_moves_never_derive_a_bid_while_the_k_def_slot_fill_guardrail_stays():
    from owner_operations import attach_waiver_decision_faab

    decision = {"moves": [
        {"kind": "MUST_FILL", "position": "K", "add": {"player_id": "k-free"}, "trigger": "BYE", "fallbacks": [], "decision": "ADD_DROP", "drop": {"player_id": "k-bye"}},
        {"kind": "DEPTH_UPGRADE", "position": "RB", "add": {"player_id": "rb-free"}, "decision": "ADD_DROP", "drop": {"player_id": "rb-old"}},
        {"kind": "CURRENT_WEEK_UPGRADE", "position": "K", "add": {"player_id": "k-better"}, "decision": "ADD_DROP", "drop": {"player_id": "k-start"}},
    ]}
    attach_waiver_decision_faab(decision, FAAB_BALANCE)
    assert (decision["moves"][0]["faab"]["state"], decision["moves"][0]["faab"]["posture"]) == ("PROVISIONAL", "CONSERVATIVE_ONE_WEEK_RENTAL")
    assert decision["moves"][1]["faab"] == decision["moves"][2]["faab"] == {"state": "UNSUPPORTED", "label": "Advanced FAAB valuation is not yet supported."}


def test_w3_pass_says_save_faab_only_after_rest_of_season_depth_was_checked(monkeypatch):
    ranks = {"s-owned": (8, 5, 10), "s-new": (40, 35, 45), "s-wr": (50, 45, 55)}
    for consensus, saved in ((position_consensus("WR", ranks), False), (ros_consensus("WR", ranks, {"s-owned": 5, "s-new": 40}), True)):
        response, captured = render_live_universe_route(monkeypatch, catalog_records={"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI")}, consensus=consensus)
        html = response.get_data(as_text=True)
        verdict = captured["waiver_decision"]["verdict"]
        box = html[html.index('id="waiver-pass-decision"'):]
        box = box[:box.index("</div>")]
        assert response.status_code == 200 and (verdict["state"], verdict["save_faab"]) == ("PASS", saved)
        assert ("Save FAAB." in html, "Save FAAB." in box, "refresh it before deciding to save FAAB." in box) == (saved, saved, not saved)


# W4: material rest-of-season edge and replacement context on the /waivers route.

def render_w4_route(monkeypatch, week, rest, **kwargs):
    """My roster: Owned WR starting and Bench WR on the bench (full two-spot roster); Rookie Star and Steady Vet are Sleeper-only candidates."""
    return render_live_universe_route(
        monkeypatch, roster_positions=["WR", "BN"], extra_rostered_player={"player_id": "s-bench", "player": "Bench WR", "position": "WR", "team": "NYJ"},
        catalog_records={"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI"), "s-vet": sleeper_record("s-vet", "Steady Vet", "WR", "NYG")},
        consensus=ros_consensus("WR", week, rest), **kwargs)


def test_w4_route_recommends_the_option_with_a_clear_ros_edge_and_explains_the_close_call(monkeypatch):
    week = {"s-owned": (30, 25, 40), "s-new": (8, 4, 12), "s-vet": (15, 12, 18), "s-bench": (45, 40, 50)}
    rest = {"s-owned": (12, 10, 14), "s-new": (52, 40, 64), "s-vet": (30, 26, 34), "s-bench": (60, 50, 70)}
    response, captured = render_w4_route(monkeypatch, week, rest, explain_player="Bench WR")
    html = response.get_data(as_text=True)
    decision = captured["waiver_decision"]
    move = decision["moves"][0]
    assert response.status_code == 200 and decision["verdict"]["state"] == "ACT"
    assert (move["decision"], move["add"]["player_id"], move["drop"]["player_id"], move["passed_over"]["player_id"]) == ("ADD_DROP", "s-vet", "s-bench", "s-new")
    wr_section = next(section for section in captured["waiver_position_sections"] if section["position"] == "WR")
    assert [option["candidate"]["player"] for option in wr_section["options"]][:2] == ["Rookie Star", "Steady Vet"]
    start, article = move_article(html)
    lines = ["1. ADD + DROP · WR · Current-week upgrade · RECOMMENDED", "ADD:</strong> Steady Vet (NYG WR)", "DROP:</strong> Bench WR (WR)", "WHY:</strong>", "IMPACT:</strong>",
             "ALSO CONSIDERED:</strong> Rookie Star ranks higher this week (WR ECR 8.0), but releasing Bench WR for Rookie Star is not supported: expert ranges overlap "
             "(Rookie Star 40–64 vs Bench WR 50–70), so the rest-of-season edge is a close call, not a clear upgrade.",
             "CURRENT WEEK:</strong> Steady Vet ECR 15.0 vs Owned WR ECR 30.0", "REST OF SEASON:</strong> Steady Vet ranks ahead of Bench WR for the rest of the season",
             "ROS MATERIALITY:</strong> CLEAR ROS EDGE — Expert ranges do not overlap (Steady Vet 26–34 vs Bench WR 50–70).",
             "REPLACEMENT CONTEXT:</strong> REPLACEMENT DEPTH STRONG — 2 healthy available WRs have fresh rest-of-season expert ranges reaching Bench WR&#39;s (50–70); "
             "1 of them, Steady Vet, is clearly ahead.", "DROP SAFETY:</strong> SUPPORTED", "FAAB:</strong> Value-based bid unavailable.",
             "BACKUP:</strong> Rookie Star (PHI WR, ECR 8.0; ROS vs Bench WR: CLOSE ROS CALL)", "The DROP above is verified only with Steady Vet, not with a backup."]
    positions = [article.index(line) for line in lines]
    assert positions == sorted(positions)
    assert ("ROS REPLACEMENT:</strong> REPLACEMENT DEPTH LIMITED — Only Rookie Star (WR ROS ECR 52.0, experts 40–64) reaches Bench WR&#39;s rest-of-season expert range (50–70). "
            "Excludes Steady Vet, already recommended to add.") in html
    assert ("3 verified available · 2 with a fresh ROS rank · 2 with a valid expert range · 2 ROS-ranked, healthy and addable · 2 in the comparison population; "
            "1 already recommended to add, leaving 1.") in html
    lookup = html.split('id="waiver-player-outcomes"')[1]
    assert "ROS MATERIALITY:</strong> CLEAR ROS EDGE — Clear rest-of-season edge: every published expert rank for Steady Vet (26–34) is better than every published expert rank for Bench WR (50–70)" in lookup
    assert "REPLACEMENT CONTEXT:</strong> REPLACEMENT DEPTH LIMITED" in lookup and "Closest supported options: Rookie Star (WR ROS ECR 52.0, experts 40–64)." in lookup
    assert "DROP STATUS:</strong> VERIFIED DROP — Verified drop for ADD Steady Vet" in lookup
    assert html.index('id="waiver-verdict"') < start < html.index('id="waiver-data-details"')
    for forbidden in ("VALUE SCORE", "VALUE-BASED BID", "ESTIMATED WINNING BID", "points over replacement"):
        assert forbidden not in html
    assert decision["submits_transactions"] is False and all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])


def test_w4_route_keeps_a_close_ros_call_as_monitor_and_comparable_depth_under_hold(monkeypatch):
    rest = {"s-owned": (12, 10, 14), "s-new": (52, 40, 64), "s-bench": (60, 50, 70)}
    response, captured = render_w4_route(monkeypatch, {"s-owned": (30, 25, 40), "s-new": (8, 4, 12), "s-bench": (45, 40, 50)}, rest)
    html = response.get_data(as_text=True)
    move = captured["waiver_decision"]["moves"][0]
    _, article = move_article(html)
    assert (move["decision"], move["drop_blocker"], captured["waiver_decision"]["verdict"]["state"]) == ("MONITOR", "ROS_EDGE_NOT_MATERIAL", "OPTIONAL")
    assert "1. MONITOR — CLOSE ROS CALL · WR · Current-week upgrade · CLEAR EDGE THIS WEEK" in article and "CANDIDATE:</strong> Rookie Star" in article
    assert ("ROS MATERIALITY:</strong> CLOSE ROS CALL — Expert ranges overlap (Rookie Star 40–64 vs Bench WR 50–70), so the rest-of-season edge is a close call, "
            "not a clear upgrade.") in article
    assert "DROP SAFETY:</strong> NOT SUPPORTED — Rookie Star ranks ahead of Bench WR for the rest of the season (WR ROS ECR 52.0 vs 60.0; lower is better), but" in article
    hold = render_w4_route(monkeypatch, {"s-owned": (8, 5, 10), "s-new": (40, 35, 45), "s-bench": (45, 40, 50)}, rest)
    hold_html, hold_decision = hold[0].get_data(as_text=True), hold[1]["waiver_decision"]
    assert (hold_decision["moves"], hold_decision["verdict"]["state"], hold_decision["verdict"]["save_faab"]) == ([], "PASS", True)
    section = hold_html[hold_html.index('id="waiver-hold-positions"'):hold_html.index('id="waiver-alternatives"')]
    assert ("WR DEPTH · CLOSE ROS CALL:</strong> Rookie Star ranks ahead of Bench WR for the rest of the season (WR ROS ECR 52.0 vs 60.0; lower is better), but their "
            "expert ranges overlap (Rookie Star 40–64 vs Bench WR 50–70), so the edge is a close call. No release is recommended.") in section
    assert "Save FAAB." in hold_html


# W5: league FAAB market evidence on the /waivers route.

MARKET_START = datetime(2026, 9, 9, tzinfo=timezone.utc)
MARKET_RETRIEVED = datetime(2026, 9, 27, 12, tzinfo=timezone.utc)
W5_LEAGUE = {"season": "2026", "league_id": "controlled", "settings": {"waiver_type": 2, "waiver_budget": 100, "waiver_bid_min": 0, "leg": 3, "start_week": 1}}
W5_BUDGETS = {0: {"settings": {"waiver_budget_used": 12}}, 1: {"settings": {"waiver_budget_used": 6}}}
W5_PROHIBITED = re.compile(r"expected winning bid|likely winning bid|should win at|you need to bid|(?<!not a )recommended bid|minimum bid|maximum bid|fair bid|"
                           r"market price|probability|demand score|aggressive|value score", re.I)


def market_txn(transaction_id, week, player, roster, *, bid=None, status="complete", kind="waiver", seq=0):
    day = 2 if kind == "waiver" else 1
    record = {"transaction_id": transaction_id, "type": kind, "status": status, "leg": week, "roster_ids": [roster], "creator": "owner" if roster == 1 else "other",
              "created": int((MARKET_START + timedelta(days=7 * (week - 1) + day, hours=12)).timestamp() * 1000),
              "status_updated": int((MARKET_START + timedelta(days=7 * (week - 1) + (6 if kind == "waiver" else day), hours=12)).timestamp() * 1000),
              "consenter_ids": [roster], "adds": {player: roster}, "drops": {}, "draft_picks": [], "waiver_budget": [], "settings": {}, "metadata": {}}
    if kind == "waiver":
        note = "Your waiver claim was processed successfully!" if status == "complete" else "This player was claimed by another owner."
        record.update(settings={"waiver_bid": bid, "seq": seq}, metadata={"notes": note})
    return record


def w5_market_rows():
    """Weeks 1-2 closed and Week 3 open: Steady Vet was contested in Week 1; Owned WR, now on my roster, was an uncontested Week 2 claim."""
    weeks = {1: [market_txn("fa-1", 1, "x1", 2, kind="free_agent"), market_txn("t-vet-win", 1, "s-vet", 2, bid=6),
                 market_txn("t-vet-lose", 1, "s-vet", 1, bid=4, status="failed", seq=1)],
             2: [market_txn("fa-2", 2, "x2", 2, kind="free_agent"), market_txn("t-owned", 2, "s-owned", 1, bid=12)],
             3: [market_txn("fa-3", 3, "x3", 1, kind="free_agent")]}
    return [(week, payload, MARKET_RETRIEVED, "controlled", 2026) for week, payload in weeks.items()]


def render_w5_route(monkeypatch, market_rows="stored", **kwargs):
    week = {"s-owned": (30, 25, 40), "s-new": (8, 4, 12), "s-vet": (15, 12, 18), "s-bench": (45, 40, 50)}
    rest = {"s-owned": (12, 10, 14), "s-new": (52, 40, 64), "s-vet": (30, 26, 34), "s-bench": (60, 50, 70)}
    return render_w4_route(monkeypatch, week, rest, league_overrides=W5_LEAGUE, roster_overrides=W5_BUDGETS,
                           market_rows=w5_market_rows() if market_rows == "stored" else market_rows, **kwargs)


def w5_decision_view(captured):
    decision = captured["waiver_decision"]
    moves = [{key: value for key, value in move.items() if key != "market"} for move in decision["moves"]]
    sections = [[option["candidate"]["player_id"] for option in section["options"]] for section in captured["waiver_position_sections"]]
    return (moves, decision["verdict"], decision["depth_notes"], decision["positions"], decision["ros_value"], decision["replacement"], sections,
            [candidate["player_id"] for candidate in captured["preliminary_suggestions"]])


def test_w5_route_adds_league_market_history_after_the_decision(monkeypatch):
    response, captured = render_w5_route(monkeypatch, explain_player="Owned WR")
    html = response.get_data(as_text=True)
    market, move = captured["waiver_market"], captured["waiver_decision"]["moves"][0]
    assert response.status_code == 200 and (move["decision"], move["add"]["player_id"], move["drop"]["player_id"]) == ("ADD_DROP", "s-vet", "s-bench")
    assert (market["state"], market["through_week"], market["recommendation_impact"]) == ("AVAILABLE", 2, "INFORMATIONAL_ONLY")
    _, article = move_article(html)
    lines = ["ADD:</strong> Steady Vet", "DROP SAFETY:</strong> SUPPORTED", "FAAB:</strong> Value-based bid unavailable.",
             "LEAGUE MARKET:</strong> Player history (Weeks 1–2): Week 1, 2 claims (contested claim): Roster 2 completed at $6; 1 competing claim from another "
             "team failed at $4.", "WR (Weeks 1–2): 2 completed claims, $6–$12, median $9 (N=2); 1 contested, 1 uncontested; 1 failed claim.",
             "Historical league evidence only; not a recommended bid.", "BACKUP:</strong>"]
    positions = [article.index(line) for line in lines]
    assert positions == sorted(positions)
    assert html.index('id="waiver-priority-moves"') < html.index('id="waiver-faab-market"') < html.index('id="waiver-player-lookup"')
    section = html[html.index('id="waiver-faab-market"'):html.index('id="waiver-player-lookup"')]
    for text in ("MARKET HISTORY AVAILABLE</strong> — Completed market through Week 2: all 2 closed weeks (Weeks 1–2) were retrieved after Sleeper closed them.",
                 "Current budget:</strong> $88 remaining of $100 · League remaining: median $91, highest $94, lowest $88 (2/2 teams verified)",
                 "Observed (Weeks 1–2):</strong> 2 completed waiver claims · 1 failed · 1 contested and 1 uncontested completed claims · 3 of 3 claims with a "
                 "verified bid · 2 free-agent adds (no bid; excluded)",
                 "Completed bids:</strong> $6–$12, median $9 (N=2) · <strong>Failed bids:</strong> $4 (N=1, single observation) (1 lost to another team&#39;s claim)",
                 "<tr><th>WR</th><td>2</td><td>$6–$12, median $9 (N=2)</td><td>1 / 1</td><td>1</td></tr>",
                 "Historical league evidence only; not a recommended bid. Value-based bid unavailable. Advanced FAAB valuation is not yet supported.",
                 "<td>Roster 1 (you)</td><td>$88</td><td>$12</td><td>1</td><td>$12</td>",
                 "Completed waiver bids in Weeks 1–3 equal Sleeper&#39;s budget used for 2 of 2 verified teams."):
        assert text in section
    assert section.index("Completed bids:") < section.index('<details class="market-lineage" id="waiver-faab-lineage">')
    assert not re.search(r"<details[^>]*\bopen\b", section)
    lookup = html.split('id="waiver-player-outcomes"')[1]
    assert ("FAAB MARKET HISTORY:</strong> MARKET HISTORY AVAILABLE — Owned WR is on a roster now; this history is informational and does not make this player "
            "available. Player history (Weeks 1–2): Week 2, 1 claim (uncontested claim): Roster 1 completed at $12; no competing claim from another team in this "
            "waiver run.") in lookup
    assert "s-owned" not in {candidate["player_id"] for candidate in captured["preliminary_suggestions"]} and captured["waiver_universe_funnel"]["reconciles"] is True
    assert 'id="waiver-faab-disclosure">Advanced FAAB valuation is not yet supported.' in html
    w5_text = section + "".join(re.findall(r'<p class="(?:move|outcome)-market">.*?</p>', html, re.S))
    assert not W5_PROHIBITED.search(w5_text)


def test_w5_market_history_never_changes_moves_or_order_and_its_failure_never_blocks_them(monkeypatch):
    import owner_operations

    def render(market_rows="stored", unreadable=False):
        # Each render gets its own patches; a shared monkeypatch would chain the template capture across renders.
        with monkeypatch.context() as patch:
            if unreadable:
                def fail(*args, **kwargs):
                    raise RuntimeError("snapshot table unavailable")
                patch.setattr(owner_operations, "read_transaction_history", fail)
            response, captured = render_w5_route(patch, market_rows=market_rows)
            return response.get_data(as_text=True), captured["waiver_market"], w5_decision_view(captured)

    html, market, with_market = render()
    _, missing, without_market = render(market_rows=None)
    failed_html, failed, with_failed_read = render(unreadable=True)
    assert (market["state"], missing["state"], failed["state"], failed["blockers"]) == ("AVAILABLE", "UNAVAILABLE", "UNAVAILABLE", ["TRANSACTION_HISTORY_UNREAD"])
    assert "LEAGUE MARKET:</strong> Player history (Weeks 1–2)" in html
    assert with_market == without_market == with_failed_read
    assert "LEAGUE MARKET:</strong> MARKET COVERAGE BLOCKED — Stored transaction history could not be read for this page view.</p>" in failed_html


def test_w5_viewing_waivers_never_retrieves_or_stores_transaction_history(monkeypatch):
    import services.sleeper_service as sleeper_service
    import services.sleeper_snapshots as snapshots

    def forbidden(*args, **kwargs):
        pytest.fail("viewing /waivers attempted to retrieve or store transaction history")
    for module, name in ((sleeper_service, "get_transactions"), (snapshots, "refresh_transaction_history"), (snapshots, "store_snapshot")):
        monkeypatch.setattr(module, name, forbidden)
    response, captured = render_w5_route(monkeypatch)
    assert response.status_code == 200 and captured["waiver_market"]["state"] == "AVAILABLE"
    assert all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])
    assert [query for query in captured["executed_queries"] if "sleeper_api_snapshots" in query or "sleeper_sync_runs" in query] == [
        snapshots.HISTORY_QUERY, snapshots.LATEST_REFRESH_QUERY]
    assert captured["source_reads"] == {"league": 1, "users": 1, "rosters": 1, "catalog": 1}


# W6: observed role and opportunity evidence on the /waivers route (informational only).

W6_PROHIBITED = re.compile(r"opportunity score|role score|upside|usage grade|breakout|regression|buy low|sell high|must add|recommended bid|winning bid|"
                           r"maximum bid|probability|will continue|projected|surge|significant", re.I)


def w6_role_markers(role):
    """Serve the W6 batch reads through the fake connection by query text, in each reader's column order."""
    from owner_operations import SEASON_GAME_RESULT_KEYS
    from services.player_opportunity_reader import COLUMNS as OPP_COLUMNS
    from services.snap_share_reader import COLUMNS as SNAP_COLUMNS
    return {
        "FROM player_opportunity_evidence WHERE season = %s AND player_id = ANY": [tuple(row.get(column) for column in OPP_COLUMNS) for row in role.get("stats", [])],
        "FROM player_opportunity_evidence WHERE season = %s GROUP BY": list(role.get("stats_coverage", [])),
        "FROM snap_share_evidence WHERE season=%s AND player_id = ANY": [tuple(row.get(column) for column in SNAP_COLUMNS) for row in role.get("snaps", [])],
        "FROM snap_share_evidence WHERE season=%s GROUP BY": list(role.get("snap_coverage", [])),
        "SELECT week, home_team, away_team, game_time_utc, result": [tuple(row.get(key) for key in SEASON_GAME_RESULT_KEYS) for row in role.get("schedule", [])],
    }


def w6_role_reads(*, retrieved_hours_ago=1, values=None):
    """Weeks 1-2 complete for all 32 teams and Week 3 in progress; stored observations for Steady Vet, Rookie Star and Bench WR."""
    from services.team_codes import CANONICAL_TEAMS
    now = datetime.now(timezone.utc)
    retrieved = now - timedelta(hours=retrieved_hours_ago)
    teams = sorted(CANONICAL_TEAMS)
    schedule = [{"week": week, "home_team": home, "away_team": away, "game_time_utc": now - timedelta(days=7 * (3 - week)), "result": "7" if week < 3 else None,
                 "source": "automated:nflverse-schedules:games.csv.gz:sha256:test", "source_recorded_at": retrieved, "retrieved_at": retrieved}
                for week in (1, 2, 3) for home, away in zip(teams[0::2], teams[1::2])]
    coverage = [(week, team, 3, retrieved, retrieved) for week in (1, 2) for team in teams]
    values = values or {"gsis-vet": ("NYG", {1: (0.40, 3), 2: (0.62, 6)}), "gsis-new": ("PHI", {2: (0.30, 2)}), "gsis-bench": ("NYJ", {1: (0.70, 5), 2: (0.55, 3)})}
    provenance = {"source": "automated:nflverse", "source_authority": "automated", "source_recorded_at": retrieved, "retrieved_at": retrieved, "checksum": "sha",
                  "freshness_state": "FRESH", "completeness_state": "COMPLETE", "publication_state": "PUBLISHED"}
    stats, snaps = [], []
    for gsis, (team, weeks) in values.items():
        for week, (share, targets) in weeks.items():
            stats.append({**provenance, "season": 2026, "week": week, "player_id": gsis, "team": team, "position": "WR", "opponent_team": None, "targets": targets,
                          "carries": 0, "fantasy_points_ppr": float(targets) * 2, "scoring_format": "FULL_PPR", "calculation_version": "full-ppr.v1",
                          "artifact_id": "stats_player_week_2026", "version": "stats_player_week_2026", "freshness_threshold_id": "opportunity.evidence.v1", "lineage": {}})
            snaps.append({**provenance, "season": 2026, "week": week, "player_id": gsis, "pfr_player_id": f"pfr-{gsis}", "team": team, "snap_share": share,
                          "artifact_id": "snap_counts", "version": "snap_counts_2026", "freshness_threshold_id": "snap_share.evidence.v1",
                          "lineage": json.dumps({"sample": {"participation_domain": "OFFENSE", "snap_count": str(round(share * 60)), "position": "WR"}})})
    return {"stats": stats, "snaps": snaps, "stats_coverage": coverage, "snap_coverage": coverage, "schedule": schedule}


_W6_WEEK_EVIDENCE = []


def render_w6_route(monkeypatch, role="stored", roster_positions=("WR", "BN"), extra_catalog=None, **kwargs):
    """The W5 scenario (ADD Steady Vet + DROP Bench WR) with exact GSIS identities so stored role observations can attach."""
    import sys
    monkeypatch.setenv("OPPORTUNITY_EVIDENCE_MAX_AGE_SECONDS", "86400")
    monkeypatch.setenv("SNAP_SHARE_EVIDENCE_MAX_AGE_SECONDS", "86400")
    # One kickoff fixture per session: renders compared with each other must not straddle a minute in the kickoff display text.
    if not _W6_WEEK_EVIDENCE:
        _W6_WEEK_EVIDENCE.append(waiver_route_week_evidence())
    monkeypatch.setattr(sys.modules[__name__], "waiver_route_week_evidence", lambda: _W6_WEEK_EVIDENCE[0])
    week = {"s-owned": (30, 25, 40), "s-new": (8, 4, 12), "s-vet": (15, 12, 18), "s-bench": (45, 40, 50)}
    rest = {"s-owned": (12, 10, 14), "s-new": (52, 40, 64), "s-vet": (30, 26, 34), "s-bench": (60, 50, 70)}
    catalog = {"s-new": sleeper_record("s-new", "Rookie Star", "WR", "PHI", gsis="gsis-new"), "s-vet": sleeper_record("s-vet", "Steady Vet", "WR", "NYG", gsis="gsis-vet"),
               **(extra_catalog or {})}
    return render_live_universe_route(
        monkeypatch, roster_positions=list(roster_positions), catalog_records=catalog,
        extra_rostered_player={"player_id": "s-bench", "player": "Bench WR", "position": "WR", "team": "NYJ", "gsis_id": "gsis-bench"},
        consensus=ros_consensus("WR", week, rest), league_overrides=W5_LEAGUE, roster_overrides=W5_BUDGETS, market_rows=w5_market_rows(),
        extra_nflverse_ids=("gsis-new", "gsis-vet"), role_reads=w6_role_reads() if role == "stored" else role, **kwargs)


def w6_decision_view(captured):
    """Everything W1-W5 decides, with the W5 market and the W6 role context removed from each move."""
    decision = captured["waiver_decision"]
    moves = [{key: value for key, value in move.items() if key not in ("role", "market")} for move in decision["moves"]]
    sections = [[(option["candidate"]["player_id"], option["value"], option["ros_value"]) for option in section["options"]] for section in captured["waiver_position_sections"]]
    funnel = {key: value for key, value in captured["waiver_universe_funnel"].items()}
    return (moves, decision["verdict"], decision["depth_notes"], decision["positions"], decision["ros_value"], decision["replacement"], decision["decision_effect"],
            decision["submits_transactions"], sections, [candidate["player_id"] for candidate in captured["preliminary_suggestions"]], funnel,
            {key: value for key, value in captured["waiver_market"].items() if key != "generated_at"})


def w6_text(html):
    return " ".join(re.findall(r'<p class="(?:move|outcome|option)-(?:role|persistence|duration)">.*?</p>', html, re.S)) + html[html.index('id="waiver-role-coverage"'):html.index('id="waiver-universe-details"')]


def test_w6_route_shows_role_after_drop_safety_without_changing_any_decision(monkeypatch):
    import owner_operations

    def render(role="stored", fail=False):
        with monkeypatch.context() as patch:
            if fail:
                def broken(*args, **kwargs):
                    raise RuntimeError("opportunity table unavailable")
                patch.setattr(owner_operations, "read_opportunity_observations", broken)
            response, captured = render_w6_route(patch, role=role)
            return response, captured

    response, captured = render()
    html = response.get_data(as_text=True)
    move = captured["waiver_decision"]["moves"][0]
    assert response.status_code == 200 and (move["decision"], move["add"]["player_id"], move["drop"]["player_id"]) == ("ADD_DROP", "s-vet", "s-bench")
    role = move["role"]
    assert (role["state"], role["direction"], role["weeks"], role["sample_state"], role["recommendation_impact"]) == (
        "CURRENT", "DIRECTION_UP", [1, 2], "LIMITED_HISTORY", "INFORMATIONAL_ONLY")
    _, article = move_article(html)
    lines = ["DROP SAFETY:</strong> SUPPORTED",
             "ROLE / OPPORTUNITY:</strong> DIRECTION UP — snap share 40% → 62% (up); targets 3 → 6 (up) (Weeks 1, 2; 2 supported completed games).",
             "OBSERVED PERSISTENCE:</strong> DURATION UNVERIFIED — The change appears across only 2 supported completed games (one change), so it has not been "
             "observed to hold.",
             "FUTURE DURATION:</strong> UNVERIFIED — No supported forward-looking evidence establishes how long this role will last",
             "Role evidence by game (2) · informational only", "EVIDENCE:</strong>", "FAAB:</strong> Value-based bid unavailable.", "LEAGUE MARKET:</strong>",
             "BACKUP:</strong>"]
    positions = [article.index(line) for line in lines]
    assert positions == sorted(positions)
    assert "Week 2 · NYG: 62% snaps (37 offensive snaps) · 6 targets · 12.0 Full-PPR points" in article and not re.search(r"<details[^>]*\bopen\b", article)
    assert not W6_PROHIBITED.search(w6_text(html))
    _, no_role = render(role=None)
    failed_response, failed = render(fail=True)
    assert w6_decision_view(captured) == w6_decision_view(no_role) == w6_decision_view(failed)
    assert (no_role["waiver_decision"]["moves"][0]["role"]["state"], failed["waiver_decision"]["moves"][0]["role"]["state"]) == ("NO_EVIDENCE", "BLOCKED")
    _, failed_article = move_article(failed_response.get_data(as_text=True))
    assert "ROLE / OPPORTUNITY:</strong> BLOCKED — Stored role evidence could not be read for this page view.</p>" in failed_article
    assert move["faab"] == {"state": "UNSUPPORTED", "label": "Advanced FAAB valuation is not yet supported."}


def test_w6_position_cards_lookup_and_coverage_show_role_evidence_without_changing_availability(monkeypatch):
    response, captured = render_w6_route(monkeypatch, explain_player="Bench WR")
    html = response.get_data(as_text=True)
    wr = next(section for section in captured["waiver_position_sections"] if section["position"] == "WR")
    assert [option["candidate"]["player_id"] for option in wr["options"]][:2] == ["s-new", "s-vet"]
    assert wr["options"][0]["role"]["direction"] == "CURRENT_ROLE_ONLY"
    assert ("ROLE / OPPORTUNITY:</strong> CURRENT ROLE ONLY — snap share 30%; targets 2 (Week 2; one supported completed game, so no trend is shown). "
            "Informational only; it does not change this order.") in html
    lookup = html.split('id="waiver-player-outcomes"')[1]
    [outcome] = captured["waiver_candidate_outcomes"]
    assert outcome["details"]["ownership"] == "ROSTERED" and outcome["details"]["role"]["direction"] == "DIRECTION_DOWN"
    assert ("ROLE / OPPORTUNITY:</strong> DIRECTION DOWN — snap share 70% → 55% (down); targets 5 → 3 (down) (Weeks 1, 2; 2 supported completed games).") in lookup
    assert "OBSERVED PERSISTENCE:</strong> DURATION UNVERIFIED" in lookup and "FUTURE DURATION:</strong> UNVERIFIED" in lookup
    assert lookup.index("DROP STATUS:</strong>") < lookup.index("ROLE / OPPORTUNITY:</strong>")
    coverage = captured["waiver_role_coverage"]
    assert coverage["denominator"] == captured["waiver_universe_funnel"]["published"] and coverage["through_week"] == 2
    assert coverage["positions"]["WR"]["current"] == 2 and coverage["positions"]["WR"]["population"] == captured["waiver_universe_funnel"]["published"]
    section = html[html.index('id="waiver-role-coverage"'):html.index('id="waiver-universe-details"')]
    assert (f"ROLE EVIDENCE (informational):</strong> completed games verified through Week 2. Current role evidence: QB 0/0 · RB 0/0 · WR 2/"
            f"{coverage['positions']['WR']['population']} · TE 0/0 candidates · K and DEF not applicable (0). Missing role evidence does not mean a poor player.") in section
    assert "Refresh with <code>python refresh_opportunity_evidence.py</code> after games are final; viewing this page never fetches or stores it." in section
    assert html.index('id="waiver-priority-moves"') < html.index('id="waiver-role-coverage"') < html.index('id="waiver-player-lookup"') < html.index('id="waiver-diagnostics"')
    vet_html = render_w6_route(monkeypatch, explain_player="Steady Vet")[0].get_data(as_text=True)
    plain_html = render_w6_route(monkeypatch, role=None, explain_player="Steady Vet")[0].get_data(as_text=True)
    vet_lookup, plain_lookup = (page.split('id="waiver-player-outcomes"')[1] for page in (vet_html, plain_html))
    assert "ROLE / OPPORTUNITY:</strong> DIRECTION UP" in vet_lookup
    for marker in ("outcome-state", "Ownership:", "CURRENT WEEK:</strong>", "REST OF SEASON:</strong>"):
        assert vet_lookup[vet_lookup.index(marker):vet_lookup.index("</p>", vet_lookup.index(marker))] == plain_lookup[plain_lookup.index(marker):plain_lookup.index("</p>", plain_lookup.index(marker))]


def test_w6_stale_role_evidence_is_labelled_historical_and_never_current(monkeypatch):
    response, captured = render_w6_route(monkeypatch, role=w6_role_reads(retrieved_hours_ago=72))
    html = response.get_data(as_text=True)
    role = captured["waiver_decision"]["moves"][0]["role"]
    assert (role["state"], role["direction"], captured["waiver_role_coverage"]["currency"]) == ("HISTORICAL_ONLY", "INSUFFICIENT_EVIDENCE", "HISTORICAL")
    _, article = move_article(html)
    assert "ROLE / OPPORTUNITY:</strong> HISTORICAL ONLY — Stored role evidence for this player ends at Week 2 and the stored sources are not verified as current" in article
    assert "DIRECTION UP" not in article and "OBSERVED PERSISTENCE:</strong> DURATION UNVERIFIED" in article
    assert "ROLE EVIDENCE (informational):</strong> no stored source is current, so no current role evidence is shown." in html


def test_w6_kickers_and_defenses_show_not_applicable(monkeypatch):
    response, captured = render_w6_route(monkeypatch, roster_positions=("WR", "K", "BN"), extra_catalog={"s-k": sleeper_record("s-k", "Avail Kicker", "K", "SEA")},
                                         explain_player="Avail Kicker")
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and captured["waiver_role_coverage"]["positions"]["K"] == {
        "population": 1, "current": 0, "historical_only": 0, "no_evidence": 0, "identity_unresolved": 0, "contradictory": 0, "blocked": 0, "not_applicable": 1}
    lookup = html.split('id="waiver-player-outcomes"')[1]
    outcome = lookup[lookup.index("Avail Kicker"):]
    outcome = outcome[:outcome.index("</article>")]
    assert "ROLE / OPPORTUNITY:</strong> NOT APPLICABLE — No individual offensive-role contract exists for kickers.</p>" in outcome
    assert "OBSERVED PERSISTENCE" not in outcome and "FUTURE DURATION" not in outcome
    for move in captured["waiver_decision"]["moves"]:
        if move["position"] in ("K", "DEF"):
            assert move["role"]["state"] == "NOT_APPLICABLE"


def test_w6_viewing_waivers_reads_role_evidence_in_batches_and_never_fetches_or_writes(monkeypatch):
    import imports.import_nflverse_opportunity as opportunity_import
    import imports.import_nflverse_snap_counts as snap_import
    import refresh_opportunity_evidence
    import services.player_opportunity_publication as opportunity_publication
    import services.snap_share_publication as snap_publication

    def forbidden(*args, **kwargs):
        pytest.fail("viewing /waivers attempted to fetch or publish role evidence")
    for module, name in ((opportunity_import, "build_evidence"), (snap_import, "build_snap_share_evidence"), (snap_import, "build_pfr_to_gsis_crosswalk"),
                         (opportunity_publication, "publish_player_opportunity"), (snap_publication, "publish_snap_share"),
                         (refresh_opportunity_evidence, "refresh_opportunity_evidence")):
        monkeypatch.setattr(module, name, forbidden)
    response, captured = render_w6_route(monkeypatch)
    assert response.status_code == 200 and captured["waiver_decision"]["moves"][0]["role"]["state"] == "CURRENT"
    queries = captured["executed_queries"]
    assert all(query.lstrip().upper().startswith("SELECT") for query in queries)
    w6_queries = [query for query in queries if "player_opportunity_evidence" in query or "snap_share_evidence" in query or "SELECT week, home_team" in query]
    assert len(w6_queries) == 5 and sum("player_id = ANY" in query for query in w6_queries) == 2


# Cross-position plan: one shared decision for the plan, Priority Moves, the Move Checker, Candidate Evidence, and team need.

def multi_position_consensus(week, rest):
    """Fresh current-week and rest-of-season consensus at several positions; each value is (position, ECR, best expert rank, worst expert rank)."""
    def row(value, horizon):
        position, ecr, best, worst = value
        return {"position": position, "ecr": ecr, "expert_best_rank": best, "expert_worst_rank": worst, "source_date": "2026-10-13", "source_age_seconds": 3600,
                "horizon": horizon, "scoring": "PPR", "season": 2026, "week": 3 if horizon == "this_week" else None, "identity_method": "PUBLISHED_PROVIDER_CROSSWALK"}
    return {"source": "FantasyPros consensus via DynastyProcess", "horizons": {
        "this_week": {"state": "AVAILABLE", "max_age_seconds": 172800, "ranks": {key: row(value, "this_week") for key, value in week.items()}},
        "rest_of_season": {"state": "AVAILABLE", "max_age_seconds": 604800, "ranks": {key: row(value, "rest_of_season") for key, value in rest.items()},
                           "latest_source_date": "2026-10-13", "latest_source_age_seconds": 3600, "freshness_state": "FRESH"}}}


def render_te_need_route(monkeypatch, **kwargs):
    """My roster: Owned WR and Starting TE start; four bench WRs make WR a surplus (5 vs 4) while TE is below its depth target (1 vs 2)."""
    bench = {"s-w2": ("Second WR", "NYJ"), "s-w3": ("Third WR", "SEA"), "s-w4": ("Fourth WR", "HOU"), "s-w5": ("Fifth WR", "ARI")}
    records = {player_id: sleeper_record(player_id, name, "WR", team) for player_id, (name, team) in bench.items()}
    records.update({"s-te": sleeper_record("s-te", "Starting TE", "TE", "LV"), "s-chig": sleeper_record("s-chig", "Chig Okonkwo", "TE", "WAS"),
                    "s-pitts": sleeper_record("s-pitts", "Kyle Pitts Sr.", "TE", "ATL"), "s-wfa": sleeper_record("s-wfa", "Waiver WR", "WR", "CLE")})
    week = {"s-owned": ("WR", 10, 9, 11), "s-te": ("TE", 29, 23, 36), "s-chig": ("TE", 10, 9, 11), "s-pitts": ("TE", 15, 13, 17), "s-wr": ("WR", 45, 40, 50),
            "s-wfa": ("WR", 48, 44, 52)}
    rest = {"s-owned": ("WR", 5, 4, 6), "s-te": ("TE", 22, 15, 28), "s-chig": ("TE", 14, 13, 15), "s-pitts": ("TE", 14.5, 11, 17), "s-w2": ("WR", 15, 14, 16),
            "s-w3": ("WR", 20, 18, 22), "s-w4": ("WR", 25, 23, 27), "s-w5": ("WR", 42, 35, 47), "s-wr": ("WR", 44, 38, 50), "s-wfa": ("WR", 45, 36, 52)}
    kwargs.setdefault("roster_positions", ["WR", "TE", "BN", "BN", "BN", "BN"])
    kwargs.setdefault("roster_overrides", {0: {"players": ["s-owned", "s-te", *bench], "starters": ["s-owned", "s-te"]}})
    return render_live_universe_route(monkeypatch, catalog_records=records, consensus=multi_position_consensus(week, rest), **kwargs)


def test_route_plan_priority_move_checker_and_candidate_evidence_share_one_cross_position_decision(monkeypatch):
    response, captured = render_te_need_route(monkeypatch)
    html = response.get_data(as_text=True)
    decision, plan = captured["waiver_decision"], captured["waiver_manager_plan"]
    move = decision["moves"][0]

    assert response.status_code == 200 and decision["verdict"]["state"] == "ACT"
    assert (move["add"]["player_id"], move["drop"]["player_id"], move["drop"]["basis"]) == ("s-chig", "s-w5", "cross_position")
    assert plan["headline"] == "ADD Chig Okonkwo · DROP Fifth WR" and plan["best_move"]["priority"] == 1
    assert html.index('id="waiver-plan"') < html.index('id="waiver-verdict"') < html.index('id="waiver-priority-moves"') < html.index('id="waiver-supporting-evidence"')
    top = html[html.index('id="waiver-plan"'):html.index('id="waiver-verdict"')]
    for text in ("ADD Chig Okonkwo (WAS TE) · DROP Fifth WR (WR) · cross-position release · priority #1",
                 "If the claim for Chig Okonkwo fails: ADD Kyle Pitts Sr. (ATL TE) · DROP Fifth WR (WR) — verified separately. These are alternatives, not cumulative claims.",
                 "Value-based bid unavailable.", "<strong>TE: UPGRADE</strong> — 1 rostered · depth target 2 (below target)",
                 "<strong>WR: SURPLUS</strong> — 5 rostered · depth target 4 (surplus) · Fifth WR released by #1", "<strong>Fifth WR</strong> (WR) — VERIFIED DROP"):
        assert text in top
    _, article = move_article(html)
    assert "1. ADD + DROP — CROSS-POSITION · TE · Current-week upgrade · RECOMMENDED" in article
    assert ("CROSS-POSITION RELEASE:</strong> Chig Okonkwo fills a verified depth need; Starting TE stays on your roster. Fifth WR is released from your WR surplus "
            "(5 against a depth target of 4, leaving 4). Ranks are never compared across positions.") in article
    assert "CONTINGENT CLAIMS (alternatives, checked one by one):</strong> Kyle Pitts Sr.: ADD Kyle Pitts Sr. · DROP Fifth WR (WR) — verified" in article
    # Team need comes from one shared contract: the engine's copy equals the page's, and every section states the same TE need.
    keys = ("state", "rostered_or_eligible", "depth_target", "depth_status", "strategic_need")
    assert decision["team_needs"]["state"] == "AVAILABLE"
    assert {key: decision["team_needs"]["positions"]["TE"][key] for key in keys} == {key: captured["waiver_team_needs"]["TE"][key] for key in keys}
    te_section = next(section for section in captured["waiver_position_sections"] if section["position"] == "TE")
    assert te_section["need_message"] == "Roster depth is below the supported TE target."
    panel = html[html.index('<section class="card waiver-trust-panel">'):]
    assert "Team need: TE depth below target (1 of 2)" in panel and "Team need: Unavailable" not in panel
    assert "Suggested drop: Fifth WR (WR) — verified by Priority Move #1" in panel
    assert "Ranking authority unavailable" not in panel
    # The Move Checker repeats the Priority Moves decision for the selected TE instead of re-deriving a different one.
    assert captured["selected_player"]["player_id"] == "s-te"
    assert [candidate["player_id"] for candidate in captured["wda_candidates"]][:2] == ["s-chig", "s-pitts"]
    shared = html[html.index('id="wda-shared-priority"'):]
    shared = shared[:shared.index("</div>")]
    assert "PRIORITY MOVES DECISION FOR STARTING TE:</strong> #1 ADD + DROP — CROSS-POSITION · ADD Chig Okonkwo · DROP Fifth WR (WR) · Starting TE stays on your roster." in shared
    assert "Chig Okonkwo (this week 10.0 · ROS 14.0 · claim verified with DROP Fifth WR); Kyle Pitts Sr. (this week 15.0 · ROS 14.5 · claim verified with DROP Fifth WR)" in shared
    assert decision["submits_transactions"] is False and all(query.lstrip().upper().startswith("SELECT") for query in captured["executed_queries"])
    assert W5_PROHIBITED.search(top + article) is None


def test_route_keeps_a_close_te_call_as_monitor_when_no_position_has_a_safe_surplus(monkeypatch):
    response, captured = render_te_need_route(monkeypatch, roster_overrides={0: {"players": ["s-owned", "s-te", "s-w2", "s-w3", "s-w5"], "starters": ["s-owned", "s-te"]}},
                                              roster_positions=["WR", "TE", "BN", "BN", "BN"], other_roster_players=["s-w4"])
    html = response.get_data(as_text=True)
    move = captured["waiver_decision"]["moves"][0]
    assert response.status_code == 200
    assert (move["decision"], move["drop"], move["drop_blocker"]) == ("MONITOR", None, "ROS_EDGE_NOT_MATERIAL")
    assert "A release at a different position was checked: Fifth WR (WR) — WR depth would fall to 3, below the supported target of 4." in move["monitor_detail"]
    top = html[html.index('id="waiver-plan"'):html.index('id="waiver-verdict"')]
    assert "MONITOR Chig Okonkwo — no move is supported yet" in top and "If you need a roster spot (not a recommendation to drop):</strong> none" in top


TE_NEED_SCENARIOS = {
    "ADD_DROP": {},
    "OPEN_SPOT": {"roster_positions": ["WR", "TE", "BN", "BN", "BN", "BN", "BN"]},
    "MONITOR": {"roster_overrides": {0: {"players": ["s-owned", "s-te", "s-w2", "s-w3", "s-w5"], "starters": ["s-owned", "s-te"]}},
                "roster_positions": ["WR", "TE", "BN", "BN", "BN"], "other_roster_players": ["s-w4"]},
}


@pytest.mark.parametrize("scenario,decision,plan_text,card_text,drop_line,checker,drop_status,roster_spot", [
    ("ADD_DROP", "ADD_DROP", "ADD Chig Okonkwo (WAS TE) · DROP Fifth WR (WR) · cross-position release · priority #1", "DROP:</strong> Fifth WR (WR)",
     "Fifth WR (WR) — verified by Priority Move #1", "#1 ADD + DROP — CROSS-POSITION · ADD Chig Okonkwo · DROP Fifth WR (WR) · Starting TE stays on your roster.",
     "VERIFIED DROP — Verified drop for ADD Chig Okonkwo", "VERIFIED DROP (#1 on your bench"),
    ("OPEN_SPOT", "ADD", "ADD Chig Okonkwo (WAS TE) · no drop needed (open roster spot) · priority #1", "DROP:</strong> Not needed — an active roster spot is open.",
     "Not needed — open roster spot (Priority Move #1)", "#1 ADD — OPEN ROSTER SPOT · ADD Chig Okonkwo · Starting TE stays on your roster.",
     "NO SAME-POSITION UPGRADE — No available WR has a better", "RELEASABLE IF THE SPOT IS NEEDED (#1 on your bench"),
    ("MONITOR", "MONITOR", "Watch Chig Okonkwo (MONITOR — CLOSE ROS CALL)", "CANDIDATE:</strong> Chig Okonkwo",
     "None verified (MONITOR — CLOSE ROS CALL, Priority Move #1)", "#1 MONITOR — CLOSE ROS CALL · CANDIDATE Chig Okonkwo · Starting TE is kept while this move is monitored.",
     "NO SAME-POSITION UPGRADE — No available WR has a better", "KEEP (#1 on your bench"),
])
def test_every_waiver_surface_restates_the_same_priority_move(monkeypatch, scenario, decision, plan_text, card_text, drop_line, checker, drop_status, roster_spot):
    response, captured = render_te_need_route(monkeypatch, explain_player="Fifth WR", **TE_NEED_SCENARIOS[scenario])
    html = response.get_data(as_text=True)
    move = captured["waiver_decision"]["moves"][0]
    assert response.status_code == 200 and (move["priority"], move["decision"], move["add"]["player_id"]) == (1, decision, "s-chig")
    plan = html[html.index('id="waiver-plan"'):html.index('id="waiver-verdict"')]
    assert plan_text in plan and f"#1 {move['state_label']}: Chig Okonkwo over Starting TE" in plan
    _, article = move_article(html)
    assert card_text in article and ("DROP:</strong>" in article) == (decision != "MONITOR")
    details = html[html.index('id="your-waiver-decisions"'):]
    details = re.sub(r"\s+", " ", details[details.index('data-position="TE"'):][:details[details.index('data-position="TE"'):].index("</article>")])
    assert "ACTION:</strong> SEE PRIORITY MOVES" in details and f"DROP:</strong> {drop_line}" in details
    assert f"Suggested drop: {drop_line}" in html[html.index('<section class="card waiver-trust-panel">'):]
    shared = html[html.index('id="wda-shared-priority"'):]
    assert f"PRIORITY MOVES DECISION FOR STARTING TE:</strong> {checker}" in shared[:shared.index("</div>")]
    lookup = html.split('id="waiver-player-outcomes"')[1]
    assert f"DROP STATUS:</strong> {drop_status}" in lookup and f"ROSTER SPOT:</strong> {roster_spot}" in lookup


def test_move_checker_states_no_add_instead_of_an_empty_player():
    move = {"priority": 1, "decision": "MONITOR", "state_label": "MONITOR — NO VERIFIED REPLACEMENT", "position": "K", "add": None, "add_line": "NO ADD RECOMMENDED",
            "drop": None, "monitor_reason": "No verified, healthy, unlocked K with a current game is available."}
    rendered = render_waivers(selected_priority={"state": "IN_PRIORITY_MOVE", "role": "SLOT", "move": move, "options": []},
                              selected_player={"player_id": "k", "player": "Bye Kicker", "position": "K", "valid": True},
                              preliminary_suggestions=[preliminary_candidate()], wda_roster=[{"player_id": "k", "player": "Bye Kicker", "position": "K"}])
    shared = rendered[rendered.index('id="wda-shared-priority"'):]
    shared = re.sub(r"<[^>]+>", "", shared[:shared.index("</div>")])
    assert "#1 MONITOR — NO VERIFIED REPLACEMENT · NO ADD RECOMMENDED. No verified, healthy, unlocked K with a current game is available." in shared
    assert "Same K options as Priority Moves (fresh consensus; lower is better): none — no verified available K option." in shared
    assert "ADD ." not in shared and "None (" not in shared


@pytest.mark.parametrize("candidate_points,starter,released,label", [
    ((10, 10, 10), True, False, "KEEP Selected WR (current starter)"), ((10, 10, 10), False, False, "KEEP Selected WR"),
    ((18, 16, 20), True, False, "KEEP Selected WR (current starter)"), ((10, 10, 10), False, True, "NO PRODUCTION UPGRADE OVER Selected WR"),
    ((18, 16, 20), True, True, "PRODUCTION EDGE OVER Selected WR"),
])
def test_production_check_hold_is_never_shown_as_a_waiver_hold(candidate_points, starter, released, label):
    from owner_operations import production_check_label
    selected = {"player_id": "s-selected", "player": "Selected WR", "position": "WR", "is_starter": starter, "valid": True}
    shared = {"move": {"drop": {"player_id": "s-selected"}}} if released else None
    # A HOLD without an observed edge, or with an edge the check's own starter rule keeps (the candidate out-scored the starter).
    result = selected_comparison_fixture(selected_points=(15, 15, 15) if candidate_points == (10, 10, 10) else (6, 7, 5), candidate_points=candidate_points,
                                         selected_starter=starter)
    assert result["decision"] == "HOLD" and production_check_label(result, selected, shared) == label
    assert production_check_label({**result, "decision": "MONITOR"}, selected, shared) == "MONITOR"
    result = {**result, "decision_label": label}
    candidate = {"player_id": "s-candidate", "player": "Available WR", "position": "WR"}
    rendered = render_waivers(selected_result=result, selected_player=selected, preliminary_suggestions=[preliminary_candidate()],
                              selected_comparisons=[{**candidate, "selected_comparison": result}, {**candidate, "player": "Second WR", "selected_comparison": result}],
                              wda_roster=[{"player_id": "s-selected", "player": "Selected WR", "position": "WR"}])
    checker = rendered[rendered.index('id="selected-waiver-primary"'):]
    checker = checker[:checker.index("</section>")]
    assert f"<h4>{label} · observed production, informational</h4>" in checker and f"<h4>{label} · vs Second WR (WR)</h4>" in checker
    assert "FAAB:</strong> Not suggested by this informational check." in checker


@pytest.mark.parametrize("authority,heading,alternative,drop,effect", [
    ({"state": "NOT_AUTHORIZED", "text": "The waiver decision does not release Selected WR (DROP STATUS PROTECTED: Backup for Starter WR (Questionable) at WR this week.)."},
     "PRODUCTION EDGE OVER Selected WR · Available WR · observed production, informational", "PRODUCTION EDGE OVER Selected WR · Second WR (WR) · informational",
     "None from this informational check. The waiver decision does not release Selected WR", "No roster change from this informational check."),
    ({"state": "AUTHORIZED", "priority": 1, "text": "verified by Priority Move #1"}, "ADD Available WR → DROP Selected WR · verified by Priority Move #1",
     "ADD · Second WR (WR) · verified by Priority Move #1", "Selected WR — verified by Priority Move #1", None),
])
def test_move_checker_production_add_reads_as_a_claim_only_when_the_shared_decision_releases_the_player(authority, heading, alternative, drop, effect):
    from owner_operations import production_check_label
    selected = {"player_id": "s-selected", "player": "Selected WR", "position": "WR", "is_starter": False, "valid": True}
    result = selected_comparison_fixture()
    assert result["decision"] == "ADD" and result["faab"]["state"] == "PROVISIONAL" and result["suggested_drop"]["player"] == "Selected WR"
    result = {**result, "release_authority": authority}
    result["decision_label"] = production_check_label(result, selected)
    assert result["decision_label"] == ("ADD" if authority["state"] == "AUTHORIZED" else "PRODUCTION EDGE OVER Selected WR")
    candidate = {"player_id": "s-candidate", "player": "Available WR", "position": "WR"}
    rendered = render_waivers(selected_result=result, selected_player=selected, preliminary_suggestions=[preliminary_candidate()],
                              selected_comparisons=[{**candidate, "selected_comparison": result}, {**candidate, "player": "Second WR", "selected_comparison": result}],
                              wda_roster=[{"player_id": "s-selected", "player": "Selected WR", "position": "WR"}])
    checker = rendered[rendered.index('id="selected-waiver-primary"'):]
    checker = checker[:checker.index("</section>")]
    assert f"<h4>{heading}</h4>" in checker and f"<h4>{alternative}</h4>" in checker
    assert f"Suggested drop:</strong> {drop}" in checker
    # The check's own provisional band never appears: only the shared decision states FAAB evidence for a supported move.
    assert "provisional" not in checker and "FAAB:</strong> Not suggested by this informational check." in checker
    assert ("→ DROP" in checker) is (authority["state"] == "AUTHORIZED")
    if effect:
        assert f"Roster effect:</strong> {effect}" in checker and result["roster_effect"] not in checker
    assert re.search(r"\bHOLD\b", re.sub(r"<[^>]+>", " ", checker)) is None


def test_player_to_roster_check_restates_the_priority_drop_line():
    from services.waiver_roster_decision import priority_by_player
    decision = {"moves": [{"priority": 1, "decision": "ADD", "state_label": "ADD — OPEN ROSTER SPOT", "drop_state": "NOT_REQUIRED", "drop": None,
                           "add": {"player_id": "sleeper-preliminary", "player": "Healthy Candidate"}, "fallbacks": []}]}
    candidate = preliminary_candidate(acquisition_evaluation={
        "action": "ADD", "evidence_relevance": "MEANINGFUL_COMPARISON", "horizon": "THIS_WEEK", "roster_fit": "Fills a verified need.",
        "suggested_drop": {"state": "UNAVAILABLE", "reason": "Complete roster coverage and an authoritative drop-value comparison are unavailable."},
        "faab": {"state": "UNAVAILABLE", "category": "UNAVAILABLE", "rationale": "No bid."}})
    for priority, text in ((priority_by_player(decision), "Not needed — open roster spot (Priority Move #1)"),
                           ({}, "Complete roster coverage and an authoritative drop-value comparison are unavailable.")):
        rendered = render_waivers(preliminary_suggestions=[candidate], waiver_priority_by_player=priority)
        assert f"Suggested drop:</strong> {text}" in rendered[rendered.index('id="best-waiver-moves"'):rendered.index('id="waiver-decision-assistant"')]


def week_authority_with_stale_persisted_week():
    from services.authoritative_week import build_authoritative_week_contract, build_sleeper_week_contract, resolve_week_owners
    persisted = build_authoritative_week_contract(season=2026, week=1, source="application_state", source_authority="application_state.current_week",
                                                  source_recorded_at="2026-09-07 14:35:28", retrieved_at="2026-11-25T05:23:06+00:00",
                                                  freshness_state="FRESH", completeness_state="COMPLETE")
    return resolve_week_owners(persisted, build_sleeper_week_contract({"season": "2026", "week": 12}, season=2026, retrieved_at="2026-11-25T05:23:06+00:00"))


def test_verified_sleeper_week_is_shown_as_current_while_a_stale_stored_week_is_explained_not_flagged():
    authority = week_authority_with_stale_persisted_week()
    assert (authority["week"], authority["warnings"]) == (12, ["PERSISTED_WEEK_CONFLICT"])
    rendered = render_waivers(meta={"week_authority": authority}, preliminary_suggestions=[preliminary_candidate()], wda_candidates=[preliminary_candidate()])
    line = rendered[rendered.index('id="waiver-week-authority"'):]
    line = line[:line.index("</p>")]
    assert ("12 · Sleeper NFL state · retrieved 2026-11-25T05:23:06+00:00 · verified by Sleeper's live NFL state. The stored app week "
            "(Week 1, recorded 2026-09-07 14:35:28) is out of date and is not used.") in line
    assert "PERSISTED_WEEK_CONFLICT" not in line


def test_candidate_evidence_uses_shared_team_need_and_states_ranking_authority_only_when_consensus_is_fresh():
    needs = team_needs_contract([{"position": "TE"}, {"position": "WR"}], league_settings_contract({"roster_positions": ["WR", "TE", "BN"], "scoring_settings": {"rec": 1}}))
    candidate = {"player_id": "s-te-free", "player": "Free TE", "position": "TE", "need": None, "projection": None, "faab": None}
    evidence = {"allowed": True, "blockers": [], "ranking_confidence": "UNVERIFIED", "decision_evidence": {"blocker": "WAIVER_RANKING_SOURCE_UNVERIFIED"},
                "ownership": {"source": "Sleeper API", "freshness_state": "FRESH"}, "eligibility": {"source": "Sleeper API", "freshness_state": "FRESH"}}
    for consensus, authority in (("AVAILABLE", "Ranking authority:</strong> fresh FantasyPros consensus"), ("UNAVAILABLE", "Ranking authority unavailable:</strong> The local ranking table is not verified.")):
        rendered = render_waivers(waiver_evidence=evidence, wda_candidates=[candidate], waiver_team_needs=needs, waiver_decision={"evidence": {"this_week_state": consensus}})
        panel = rendered[rendered.index('<section class="card waiver-trust-panel">'):]
        assert authority in panel and "Team need: TE depth below target (1 of 2)" in panel
        # The raw code is kept only inside the diagnostics disclosure.
        visible = panel[:panel.index("<summary>Identity diagnostics</summary>")]
        assert "WAIVER_RANKING_SOURCE_UNVERIFIED" not in visible and "Ranking blocker code: WAIVER_RANKING_SOURCE_UNVERIFIED" in panel
    bare = render_waivers(waiver_evidence=evidence, wda_candidates=[candidate])
    assert "Team need: Unavailable" in bare[bare.index('<section class="card waiver-trust-panel">'):]


# --- Batch W1 / M2: the PRELIMINARY near-tie lean at the route level (WAIVER_CANDIDATE_EVIDENCE injection) ---------------------------------
def near_tie_route(monkeypatch, reader):
    monkeypatch.setenv("SCHEDULE_EVIDENCE_MAX_AGE_SECONDS", "86400")
    schedule, byes = waiver_route_week_evidence()
    return render_waiver_route(
        monkeypatch, roster_positions=["WR", "BN", "BN"], schedule_rows=schedule, bye_rows=byes,
        extra_pool_candidates=[{"player_id": "s-zulu", "name": "Zulu WR", "position": "WR", "team": "ARI", "projection": 90.0, "tier": 4}],
        consensus=wr_consensus({"s-owned": (30, 25, 40), "s-wr": (10, 5, 20), "s-zulu": (11, 6, 21)}),
        app_config={"WAIVER_CANDIDATE_EVIDENCE": reader})


def test_waiver_route_raising_candidate_evidence_reader_sits_the_families_out_once(monkeypatch, caplog):
    calls = []

    def broken(ids, subjects):
        calls.append(list(ids))
        raise RuntimeError("stored usage unavailable")
    with caplog.at_level("ERROR"):
        response, captured = near_tie_route(monkeypatch, broken)
    move = captured["waiver_decision"]["moves"][0]
    lean = move["candidate_comparison"]
    assert response.status_code == 200 and calls == [["s-wr", "s-zulu"]]
    assert sum("evidence read failed" in record.getMessage() for record in caplog.records) == 1
    assert {family["key"]: family["state"] for family in lean["families"]} == {"FORECAST": "VOTE", "OPPORTUNITY": "SAT_OUT", "MATCHUP": "SAT_OUT"}
    assert (lean["state"], lean["changes_order"], move["add"]["player_id"]) == ("ECR_ORDER_STANDS", False, "s-wr")
    html = response.get_data(as_text=True)
    assert "PRELIMINARY — experimental equal-vote rule" in html and "stored usage unavailable" not in html


def test_waiver_route_unresolved_candidate_identity_reaches_the_reader_without_a_gsis_id(monkeypatch):
    seen = {}

    def reader(ids, subjects):
        seen.update(subjects)
        # The live read builds player rows only from resolved GSIS IDs; an unresolved subject has no rows.
        players = {pid: {"identity": {"state": subject["identity_state"], "gsis_id": subject["gsis_id"], "blockers": subject["blockers"]},
                         "state": "UNAVAILABLE" if subject["gsis_id"] is None else "AVAILABLE", "games": []} for pid, subject in subjects.items()}
        return {"state": "AVAILABLE", "through_week": 2, "players": players, "allowed": {"state": "UNAVAILABLE"}}
    response, captured = near_tie_route(monkeypatch, reader)
    assert response.status_code == 200
    assert seen["s-zulu"] == {"gsis_id": None, "identity_state": "UNRESOLVED", "method": None, "blockers": ["GSIS_IDENTITY_MISSING"]}
    assert seen["s-wr"]["identity_state"] == "RESOLVED" and seen["s-wr"]["gsis_id"] == "gsis-wr"
    move = captured["waiver_decision"]["moves"][0]
    families = {family["key"]: family["state"] for family in move["candidate_comparison"]["families"]}
    assert families["OPPORTUNITY"] == "SAT_OUT" and move["add"]["player_id"] == "s-wr"


def test_plan_faab_line_shows_a_verified_zero_balance_differently_from_an_unavailable_one_and_states_the_budget_once():
    from services.waiver_roster_decision import _plan_faab
    market = {"state": "AVAILABLE", "budget_context": {"state": "AVAILABLE", "total": 10, "distribution": {"n": 10, "median_remaining": 76}}}

    def faab_line(balance):
        faab = _plan_faab({"week": 16, "final_week": 17, "faab": balance}, {"position": "DEF"}, market)
        html = render_waivers(waiver_manager_plan={"state": "NO_MOVE", "detail": "No supported move.", "faab": faab})
        return html[html.index('<p id="plan-faab">'):html.index("</p>", html.index('<p id="plan-faab">'))]
    zero = faab_line({"state": "AVAILABLE", "remaining": 0, "budget": 100})
    unavailable = faab_line({"state": "UNAVAILABLE", "remaining": None, "budget": None})
    assert "You have $0 of $100 FAAB remaining; the league median remaining is $76 (10/10 teams verified)." in zero
    assert "budget is unavailable" not in zero.lower()
    assert "Your budget is unavailable; the league median remaining is $76 (10/10 teams verified)." in unavailable and "$0" not in unavailable
    # The budget and the median appear once in the plan line.
    for line in (zero, unavailable):
        assert line.count("league median remaining") == 1 and line.count("remaining") == 2 - (line is unavailable)


def test_trust_panel_roster_fit_names_the_priority_move_instead_of_speculative_depth():
    from jinja2 import Environment
    source = (Path(__file__).resolve().parents[1] / "templates" / "_waiver_trust_panel.html").read_text()
    start = source.index("<p>Roster fit:")
    line = Environment().from_string(source[start:source.index("</p>", start) + 4])
    speculative = {"state": "AVAILABLE", "label": "speculative depth only"}
    added = line.render(roster_fit=speculative, shared_priority={"role": "ADD", "priority": 1, "decision": "ADD_DROP"})
    assert added == "<p>Roster fit: Priority Move #1 add</p>"
    # A backup claim or a monitored move does not claim to be the add; the shared roster-fit label stays.
    for entry in ({"role": "BACKUP", "priority": 1}, {"role": "ADD", "priority": 2, "decision": "MONITOR"}, None):
        assert line.render(roster_fit=speculative, shared_priority=entry) == "<p>Roster fit: speculative depth only</p>"


def test_backup_wording_never_claims_no_ranked_backup_exists():
    from jinja2 import Environment
    source = (Path(__file__).resolve().parents[1] / "templates" / "waivers.html").read_text()
    # R1 (UX B5): the backup-claim row is renamed "If the #1 claim fails" and sits under "Why this move".
    assert "<dt>If the #1 claim fails</dt>" in source and "<dt>Best alternative</dt>" not in source
    start = source.index("{% set backup_count = namespace(value=0) %}")
    snippet = Environment().from_string(source[start:source.index("</p>", start) + 4])
    moves = [{"position": "DEF", "drop": {"player": "Los Angeles Chargers"}, "over": {"player": "Los Angeles Chargers"}, "fallbacks": []}]
    text = snippet.render(moves=moves)
    assert "None verified — no other available DEF ranks ahead of Los Angeles Chargers with a safe release." in text
    assert "No ranked same-position backup" not in text
