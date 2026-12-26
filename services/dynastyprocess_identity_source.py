"""Acquire exact Sleeper-to-GSIS identities from the automated DynastyProcess artifact."""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
import time
from typing import Any, Callable
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

COMMIT_API_URL = "https://api.github.com/repos/DynastyProcess/data/commits?path=files%2Fdb_playerids.csv&per_page=1"
RAW_FILE_URL = "https://raw.githubusercontent.com/DynastyProcess/data/{version}/files/db_playerids.csv"
ARTIFACT_ID = "DynastyProcess/files/db_playerids.csv"
SCHEMA_VERSION = "dynastyprocess-player-identities.v1"
LICENSE_ID = "GPL-3.0"
REQUIRED_COLUMNS = {"sleeper_id", "gsis_id"}
# A successful artifact is kept for the process lifetime (unchanged); a BLOCKED result (rate limit, outage) is reused only for this many
# seconds and then retried, so one transient failure never pins identities unresolved until restart and GitHub is not hit per request.
NEGATIVE_CACHE_SECONDS = 300
# Last VERIFIED artifact, kept so a temporary GitHub outage does not remove valid identities. instance/ is gitignored; tests override the
# path (module attribute or ``cache_path=``) and must never write the real file. Only a fully validated fresh fetch is persisted.
CACHE_PATH = Path(__file__).resolve().parent.parent / "instance" / "dynastyprocess-identities.json"
CACHE_FILE_SCHEMA_VERSION = "dynastyprocess-identities-cache.v1"
# PROVISIONAL safety bound: a cached copy is usable only while its SOURCE commit date (source_recorded_at) is at most this old. The cache
# save/retrieval time is never treated as source currency.
CACHED_SOURCE_MAX_AGE = timedelta(days=14)
RETRIEVAL_LIVE = "LIVE"
RETRIEVAL_CACHED_FALLBACK = "CACHED_FALLBACK"
_VERSION_PATTERN = re.compile(r"[0-9a-fA-F]{40}")


