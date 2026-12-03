"""Native AutoCAD .dwg conversion via Autodesk Platform Services (APS) Automation API v3."""
from __future__ import annotations

import io
import json
import zipfile
from urllib.parse import unquote, urlparse

import boto3
import httpx
import pytest
from botocore.config import Config
from fastapi.testclient import TestClient
from moto import mock_aws

from app import app
from permit_packets import delivery, orders, storage
from permit_packets.core import dwg
from permit_packets.jurisdictions import KNOWN
from tests import payment_helpers
from tests.packet_helpers import complete_inputs
from tests.payment_helpers import pay_order

BY_KEY = {j.key: j for j in KNOWN.values()}
FAKE_DWG_BYTES = b"AC1032\x00\x00\x00\x00fake-native-autocad-2018-dwg-payload"


@pytest.fixture(autouse=True)
def clean_dwg_state(monkeypatch):
    dwg.reset_cache()
    monkeypatch.delenv("APS_CLIENT_ID", raising=False)
    monkeypatch.delenv("APS_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("APS_AUTOCAD_ENGINE", raising=False)
    yield
    dwg.reset_cache()


@pytest.fixture
def env_bucket(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DEV_AUTO_APPROVE", raising=False)
    monkeypatch.setattr(orders, "SQLITE_PATH", str(tmp_path / "dwg_orders.db"))
    payment_helpers.install(monkeypatch)
    with mock_aws():
        s3 = boto3.client(
            "s3",
            region_name="us-east-1",
            aws_access_key_id="test",
            aws_secret_access_key="test",
            config=Config(signature_version="s3v4"),
        )
        s3.create_bucket(Bucket="myelectricalpermit-dwg-test")
        store = storage.Storage(s3, "myelectricalpermit-dwg-test")
        monkeypatch.setattr(storage, "active", lambda: store)
        yield store


def _install_fake_aps(monkeypatch, store: storage.Storage, *, fail_workitem: bool = False):
    """Mock APS OAuth v2 + Automation API v3 endpoints and simulate AutoCAD writing .dwg to R2."""
    state = {"activity_created": False, "workitems": 0, "headers_seen": []}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/authentication/v2/token":
            assert request.headers["authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "aps-test-token", "expires_in": 3599})
        if path == "/da/us-east/v3/forgeapps/me":
            return httpx.Response(200, json="lilosgrowth")
        if path == "/da/us-east/v3/engines":
            return httpx.Response(200, json={"data": ["Autodesk.AutoCAD+24_3", "Autodesk.AutoCAD+26_0"]})
        if path == "/da/us-east/v3/activities/lilosgrowth.DxfToDwg+prod":
            return httpx.Response(200 if state["activity_created"] else 404, json={})
        if path == "/da/us-east/v3/activities":
            body = request.read().decode("utf-8")
            assert "Autodesk.AutoCAD+26_0" in body
            state["activity_created"] = True
            return httpx.Response(200, json={"id": "DxfToDwg", "version": 1})
        if path == "/da/us-east/v3/activities/DxfToDwg/aliases":
            return httpx.Response(200, json={"id": "prod", "version": 1})
        if path == "/da/us-east/v3/workitems":
            state["workitems"] += 1
            if fail_workitem:
                return httpx.Response(402, json={"detail": "Insufficient Flex tokens"})
            req_json = json.loads(request.read().decode("utf-8"))
            out_arg = req_json["arguments"]["outputDwg"]
            state["headers_seen"].append(out_arg.get("headers", {}))
            raw_path = unquote(urlparse(out_arg["url"]).path).lstrip("/")
            out_key = raw_path.removeprefix(f"{store.bucket}/")
            store.put(out_key, FAKE_DWG_BYTES, dwg.STAGING_CONTENT_TYPE)
            return httpx.Response(200, json={"id": f"wi-{state['workitems']}", "status": "pending"})
        if path.startswith("/da/us-east/v3/workitems/wi-"):
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1], "status": "success"})
        raise AssertionError(f"Unexpected APS call: {request.method} {request.url}")

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(dwg.httpx, "Client", patched_client)
    return state


def test_paid_order_bundles_native_dwg_alongside_dxf_and_cleans_staging(env_bucket, monkeypatch):
    monkeypatch.setenv("APS_CLIENT_ID", "aps-id")
    monkeypatch.setenv("APS_CLIENT_SECRET", "aps-secret")
    aps = _install_fake_aps(monkeypatch, env_bucket)

    client = TestClient(app, follow_redirects=False)
    payload = complete_inputs("ev_charger", BY_KEY["oro-valley-az"])
    order = client.post("/api/public/orders", json={
        "job_slug": "ev-charger", "customer_email": "pro@example.com", "tier": "instant_packet", "payload": payload,
    }).json()
    pay_order(client, order)

    view = client.get(f"/api/orders/{order['access_token']}").json()
    assert view["cad_formats"] == ["dwg", "dxf"]
    assert aps["activity_created"] is True
    assert aps["workitems"] == 3  # site-plan, single-line, panel-schedule
    assert all(h.get("Content-Type") == dwg.STAGING_CONTENT_TYPE for h in aps["headers_seen"])

    manifest = delivery.stored_manifest(orders.get_by_token(order["access_token"]))
    cad_bytes = env_bucket.get(manifest.files[delivery.CAD].key)
    with zipfile.ZipFile(io.BytesIO(cad_bytes)) as zf:
        names = set(zf.namelist())
        dwgs = {n for n in names if n.endswith(".dwg")}
        dxfs = {n for n in names if n.endswith(".dxf")}
        assert len(dwgs) == len(dxfs) == 3
        for dwg_name in dwgs:
            assert zf.read(dwg_name).startswith(b"AC1032")

    # All temporary uploads/ staging files were cleaned up immediately
    listing = env_bucket._client.list_objects_v2(Bucket=env_bucket.bucket)
    keys = [item["Key"] for item in listing.get("Contents", [])]
    assert not any(k.startswith("uploads/") for k in keys)


def test_aps_failure_falls_back_cleanly_to_dxf_without_blocking_paid_order(env_bucket, monkeypatch):
    monkeypatch.setenv("APS_CLIENT_ID", "aps-id")
    monkeypatch.setenv("APS_CLIENT_SECRET", "aps-secret")
    _install_fake_aps(monkeypatch, env_bucket, fail_workitem=True)

    client = TestClient(app, follow_redirects=False)
    payload = complete_inputs("ev_charger", BY_KEY["oro-valley-az"])
    order = client.post("/api/public/orders", json={
        "job_slug": "ev-charger", "customer_email": "pro@example.com", "tier": "instant_packet", "payload": payload,
    }).json()
    pay_order(client, order)

    view = client.get(f"/api/orders/{order['access_token']}").json()
    assert view["cad_formats"] == ["dxf"]
    manifest = delivery.stored_manifest(orders.get_by_token(order["access_token"]))
    cad_bytes = env_bucket.get(manifest.files[delivery.CAD].key)
    with zipfile.ZipFile(io.BytesIO(cad_bytes)) as zf:
        names = set(zf.namelist())
        assert all(n.endswith(".dxf") for n in names) and len(names) == 3
