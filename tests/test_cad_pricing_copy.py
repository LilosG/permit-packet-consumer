"""Pricing, comparison table, pro credits, and checkout copy reflect site photos and AutoCAD (.dwg + .dxf) inclusions."""
from __future__ import annotations

import html as htmllib

from fastapi.testclient import TestClient

from app import app

client = TestClient(app)


def _page(path: str) -> str:
    resp = client.get(path)
    assert resp.status_code == 200
    return htmllib.unescape(resp.text)


def test_home_pricing_and_checkout_show_photos_and_autocad_inclusions():
    for path in ("/", "/pricing/", "/start/", "/pro-credits/"):
        text = _page(path)
        assert "Site photos" in text or "site photos" in text, path
        assert "AutoCAD files (.dwg + .dxf)" in text, path


def test_pricing_comparison_table_maps_photos_and_cad_to_the_right_tiers():
    table = _page("/pricing/")
    assert '<tr><th scope="row">Site photos included</th><td>Yes</td><td>Yes</td><td>Yes</td></tr>' in table
    assert '<tr><th scope="row">AutoCAD files (.dwg + .dxf)</th><td>No</td><td>Yes</td><td>Yes</td></tr>' in table
