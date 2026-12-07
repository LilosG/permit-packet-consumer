"""Verify 2D CAD Site Plan Studio overlays, impervious coverage, and AIA CAD layers in consumer app."""
from __future__ import annotations

import io
import zipfile

import ezdxf
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app import app
from permit_packets.core.cad import collect_cad
from permit_packets.core.job_inputs import property_plan
from permit_packets.job_types import REGISTRY
from permit_packets.job_types.ev_charger.schema import EvChargerRequest

client = TestClient(app)


def _payload() -> dict:
    return {
        "customer": "Jordan Taylor",
        "address": "1950 E 20th St, Chico, CA 95928",
        "city": "Chico",
        "state": "CA",
        "contractor": "North Valley Electric",
        "license_number": "112233",
        "service_amps": 200,
        "charger_amps": 48,
        "open_breaker_spaces": 2,
        "run_ft": 45,
        "location": "attached_garage",
        "home": {
            "square_feet": 2400,
            "small_appliance_circuits": 2,
            "laundry_circuits": 1,
            "range_va": 12000,
            "dryer_va": 5000,
            "water_heater_va": 4500,
            "cooling_va": 7200,
        },
        "plan": {
            "scale_ft_per_in": 20,
            "markers": {"panel": [250.0, 500.0], "charger": [700.0, 500.0]},
            "route": [[450.0, 500.0]],
            "lot": [[100.0, 100.0], [900.0, 100.0], [900.0, 900.0], [100.0, 900.0]],
            "buildings": [[[200.0, 350.0], [500.0, 350.0], [500.0, 650.0], [200.0, 650.0]]],
            "primary_building": 0,
            "parcel_number": "002-140-019",
            "credits": ["Imagery © Mapbox"],
            "overlays": [
                {
                    "kind": "setback",
                    "label": "SETBACK",
                    "points": [[150.0, 150.0], [850.0, 150.0], [850.0, 850.0], [150.0, 850.0]],
                    "closed": True,
                },
                {
                    "kind": "proposed_structure",
                    "label": "CARPORT",
                    "points": [[520.0, 400.0], [720.0, 400.0], [720.0, 600.0], [520.0, 600.0]],
                    "closed": True,
                    "impervious": True,
                },
                {
                    "kind": "paving",
                    "label": "DRIVEWAY",
                    "points": [[150.0, 180.0], [820.0, 180.0], [820.0, 300.0], [150.0, 300.0]],
                    "closed": True,
                    "impervious": True,
                },
                {
                    "kind": "parking",
                    "label": "STALLS",
                    "points": [[550.0, 680.0], [800.0, 680.0], [800.0, 820.0], [550.0, 820.0]],
                    "closed": True,
                    "impervious": True,
                },
            ],
            "dimensions": [
                {"start": [720.0, 500.0], "end": [900.0, 500.0], "label": "25' SETBACK"}
            ],
            "annotations": [
                {"point": [620.0, 340.0], "text": "CONDUIT TRENCH"}
            ],
        },
    }


def test_consumer_site_plan_overlays_pdf_and_aia_dxf() -> None:
    raw = _payload()

    pdf_res = client.post("/api/jobs/ev-charger/pdf", json=raw)
    assert pdf_res.status_code == 200, pdf_res.text[:500]
    reader = PdfReader(io.BytesIO(pdf_res.content))
    all_text = "\n".join((p.extract_text() or "") for p in reader.pages)
    assert "Proposed structures:" in all_text
    assert "Total impervious coverage:" in all_text

    req = EvChargerRequest.model_validate(raw)
    pp = property_plan(req, ("panel", "charger"))
    assert pp is not None
    assert pp.proposed_structure_area_sqft > 0
    assert pp.proposed_paving_area_sqft > 0
    assert pp.impervious_coverage_pct is not None

    with collect_cad():
        result = REGISTRY["ev_charger"].build_response(req)
    assert result.cad_zip is not None
    with zipfile.ZipFile(io.BytesIO(result.cad_zip)) as zf:
        site_dxf_name = next(n for n in zf.namelist() if n.endswith("site-plan.dxf"))
        doc = ezdxf.read(io.StringIO(zf.read(site_dxf_name).decode("utf-8")))
    layers = {e.dxf.layer for e in doc.modelspace()}
    for expected in ("C-PROP-LINE", "C-PROP-SETB", "A-BLDG-PROP", "C-PVMT-PROP", "C-PKNG-STRP", "C-ANNO-DIMS", "C-ANNO-TEXT"):
        assert expected in layers, f"Missing AIA CAD layer {expected} in {layers}"
