import pytest


@pytest.fixture(autouse=True)
def _no_mapbox_token_unless_a_test_sets_one(monkeypatch):
    """A developer's own MAPBOX_TOKEN must not change which service a test talks to."""
    monkeypatch.delenv("MAPBOX_TOKEN", raising=False)


@pytest.fixture(autouse=True)
def _no_rate_limits_unless_a_test_sets_them(monkeypatch):
    """The suite makes far more calls than one visitor would; test_rate_limit.py turns the limits back on."""
    for bucket in ("SUGGEST", "PROPERTY", "PREVIEW", "PHOTOS"):
        monkeypatch.setenv(f"RATE_LIMIT_{bucket}", "0")


@pytest.fixture(autouse=True)
def _no_file_storage_unless_a_test_sets_it(monkeypatch):
    """A developer's own R2 credentials must never let a test read or write a real bucket."""
    from permit_packets import storage

    for name in storage.ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    storage._from_env.cache_clear()
