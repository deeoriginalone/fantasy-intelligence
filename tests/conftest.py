"""Suite-wide isolation for the DynastyProcess identity source.

No test may reach GitHub or write the real last-verified copy (instance/dynastyprocess-identities.json): the default network fetch raises,
the cache path points at a per-test temporary directory (outside the test's own ``tmp_path``), and the process cache is cleared around every
test. Tests that inject ``fetch_bytes`` (or monkeypatch ``_fetch_bytes``) keep working unchanged.
"""
import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def dynastyprocess_cache_path(tmp_path_factory, monkeypatch):
    import services.dynastyprocess_identity_source as source

    real = Path(source.CACHE_PATH).resolve()
    violations = []

    def targets_real(target):
        try:
            return Path(os.fsdecode(target)).resolve() == real
        except (TypeError, ValueError, OSError):
            return False

    def blocked_fetch(url):
        raise OSError(f"network disabled in tests: {url}")

    original_persist = source._persist_verified

    def guarded_persist(path, *args, **kwargs):
        if targets_real(path):
            violations.append(f"_persist_verified -> {path}")
            raise AssertionError("a test attempted to write the real DynastyProcess identity cache")
        return original_persist(path, *args, **kwargs)

    original_replace = os.replace

    def guarded_replace(src, dst, *args, **kwargs):
        if targets_real(dst):
            violations.append(f"os.replace -> {dst}")
            raise AssertionError("a test attempted to replace the real DynastyProcess identity cache")
        return original_replace(src, dst, *args, **kwargs)

    path = tmp_path_factory.mktemp("dynastyprocess-identity") / "dynastyprocess-identities.json"
    monkeypatch.setattr(source, "CACHE_PATH", path)
    monkeypatch.setattr(source, "_fetch_bytes", blocked_fetch)
    monkeypatch.setattr(source, "_persist_verified", guarded_persist)
    monkeypatch.setattr(os, "replace", guarded_replace)
    source._acquire_cached.cache_clear()
    yield path
    source._acquire_cached.cache_clear()
    assert not violations, f"real DynastyProcess identity cache targeted: {violations}"