def acquire_dynastyprocess_identity_source(
    *,
    fetch_bytes: Callable[[str], bytes] | None = None,
    retrieved_at: Any = None,
    cache_path: str | os.PathLike | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fetch a file-versioned ID artifact and fail closed for duplicate Sleeper keys.

    Without arguments the process-cached path is used (persisting to / falling back on ``CACHE_PATH``). With an injected fetch the call is
    uncached; it persists and falls back only when ``cache_path`` is given, so injected calls never touch the real instance file.
    """
    if fetch_bytes is None and retrieved_at is None and cache_path is None:
        return _acquire_cached()
    return _acquire_with_fallback(fetch_bytes or _fetch_bytes, retrieved_at, cache_path, now)


def refresh_dynastyprocess_identity_source() -> dict[str, Any]:
    """Clear process-local metadata and acquire the latest file release."""
    _acquire_cached.cache_clear()
    return _acquire_cached()


_clock: Callable[[], float] = time.monotonic
_utcnow: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
_cache: dict[str, Any] = {}
_cache_lock = threading.Lock()


def _acquire_cached() -> dict[str, Any]:
    with _cache_lock:
        if "success" in _cache:
            return _cache["success"]
        blocked = _cache.get("blocked")
        if blocked is not None and _clock() - blocked[0] < NEGATIVE_CACHE_SECONDS:
            return blocked[1]
        result = _acquire_with_fallback(_fetch_bytes, None, CACHE_PATH, None)
        if result.get("retrieval_mode") != RETRIEVAL_LIVE:
            # BLOCKED or CACHED_FALLBACK: both are reused only for the negative TTL, then live is retried (no GitHub hammering meanwhile).
            _cache["blocked"] = (_clock(), result)
        else:
            _cache.clear()
            _cache["success"] = result
        return result


def _cache_clear() -> None:
    with _cache_lock:
        _cache.clear()


_acquire_cached.cache_clear = _cache_clear  # type: ignore[attr-defined]  # same interface the lru_cache exposed


def _acquire_with_fallback(fetch_bytes: Callable[[str], bytes], retrieved_at: Any, cache_path: Any, now: datetime | None) -> dict[str, Any]:
    """Live fetch; on success persist the verified raw artifact, on any failure serve a re-verified cached copy or fail closed."""
    live, raw = _acquire_live(fetch_bytes, retrieved_at)
    if cache_path is None:
        return live
    path = Path(cache_path)
    now = _aware_utc(now)
    if live.get("state") == "AVAILABLE":
        # Persist only a copy the fallback could later use: an unusable source date must never replace a good cache. Live result unchanged.
        date_blocker = _source_date_blocker(live["lineage"].get("source_recorded_at"), now)
        if date_blocker is not None:
            logger.warning("Live DynastyProcess identity artifact not persisted (%s); previous cached copy kept", date_blocker)
            return live
        try:
            _persist_verified(path, raw, live, now)
        except Exception:  # noqa: BLE001 - a write failure never breaks the live result
            logger.exception("Verified DynastyProcess identity artifact could not be persisted to %s", path)
        return live
    live_blocker = (live.get("blockers") or ["DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED"])[0]
    cached, cache_blocker = _load_cached(path, now, live_blocker)
    if cached is not None:
        logger.warning("DynastyProcess live refresh failed (%s); serving cached copy of version %s", live_blocker, cached["lineage"]["version"][:8])
        return cached
    if cache_blocker != "DYNASTYPROCESS_CACHED_SOURCE_MISSING":
        logger.warning("DynastyProcess cached copy unusable (%s); live refresh failed (%s)", cache_blocker, live_blocker)
    live["cached_fallback"] = {"state": "UNUSABLE", "blocker": cache_blocker}
    return live


def _acquire_live(fetch_bytes: Callable[[str], bytes], retrieved_at: Any) -> tuple[dict[str, Any], bytes | None]:
    retrieved = retrieved_at
    try:
        release_payload = json.loads(fetch_bytes(COMMIT_API_URL).decode("utf-8"))
        if not isinstance(release_payload, list) or not release_payload:
            return _blocked("DYNASTYPROCESS_RELEASE_UNAVAILABLE", retrieved), None
        release = release_payload[0]
        version = str(release.get("sha") or "").strip()
        commit = release.get("commit") or {}
        source_recorded_at = str(
            (commit.get("committer") or {}).get("date")
            or (commit.get("author") or {}).get("date")
            or ""
        ).strip()
        if not _VERSION_PATTERN.fullmatch(version) or not source_recorded_at:
            return _blocked("DYNASTYPROCESS_RELEASE_METADATA_UNVERIFIED", retrieved), None
        source_url = RAW_FILE_URL.format(version=version)
        raw = fetch_bytes(source_url)
    except Exception:
        return _blocked("DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED", retrieved), None
    result = _verify_artifact(raw, version=version, source_url=source_url, source_recorded_at=source_recorded_at, retrieved_at=retrieved)
    if result.get("state") == "AVAILABLE":
        result["retrieval_mode"] = RETRIEVAL_LIVE
        result["lineage"]["retrieval_mode"] = RETRIEVAL_LIVE
    return result, raw


def _verify_artifact(raw: bytes, *, version: str, source_url: str, source_recorded_at: str, retrieved_at: Any) -> dict[str, Any]:
    """The single CSV validation used for both a fresh download and a cached copy (schema, reconciliation, duplicate/conflict states)."""
    retrieved = retrieved_at
    try:
        checksum = hashlib.sha256(raw).hexdigest()
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    except Exception:
        return _blocked("DYNASTYPROCESS_IDENTITY_RETRIEVAL_FAILED", retrieved)

    if not rows or not REQUIRED_COLUMNS.issubset(rows[0]):
        return _blocked("DYNASTYPROCESS_IDENTITY_SCHEMA_UNVERIFIED", retrieved)

    mapping_rows: dict[str, list[str]] = {}
    missing_sleeper_id_rows = 0
    missing_gsis_id_rows = 0
    for row in rows:
        sleeper_id = str(row.get("sleeper_id") or "").strip()
        gsis_id = str(row.get("gsis_id") or "").strip()
        if not sleeper_id:
            missing_sleeper_id_rows += 1
            continue
        mapping_rows.setdefault(sleeper_id, []).append(gsis_id)
        if not gsis_id:
            missing_gsis_id_rows += 1

    mappings = []
    duplicate_sleeper_id_count = 0
    contradictory_sleeper_id_count = 0
    resolved_mapping_count = 0
    unresolved_mapping_count = 0
    for sleeper_id, gsis_ids in mapping_rows.items():
        distinct_gsis_ids = sorted({value for value in gsis_ids if value})
        if len(gsis_ids) > 1:
            duplicate_sleeper_id_count += 1
            state = "CONTRADICTORY" if len(distinct_gsis_ids) > 1 else "AMBIGUOUS"
            blocker = "DYNASTYPROCESS_IDENTITY_CONTRADICTORY" if state == "CONTRADICTORY" else "DYNASTYPROCESS_IDENTITY_DUPLICATE"
            contradictory_sleeper_id_count += int(state == "CONTRADICTORY")
            gsis_id = None
        elif not distinct_gsis_ids:
            state = "UNRESOLVED"
            blocker = "DYNASTYPROCESS_GSIS_ID_UNAVAILABLE"
            gsis_id = None
            unresolved_mapping_count += 1
        else:
            state = "RESOLVED"
            blocker = None
            gsis_id = distinct_gsis_ids[0]
            resolved_mapping_count += 1
        mappings.append({
            "source_player_id": sleeper_id,
            "gsis_id": gsis_id,
            "state": state,
            "source_row_count": len(gsis_ids),
            "blocker": blocker,
        })

    mapped_source_row_count = sum(len(values) for values in mapping_rows.values())
    reconciliation = {
        "input_row_count": len(rows),
        "mapped_source_row_count": mapped_source_row_count,
        "missing_sleeper_id_row_count": missing_sleeper_id_rows,
        "reconciled": mapped_source_row_count + missing_sleeper_id_rows == len(rows),
        "resolved_mapping_count": resolved_mapping_count,
        "unresolved_mapping_count": unresolved_mapping_count,
        "duplicate_sleeper_id_count": duplicate_sleeper_id_count,
        "contradictory_sleeper_id_count": contradictory_sleeper_id_count,
        "missing_gsis_id_row_count": missing_gsis_id_rows,
    }
    if not reconciliation["reconciled"]:
        return _blocked("DYNASTYPROCESS_IDENTITY_RECONCILIATION_FAILED", retrieved)

    retrieved = retrieved or datetime.now(timezone.utc).isoformat()
    lineage = {
        "source": source_url,
        "source_authority": "automated:DynastyProcess",
        "artifact_id": ARTIFACT_ID,
        "version": version,
        "checksum": checksum,
        "source_recorded_at": source_recorded_at,
        "retrieved_at": retrieved,
        "schema_version": SCHEMA_VERSION,
        "license": LICENSE_ID,
        "license_url": f"https://github.com/DynastyProcess/data/blob/{version}/LICENSE",
        "delivery": "GitHub Actions automated player ID pipeline",
        "record_count": len(rows),
        "completeness_state": "COMPLETE",
        "reconciliation": reconciliation,
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "state": "AVAILABLE",
        "mappings": mappings,
        "lineage": lineage,
        "blockers": [],
        "decision_effect": "INFORMATIONAL_ONLY",
    }


def _aware_utc(value: datetime | None) -> datetime:
    """Normalise an injected or clock ``now`` to aware UTC; a naive value is treated as UTC (never raises on comparison)."""
    value = value if value is not None else _utcnow()
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _source_date_blocker(source_recorded_at: Any, now: datetime) -> str | None:
    """The single source-currency check for persisting and for using a cached copy (measured from the source commit date only)."""
    recorded = _parse_instant(source_recorded_at)
    if recorded is None or recorded > now + timedelta(hours=1):  # unparseable, naive, or future: the source date cannot be trusted
        return "DYNASTYPROCESS_CACHED_SOURCE_METADATA_UNVERIFIED"
    if now - recorded > CACHED_SOURCE_MAX_AGE:
        return "DYNASTYPROCESS_CACHED_SOURCE_TOO_OLD"
    return None


def _persist_verified(path: Path, raw: bytes | None, result: dict[str, Any], now: datetime | None) -> None:
    """Atomically replace the last-verified copy: temp file in the same directory, fsync, os.replace. Never partially written."""
    if raw is None:
        raise ValueError("verified raw artifact missing")
    lineage = result["lineage"]
    payload = {
        "cache_schema_version": CACHE_FILE_SCHEMA_VERSION,
        "schema_version": SCHEMA_VERSION,
        "artifact_id": ARTIFACT_ID,
        "version": lineage["version"],
        "source_url": lineage["source"],
        "source_recorded_at": lineage["source_recorded_at"],
        "retrieved_at": lineage["retrieved_at"],
        "cached_at": _aware_utc(now).isoformat(),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "license": LICENSE_ID,
        "record_count": lineage["record_count"],
        "row_counts": dict(lineage["reconciliation"]),
        "raw_base64": base64.b64encode(raw).decode("ascii"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _parse_instant(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def _load_cached(path: Path, now: datetime, live_blocker: str) -> tuple[dict[str, Any] | None, str]:
    """Fully re-verify the cached copy; any failure returns (None, reason) so the caller fails closed with the live blocker."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "DYNASTYPROCESS_CACHED_SOURCE_MISSING"
    except OSError:
        return None, "DYNASTYPROCESS_CACHED_SOURCE_UNREADABLE"
    try:
        stored = json.loads(text)
    except ValueError:
        return None, "DYNASTYPROCESS_CACHED_SOURCE_UNREADABLE"
    if not isinstance(stored, dict):
        return None, "DYNASTYPROCESS_CACHED_SOURCE_SCHEMA_UNVERIFIED"
    expected = {"cache_schema_version": CACHE_FILE_SCHEMA_VERSION, "schema_version": SCHEMA_VERSION, "artifact_id": ARTIFACT_ID, "license": LICENSE_ID}
    if any(stored.get(key) != value for key, value in expected.items()) or not isinstance(stored.get("row_counts"), dict):
        return None, "DYNASTYPROCESS_CACHED_SOURCE_SCHEMA_UNVERIFIED"
    version = stored.get("version")
    if not isinstance(version, str) or not _VERSION_PATTERN.fullmatch(version) or stored.get("source_url") != RAW_FILE_URL.format(version=version):
        return None, "DYNASTYPROCESS_CACHED_SOURCE_METADATA_UNVERIFIED"
    recorded = _parse_instant(stored.get("source_recorded_at"))
    if recorded is None or _parse_instant(stored.get("cached_at")) is None or not str(stored.get("retrieved_at") or "").strip():
        return None, "DYNASTYPROCESS_CACHED_SOURCE_METADATA_UNVERIFIED"
    try:
        raw = base64.b64decode(str(stored.get("raw_base64") or ""), validate=True)
    except (binascii.Error, ValueError):
        return None, "DYNASTYPROCESS_CACHED_SOURCE_UNREADABLE"
    if not isinstance(stored.get("sha256"), str) or hashlib.sha256(raw).hexdigest() != stored["sha256"]:
        return None, "DYNASTYPROCESS_CACHED_SOURCE_CHECKSUM_MISMATCH"
    date_blocker = _source_date_blocker(stored.get("source_recorded_at"), _aware_utc(now))
    if date_blocker is not None:
        return None, date_blocker
    result = _verify_artifact(raw, version=version, source_url=stored["source_url"], source_recorded_at=str(stored["source_recorded_at"]),
                              retrieved_at=stored["retrieved_at"])
    if result.get("state") != "AVAILABLE":
        return None, "DYNASTYPROCESS_CACHED_SOURCE_CONTENT_UNVERIFIED"
    lineage = result["lineage"]
    if lineage["reconciliation"] != stored["row_counts"] or lineage["record_count"] != stored.get("record_count"):
        return None, "DYNASTYPROCESS_CACHED_SOURCE_RECONCILIATION_MISMATCH"
    limitation = (f"Cached copy of DynastyProcess version {version[:8]} (source recorded {recorded.date().isoformat()}); "
                  f"live refresh failed: {live_blocker}.")
    fallback = {"retrieval_mode": RETRIEVAL_CACHED_FALLBACK, "live_blocker": live_blocker, "cached_at": stored["cached_at"],
                "source_recorded_at": stored["source_recorded_at"], "limitation": limitation}
    lineage.update(fallback, source_authority="automated:DynastyProcess (last verified local copy)")
    result.update(fallback)
    return result, ""


def _fetch_bytes(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "fantasy-intelligence-identity-source/1.0"})
    with urlopen(request, timeout=30) as response:
        return response.read()


def _blocked(blocker: str, retrieved_at: Any) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "state": "BLOCKED",
        "mappings": [],
        "lineage": {
            "source": COMMIT_API_URL,
            "artifact_id": ARTIFACT_ID,
            "retrieved_at": retrieved_at or datetime.now(timezone.utc).isoformat(),
            "schema_version": SCHEMA_VERSION,
            "completeness_state": "UNAVAILABLE",
        },
        "blockers": [blocker],
        "decision_effect": "INFORMATIONAL_ONLY",
    }