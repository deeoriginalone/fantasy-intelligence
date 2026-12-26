import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from services.dynastyprocess_identity_source import (
    ARTIFACT_ID,
    COMMIT_API_URL,
    LICENSE_ID,
    RAW_FILE_URL,
    SCHEMA_VERSION,
    acquire_dynastyprocess_identity_source,
)


VERSION = "b2a5e872b343fc36f819936ba6e0576e80519897"
NEWER_VERSION = "c3b6f983c454fd47f920a47cb7f1687f91620908"
RELEASED_AT = "2026-10-02T05:57:53Z"
NOW = datetime(2026, 10, 3, 11, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def isolated_cache_path(dynastyprocess_cache_path, monkeypatch):
    """The suite-wide conftest fixture already isolates the cache path, blocks the network and guards the real file; pin the clock here."""
    import services.dynastyprocess_identity_source as source
    monkeypatch.setattr(source, "_utcnow", lambda: NOW)
    return dynastyprocess_cache_path


def source_fixture(rows):
    payload = "sleeper_id,gsis_id,name\n" + "".join(
        f"{sleeper_id},{gsis_id},{name}\n" for sleeper_id, gsis_id, name in rows
    )
    return payload.encode()


def acquire_fixture(raw, *, release_version=VERSION):
    release = [{"sha": release_version, "commit": {"committer": {"date": RELEASED_AT}}}]
    responses = {
        COMMIT_API_URL: json.dumps(release).encode(),
        RAW_FILE_URL.format(version=release_version): raw,
    }
    requested = []

    def fetch(url):
        requested.append(url)
        return responses[url]

    result = acquire_dynastyprocess_identity_source(fetch_bytes=fetch, retrieved_at="2026-10-03T11:00:00Z")
    return result, requested


def test_source_acquisition_pins_release_checksum_and_completeness():
    raw = source_fixture([("sleeper-1", "gsis-1", "Name ignored")])
    result, requested = acquire_fixture(raw)
    mapping = result["mappings"][0]
    lineage = result["lineage"]
    assert result["state"] == "AVAILABLE"
    assert mapping["state"] == "RESOLVED"
    assert mapping["source_player_id"] == "sleeper-1"
    assert mapping["gsis_id"] == "gsis-1"
    assert requested == [COMMIT_API_URL, RAW_FILE_URL.format(version=VERSION)]
    assert lineage["artifact_id"] == ARTIFACT_ID
    assert lineage["version"] == VERSION
    assert lineage["source_recorded_at"] == RELEASED_AT
    assert lineage["retrieved_at"] == "2026-10-03T11:00:00Z"
    assert lineage["checksum"] == hashlib.sha256(raw).hexdigest()
    assert lineage["schema_version"] == SCHEMA_VERSION
    assert lineage["license"] == LICENSE_ID
    assert lineage["completeness_state"] == "COMPLETE"
    assert lineage["reconciliation"]["reconciled"] is True


def test_duplicate_and_contradictory_sleeper_ids_fail_closed():
    result, _ = acquire_fixture(source_fixture([
        ("same-pair", "gsis-1", "Ignored A"),
        ("same-pair", "gsis-1", "Ignored B"),
        ("conflict", "gsis-2", "Ignored C"),
        ("conflict", "gsis-3", "Ignored D"),
        ("missing-gsis", "", "Ignored E"),
    ]))
    mappings = {item["source_player_id"]: item for item in result["mappings"]}
    assert mappings["same-pair"]["state"] == "AMBIGUOUS"
    assert mappings["same-pair"]["gsis_id"] is None
    assert mappings["conflict"]["state"] == "CONTRADICTORY"
    assert mappings["conflict"]["gsis_id"] is None
    assert mappings["missing-gsis"]["state"] == "UNRESOLVED"
    assert result["lineage"]["reconciliation"]["duplicate_sleeper_id_count"] == 2
    assert result["lineage"]["reconciliation"]["contradictory_sleeper_id_count"] == 1


def test_source_schema_and_release_metadata_fail_closed():
    malformed = source_fixture([("sleeper-1", "gsis-1", "Name")]).replace(b"gsis_id", b"other_id")
    result, _ = acquire_fixture(malformed)
    assert result["state"] == "BLOCKED"
    assert result["blockers"] == ["DYNASTYPROCESS_IDENTITY_SCHEMA_UNVERIFIED"]

    invalid_version, _ = acquire_fixture(source_fixture([]), release_version="not-a-commit")
    assert invalid_version["state"] == "BLOCKED"
    assert invalid_version["blockers"] == ["DYNASTYPROCESS_RELEASE_METADATA_UNVERIFIED"]

def _cached_source(monkeypatch, responses):
    import services.dynastyprocess_identity_source as source
    calls = []
    now = [1000.0]

    def fetch(url):
        calls.append(url)
        outcome = responses[0] if len(responses) == 1 else responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome[url]
    monkeypatch.setattr(source, "_fetch_bytes", fetch)
    monkeypatch.setattr(source, "_clock", lambda: now[0])
    source._acquire_cached.cache_clear()
    monkeypatch.setattr(source, "_cache", {})
    return source, calls, now


def _ok_responses():
    release = [{"sha": VERSION, "commit": {"committer": {"date": RELEASED_AT}}}]
    return {COMMIT_API_URL: json.dumps(release).encode(),
            RAW_FILE_URL.format(version=VERSION): source_fixture([("sleeper-1", "gsis-1", "Name")])}


def test_a_blocked_fetch_is_reused_only_for_the_negative_ttl_then_retried(monkeypatch):
    source, calls, now = _cached_source(monkeypatch, [OSError("HTTP Error 503"), _ok_responses()])
    first = acquire_dynastyprocess_identity_source()
    assert first["state"] == "BLOCKED" and first["blockers"] == ["DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED"] and len(calls) == 1
    now[0] += source.NEGATIVE_CACHE_SECONDS - 1
    assert acquire_dynastyprocess_identity_source() is first and len(calls) == 1  # within the TTL: no request per call
    now[0] += 1
    retried = acquire_dynastyprocess_identity_source()
    assert retried["state"] != "BLOCKED" and retried["mappings"][0]["gsis_id"] == "gsis-1" and len(calls) == 3


def test_a_successful_fetch_is_cached_for_the_process_and_refresh_still_clears(monkeypatch):
    from services.dynastyprocess_identity_source import refresh_dynastyprocess_identity_source
    source, calls, now = _cached_source(monkeypatch, [_ok_responses()])
    first = acquire_dynastyprocess_identity_source()
    now[0] += 10 * source.NEGATIVE_CACHE_SECONDS
    assert acquire_dynastyprocess_identity_source() is first and len(calls) == 2  # never re-fetched
    refreshed = refresh_dynastyprocess_identity_source()
    assert refreshed is not first and refreshed["state"] == first["state"] and len(calls) == 4


# --- last-verified local copy -------------------------------------------------------------------------------------------------------

def _responses(rows, *, version=VERSION, released_at=RELEASED_AT):
    release = [{"sha": version, "commit": {"committer": {"date": released_at}}}]
    return {COMMIT_API_URL: json.dumps(release).encode(), RAW_FILE_URL.format(version=version): source_fixture(rows)}


def _fetcher(responses):
    def fetch(url):
        if isinstance(responses, Exception):
            raise responses
        return responses[url]
    return fetch


def _outage(url):
    raise OSError("HTTP Error 503: Service Unavailable")


def _acquire(path, fetch, now=NOW):
    return acquire_dynastyprocess_identity_source(fetch_bytes=fetch, retrieved_at="2026-10-03T11:00:00Z", cache_path=path, now=now)


def _seed(path, rows=(("sleeper-1", "gsis-1", "Name"),), now=NOW, **kwargs):
    result = _acquire(path, _fetcher(_responses(list(rows), **kwargs)), now=now)
    assert result["state"] == "AVAILABLE" and result["retrieval_mode"] == "LIVE" and path.exists()
    return result


def _rewrite(path, mutate):
    stored = json.loads(path.read_text())
    mutate(stored)
    path.write_text(json.dumps(stored))


def test_successful_download_persists_the_verified_artifact_with_provenance_and_checksum(isolated_cache_path):
    result = _seed(isolated_cache_path)
    stored = json.loads(isolated_cache_path.read_text())
    raw = base64.b64decode(stored["raw_base64"])
    assert raw == source_fixture([("sleeper-1", "gsis-1", "Name")])
    assert stored["sha256"] == hashlib.sha256(raw).hexdigest() == result["lineage"]["checksum"]
    assert (stored["artifact_id"], stored["version"], stored["source_url"], stored["source_recorded_at"], stored["retrieved_at"]) == (
        ARTIFACT_ID, VERSION, RAW_FILE_URL.format(version=VERSION), RELEASED_AT, "2026-10-03T11:00:00Z")
    assert stored["schema_version"] == SCHEMA_VERSION and stored["license"] == LICENSE_ID and stored["cached_at"] == NOW.isoformat()
    assert stored["record_count"] == 1 and stored["row_counts"] == result["lineage"]["reconciliation"]
    assert result["lineage"]["retrieval_mode"] == "LIVE"
    assert [item.name for item in isolated_cache_path.parent.iterdir()] == [isolated_cache_path.name]  # no temp files left


def test_outage_without_a_cached_copy_fails_closed(isolated_cache_path):
    result = _acquire(isolated_cache_path, _outage)
    assert result["state"] == "BLOCKED" and result["mappings"] == []
    assert result["blockers"] == ["DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED"]
    assert result["cached_fallback"] == {"state": "UNUSABLE", "blocker": "DYNASTYPROCESS_CACHED_SOURCE_MISSING"}
    assert not isolated_cache_path.exists()


def test_outage_with_a_valid_cached_copy_serves_cached_fallback_with_provenance(isolated_cache_path):
    live = _seed(isolated_cache_path)
    result = _acquire(isolated_cache_path, _outage, now=NOW + timedelta(days=3))
    assert result["state"] == "AVAILABLE" and result["blockers"] == []
    assert result["mappings"] == live["mappings"]
    assert result["retrieval_mode"] == "CACHED_FALLBACK" and result["live_blocker"] == "DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED"
    assert result["cached_at"] == NOW.isoformat() and result["source_recorded_at"] == RELEASED_AT
    lineage = result["lineage"]
    assert lineage["retrieval_mode"] == "CACHED_FALLBACK" and lineage["version"] == VERSION and lineage["checksum"] == live["lineage"]["checksum"]
    assert lineage["retrieved_at"] == "2026-10-03T11:00:00Z" and lineage["source_recorded_at"] == RELEASED_AT
    assert lineage["limitation"] == ("Cached copy of DynastyProcess version b2a5e872 (source recorded 2026-10-02); "
                                     "live refresh failed: DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED.")


@pytest.mark.parametrize("corrupt, blocker", [
    (lambda path: path.write_text("{not json"), "DYNASTYPROCESS_CACHED_SOURCE_UNREADABLE"),
    (lambda path: path.write_text("[]"), "DYNASTYPROCESS_CACHED_SOURCE_SCHEMA_UNVERIFIED"),
    (lambda path: _rewrite(path, lambda d: d.update(cache_schema_version="other.v9")), "DYNASTYPROCESS_CACHED_SOURCE_SCHEMA_UNVERIFIED"),
    (lambda path: _rewrite(path, lambda d: d.pop("row_counts")), "DYNASTYPROCESS_CACHED_SOURCE_SCHEMA_UNVERIFIED"),
    (lambda path: _rewrite(path, lambda d: d.update(raw_base64=base64.b64encode(b"sleeper_id,gsis_id\nsleeper-1,gsis-9\n").decode())),
     "DYNASTYPROCESS_CACHED_SOURCE_CHECKSUM_MISMATCH"),
    (lambda path: _rewrite(path, lambda d: d.update(raw_base64="%%%not-base64")), "DYNASTYPROCESS_CACHED_SOURCE_UNREADABLE"),
    (lambda path: _rewrite(path, lambda d: d.update(version="not-a-commit")), "DYNASTYPROCESS_CACHED_SOURCE_METADATA_UNVERIFIED"),
    (lambda path: _rewrite(path, lambda d: d.update(source_recorded_at="yesterday")), "DYNASTYPROCESS_CACHED_SOURCE_METADATA_UNVERIFIED"),
    (lambda path: path.write_text(path.read_text()[: len(path.read_text()) // 2]), "DYNASTYPROCESS_CACHED_SOURCE_UNREADABLE"),
])
def test_corrupted_cached_copy_is_rejected_and_the_live_blocker_is_returned(isolated_cache_path, corrupt, blocker):
    _seed(isolated_cache_path)
    corrupt(isolated_cache_path)
    result = _acquire(isolated_cache_path, _outage)
    assert result["state"] == "BLOCKED" and result["mappings"] == []
    assert result["blockers"] == ["DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED"]
    assert result["cached_fallback"] == {"state": "UNUSABLE", "blocker": blocker}


def _restore_checksum(stored, raw):
    stored.update(raw_base64=base64.b64encode(raw).decode(), sha256=hashlib.sha256(raw).hexdigest())


def test_cached_copy_with_truncated_or_wrong_schema_csv_is_rejected_even_with_a_matching_checksum(isolated_cache_path):
    _seed(isolated_cache_path)
    _rewrite(isolated_cache_path, lambda d: _restore_checksum(d, b"sleeper_id,other_id\nsleeper-1,gsis-1\n"))
    wrong_schema = _acquire(isolated_cache_path, _outage)
    assert wrong_schema["state"] == "BLOCKED" and wrong_schema["cached_fallback"]["blocker"] == "DYNASTYPROCESS_CACHED_SOURCE_CONTENT_UNVERIFIED"

    _seed(isolated_cache_path, rows=[("sleeper-1", "gsis-1", "A"), ("sleeper-2", "gsis-2", "B")])
    _rewrite(isolated_cache_path, lambda d: _restore_checksum(d, source_fixture([("sleeper-1", "gsis-1", "A")])))  # truncated rows
    truncated = _acquire(isolated_cache_path, _outage)
    assert truncated["state"] == "BLOCKED" and truncated["cached_fallback"]["blocker"] == "DYNASTYPROCESS_CACHED_SOURCE_RECONCILIATION_MISMATCH"


def test_cached_copy_with_injected_duplicate_or_conflicting_sleeper_ids_is_rejected(isolated_cache_path):
    _seed(isolated_cache_path)
    conflicting = source_fixture([("sleeper-1", "gsis-1", "A"), ("sleeper-1", "gsis-2", "B")])
    _rewrite(isolated_cache_path, lambda d: _restore_checksum(d, conflicting))
    result = _acquire(isolated_cache_path, _outage)
    assert result["state"] == "BLOCKED" and result["mappings"] == []
    assert result["cached_fallback"]["blocker"] == "DYNASTYPROCESS_CACHED_SOURCE_RECONCILIATION_MISMATCH"


def test_cached_duplicate_and_conflicting_mappings_stay_rejected_per_player_exactly_as_live(isolated_cache_path):
    rows = [("same", "gsis-1", "A"), ("same", "gsis-1", "B"), ("conflict", "gsis-2", "C"), ("conflict", "gsis-3", "D"), ("ok", "gsis-4", "E")]
    live = _seed(isolated_cache_path, rows=rows)
    cached = _acquire(isolated_cache_path, _outage)
    assert cached["retrieval_mode"] == "CACHED_FALLBACK" and cached["mappings"] == live["mappings"]
    states = {item["source_player_id"]: (item["state"], item["gsis_id"]) for item in cached["mappings"]}
    assert states == {"same": ("AMBIGUOUS", None), "conflict": ("CONTRADICTORY", None), "ok": ("RESOLVED", "gsis-4")}


def test_cached_copy_older_than_the_source_age_bound_is_rejected(isolated_cache_path):
    import services.dynastyprocess_identity_source as source
    _seed(isolated_cache_path)
    released = datetime(2026, 10, 2, 5, 57, 53, tzinfo=timezone.utc)
    within = _acquire(isolated_cache_path, _outage, now=released + source.CACHED_SOURCE_MAX_AGE)
    assert within["retrieval_mode"] == "CACHED_FALLBACK"
    too_old = _acquire(isolated_cache_path, _outage, now=released + source.CACHED_SOURCE_MAX_AGE + timedelta(seconds=1))
    assert too_old["state"] == "BLOCKED" and too_old["cached_fallback"]["blocker"] == "DYNASTYPROCESS_CACHED_SOURCE_TOO_OLD"


def test_age_is_measured_from_the_source_commit_date_not_the_cache_save_time(isolated_cache_path):
    _seed(isolated_cache_path)
    _rewrite(isolated_cache_path, lambda d: d.update(source_recorded_at="2026-09-01T00:00:00Z"))  # saved "today" (NOW); source a month old
    result = _acquire(isolated_cache_path, _outage)
    assert json.loads(isolated_cache_path.read_text())["cached_at"] == NOW.isoformat()
    assert result["state"] == "BLOCKED" and result["cached_fallback"]["blocker"] == "DYNASTYPROCESS_CACHED_SOURCE_TOO_OLD"


def test_invalid_fresh_download_never_overwrites_a_good_cache(isolated_cache_path):
    _seed(isolated_cache_path)
    before = isolated_cache_path.read_bytes()
    malformed = _responses([("sleeper-1", "gsis-1", "Name")], version=NEWER_VERSION)
    malformed[RAW_FILE_URL.format(version=NEWER_VERSION)] = malformed[RAW_FILE_URL.format(version=NEWER_VERSION)].replace(b"gsis_id", b"other")
    result = _acquire(isolated_cache_path, _fetcher(malformed))
    assert isolated_cache_path.read_bytes() == before
    assert result["retrieval_mode"] == "CACHED_FALLBACK" and result["live_blocker"] == "DYNASTYPROCESS_IDENTITY_SCHEMA_UNVERIFIED"
    assert result["lineage"]["version"] == VERSION


def test_a_failed_write_leaves_the_previous_cache_intact_and_does_not_break_the_live_result(isolated_cache_path, monkeypatch):
    import services.dynastyprocess_identity_source as source
    _seed(isolated_cache_path)
    before = isolated_cache_path.read_bytes()

    def crash(_fd):
        raise OSError("disk full mid-write")
    monkeypatch.setattr(source.os, "fsync", crash)
    result = _acquire(isolated_cache_path, _fetcher(_responses([("sleeper-1", "gsis-NEW", "Name")], version=NEWER_VERSION)))
    assert result["state"] == "AVAILABLE" and result["retrieval_mode"] == "LIVE" and result["mappings"][0]["gsis_id"] == "gsis-NEW"
    assert isolated_cache_path.read_bytes() == before
    assert [item.name for item in isolated_cache_path.parent.iterdir()] == [isolated_cache_path.name]


def test_process_cache_serves_fallback_during_the_ttl_then_recovers_live_and_replaces_the_file(monkeypatch, isolated_cache_path):
    from services.dynastyprocess_identity_source import refresh_dynastyprocess_identity_source
    newer = _responses([("sleeper-1", "gsis-1", "Name")], version=NEWER_VERSION)
    # _cached_source consumes one outcome per HTTP request: live = 2 requests, an outage fails on the first request.
    source, calls, now = _cached_source(monkeypatch, [_ok_responses(), _ok_responses(), OSError("HTTP Error 503"), newer, newer])
    assert refresh_dynastyprocess_identity_source()["retrieval_mode"] == "LIVE" and len(calls) == 2
    source._acquire_cached.cache_clear()  # simulate a restart during the outage
    fallback = acquire_dynastyprocess_identity_source()
    assert fallback["retrieval_mode"] == "CACHED_FALLBACK" and fallback["mappings"][0]["gsis_id"] == "gsis-1" and len(calls) == 3
    now[0] += source.NEGATIVE_CACHE_SECONDS - 1
    assert acquire_dynastyprocess_identity_source() is fallback and len(calls) == 3  # no GitHub request during the TTL
    now[0] += 1
    recovered = acquire_dynastyprocess_identity_source()
    assert recovered["retrieval_mode"] == "LIVE" and recovered["lineage"]["version"] == NEWER_VERSION and len(calls) == 5
    assert json.loads(isolated_cache_path.read_text())["version"] == NEWER_VERSION
    assert acquire_dynastyprocess_identity_source() is recovered and len(calls) == 5


def test_waiver_and_team_identity_resolve_players_from_a_cached_fallback_and_show_the_mode(isolated_cache_path):
    from owner_operations import attach_waiver_opportunity_identity
    _seed(isolated_cache_path)
    identity_source = _acquire(isolated_cache_path, _outage)
    nflverse_lineage = {"source": "nflverse.players", "source_authority": "automated:nflverse", "artifact_id": "players", "version": "v1",
                        "checksum": "sha256:test", "retrieved_at": "2026-10-03T11:00:00Z", "coverage_state": "COMPLETE"}
    result = attach_waiver_opportunity_identity([{"player_id": "sleeper-1"}], {"sleeper-1": {}}, [{"gsis_id": "gsis-1"}], nflverse_lineage,
                                                identity_source=identity_source)
    candidate = result[0]
    assert candidate["opportunity_identity_state"] == "RESOLVED" and candidate["opportunity_player_id"] == "gsis-1"
    assert candidate["opportunity_identity_method"] == "dynastyprocess_gsis_id"  # same method/ID as live: recommendation rules unchanged
    assert candidate["opportunity_identity_lineage"]["identity_source"]["retrieval_mode"] == "CACHED_FALLBACK"
    assert candidate["opportunity_identity_note"] == identity_source["limitation"]


def test_my_team_position_card_shows_a_cached_identity_without_changing_the_decision(isolated_cache_path):
    import copy
    import test_position_decision_comparison as team
    _seed(isolated_cache_path)
    note = _acquire(isolated_cache_path, _outage)["limitation"]
    baseline = team.slot_of(team.run(), "WR1")["position_recommendation"]
    evidence = team.position_evidence()
    noted = copy.deepcopy(evidence)
    noted["evidence"]["players"]["B1"]["identity"]["note"] = note
    lineup = team.run(noted)
    rec = team.slot_of(lineup, "WR1")["position_recommendation"]
    assert (rec["state"], rec["action"], rec["votes"]) == (baseline["state"], baseline["action"], baseline["votes"])  # same rule outcome
    assert f"PB1 identity: {note}" in rec["limitations"] and f"PB1 identity: {note}" not in baseline["limitations"]
    assert f"PB1 identity: {note}" in team.render(lineup)


def test_position_evidence_reader_carries_the_cached_identity_note_through():
    import services.position_decision_comparison as rule
    import test_position_decision_comparison as team
    rows = [("WR", code, week, 20.0, 3, None, None) for code in team.TEAMS for week in range(1, 16)]
    subjects = {"10": {"gsis_id": "00-A", "identity_state": "RESOLVED", "method": "dynastyprocess_gsis_id", "note": "Cached copy of DynastyProcess ..."},
                "11": {"gsis_id": "00-B", "identity_state": "RESOLVED", "method": "sleeper_crosswalk"}}
    result = rule.read_position_evidence(team.FakeConnection(rows), season=2026, week=16, subjects=subjects,
                                         read_usage=lambda *a, **k: {"state": "AVAILABLE", "blockers": [], "rows": []},
                                         read_snaps=lambda *a, **k: {"rows": []})
    assert result["players"]["10"]["identity"]["note"] == "Cached copy of DynastyProcess ..."
    assert "note" not in result["players"]["11"]["identity"] and result["players"]["10"]["identity"]["gsis_id"] == "00-A"


def test_a_naive_now_is_treated_as_utc_and_never_raises(isolated_cache_path):
    _seed(isolated_cache_path, now=NOW.replace(tzinfo=None))
    assert json.loads(isolated_cache_path.read_text())["cached_at"] == NOW.isoformat()
    fallback = _acquire(isolated_cache_path, _outage, now=NOW.replace(tzinfo=None))
    assert fallback["retrieval_mode"] == "CACHED_FALLBACK"
    too_old = _acquire(isolated_cache_path, _outage, now=(NOW + timedelta(days=30)).replace(tzinfo=None))
    assert too_old["state"] == "BLOCKED" and too_old["cached_fallback"]["blocker"] == "DYNASTYPROCESS_CACHED_SOURCE_TOO_OLD"


@pytest.mark.parametrize("released_at", ["2026-09-01T00:00:00Z", "not-a-date", "2026-10-02T05:57:53", "2026-10-05T00:00:00Z"])
def test_a_live_download_with_an_unusable_source_date_is_returned_but_never_replaces_a_good_cache(isolated_cache_path, released_at, caplog):
    _seed(isolated_cache_path)
    before = isolated_cache_path.read_bytes()
    live = _acquire(isolated_cache_path, _fetcher(_responses([("sleeper-1", "gsis-NEW", "Name")], version=NEWER_VERSION, released_at=released_at)))
    assert live["state"] == "AVAILABLE" and live["retrieval_mode"] == "LIVE" and live["mappings"][0]["gsis_id"] == "gsis-NEW"  # behaviour unchanged
    assert live["lineage"]["source_recorded_at"] == released_at
    assert isolated_cache_path.read_bytes() == before and "not persisted" in caplog.text


def test_suite_isolation_blocks_the_network_and_the_real_cache_path(isolated_cache_path):
    import services.dynastyprocess_identity_source as source
    assert source.CACHE_PATH == isolated_cache_path
    result = acquire_dynastyprocess_identity_source()  # the default, unpatched path a route would take
    assert result["state"] == "BLOCKED" and result["cached_fallback"]["blocker"] == "DYNASTYPROCESS_CACHED_SOURCE_MISSING"
    assert not isolated_cache_path.exists()
