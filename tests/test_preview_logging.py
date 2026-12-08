"""Verify anonymous free previews are logged and visible on /api/admin/previews."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import app
from tests.packet_helpers import sample


def test_public_preview_logs_event_and_admin_can_read(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-pw")
    from permit_packets import orders
    monkeypatch.setattr(orders, "SQLITE_PATH", str(tmp_path / "orders.db"))
    orders._migrated.clear()

    client = TestClient(app)
    payload = sample("ev_charger")
    res = client.post("/api/public/preview/ev-charger", json=payload)
    assert res.status_code == 200

    # Unauthenticated admin request rejected
    assert client.get("/api/admin/previews").status_code == 401

    # Authenticated admin request sees the logged preview
    adm = client.get("/api/admin/previews", auth=("admin", "test-admin-pw"))
    assert adm.status_code == 200
    previews = adm.json()["previews"]
    assert len(previews) == 1
    assert previews[0]["job_slug"] == "ev-charger"
    assert previews[0]["address"] == payload["address"]
