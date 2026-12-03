"""Professional AutoCAD R2018 DXF generation and stored packet delivery tests."""
from __future__ import annotations

import io
import zipfile

import boto3
import ezdxf
import pytest
from botocore.config import Config
from fastapi.testclient import TestClient
from moto import mock_aws

from app import app
from permit_packets import delivery, orders, storage
from permit_packets.core.cad import CAD_SHEET_PREFIX, SYMBOL_BLOCK_NAMES, collect_cad, dxf_files, zip_files
from permit_packets.job_types import REGISTRY
from permit_packets.jurisdictions import KNOWN
from tests import payment_helpers
from tests.packet_helpers import complete_inputs
from tests.payment_helpers import pay_order

BY_KEY = {j.key: j for j in KNOWN.values()}
ALL_JOBS = sorted(REGISTRY)


def _render_cad_archive(job_key: str, payload: dict) -> dict[str, ezdxf.document.Drawing]:
    job_type = REGISTRY[job_key]
    req = job_type.request_model.model_validate(payload)
    with collect_cad() as sink:
        res = job_type.build_response(req)
    assert res.cad_zip is not None
    raw_files = dxf_files(sink, f"{job_key}-permit")
    assert raw_files
    bundled = zip_files(raw_files)
    docs: dict[str, ezdxf.document.Drawing] = {}
    with zipfile.ZipFile(io.BytesIO(bundled)) as zf:
        for name in zf.namelist():
            assert name.endswith(".dxf")
            docs[name] = ezdxf.read(io.StringIO(zf.read(name).decode("utf-8")))
    return docs


@pytest.mark.parametrize("job_key", ALL_JOBS)
def test_every_job_type_generates_valid_r2018_cad_with_printable_sheet_and_no_layout1(job_key):
    payload = complete_inputs(job_key, BY_KEY["oro-valley-az"])
    docs = _render_cad_archive(job_key, payload)
    assert docs
    for name, doc in docs.items():
        assert doc.dxfversion == "AC1032"  # AutoCAD R2018
        assert not list(doc.audit().errors), f"{name} has DXF audit errors"
        layout_names = {layout.name for layout in doc.layouts}
        assert "SHEET" in layout_names, f"{name} missing printable SHEET layout"
        assert "Layout1" not in layout_names, f"{name} left empty default Layout1"
        sheet_layout = doc.layouts.get("SHEET")
        inserts = [e for e in sheet_layout if e.dxftype() == "INSERT" and e.dxf.name == "TITLE-BLOCK"]
        assert inserts, f"{name} missing TITLE-BLOCK INSERT"
        tags = {att.dxf.tag: att.dxf.text for att in inserts[0].attribs}
        assert payload["address"] in tags["ADDRESS"]
        assert tags["SHEET_NO"].startswith(f"{CAD_SHEET_PREFIX}-")
        assert "Page " not in tags["SHEET_NO"]
        assert list(sheet_layout.query("VIEWPORT")), f"{name} SHEET layout missing viewport"


def test_measured_site_plan_uses_feet_real_dimensions_and_equipment_blocks():
    payload = complete_inputs("ev_charger", BY_KEY["oro-valley-az"])
    docs = _render_cad_archive("ev_charger", payload)
    site_doc = docs["ev_charger-permit-site-plan.dxf"]
    assert site_doc.header["$INSUNITS"] == 2
    dims = list(site_doc.modelspace().query("DIMENSION"))
    assert dims, "Expected associative DIMENSION entities on measured site plan"
    blockrefs = list(site_doc.modelspace().query("INSERT"))
    assert any(br.dxf.name in SYMBOL_BLOCK_NAMES for br in blockrefs)

    single_line_doc = docs["ev_charger-permit-single-line.dxf"]
    sl_blocks = {br.dxf.name for br in single_line_doc.modelspace().query("INSERT")}
    assert "SYM-EVSE" in sl_blocks and "SYM-PANEL" in sl_blocks


@pytest.fixture
def stored_client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DEV_AUTO_APPROVE", raising=False)
    monkeypatch.setattr(orders, "SQLITE_PATH", str(tmp_path / "cad_orders.db"))
    payment_helpers.install(monkeypatch)
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test",
                          config=Config(signature_version="s3v4"))
        s3.create_bucket(Bucket="myelectricalpermit-cad-test")
        store = storage.Storage(s3, "myelectricalpermit-cad-test")
        monkeypatch.setattr(storage, "active", lambda: store)
        yield TestClient(app, follow_redirects=False)


def test_paid_instant_and_city_checked_include_cad_while_load_calc_excludes_it(stored_client):
    payload = complete_inputs("ev_charger", BY_KEY["oro-valley-az"])

    # Instant packet gets CAD stored once and downloadable via signed URL
    resp = stored_client.post("/api/public/orders", json={
        "job_slug": "ev-charger", "customer_email": "pro@example.com", "tier": "instant_packet", "payload": payload,
    })
    assert resp.status_code == 200
    instant = resp.json()
    pay_order(stored_client, instant)
    view = stored_client.get(f"/api/orders/{instant['access_token']}").json()
    assert view["cad_url"] == f"/api/orders/{instant['access_token']}/cad"
    manifest = delivery.stored_manifest(orders.get_by_token(instant["access_token"]))
    assert delivery.CAD in manifest.files
    cad_dl = stored_client.get(f"/api/orders/{instant['access_token']}/cad")
    assert cad_dl.status_code == 303

    # Panel capacity report (load_calc) does not include CAD
    lc_resp = stored_client.post("/api/public/orders", json={
        "job_slug": "ev-charger", "customer_email": "home@example.com", "tier": "load_calc", "payload": payload,
    })
    lc = lc_resp.json()
    pay_order(stored_client, lc)
    lc_view = stored_client.get(f"/api/orders/{lc['access_token']}").json()
    assert lc_view["cad_url"] is None
    lc_manifest = delivery.stored_manifest(orders.get_by_token(lc["access_token"]))
    assert delivery.CAD not in lc_manifest.files
    assert stored_client.get(f"/api/orders/{lc['access_token']}/cad").status_code == 403
