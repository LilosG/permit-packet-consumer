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


def _row_cells(html: str, row_header: str) -> list[str]:
    import re
    pattern = rf'<tr><th scope="row">{re.escape(row_header)}</th>(.*?)</tr>'
    match = re.search(pattern, html, re.S)
    assert match, f"Row {row_header!r} not found"
    return [re.sub(r"<[^>]+>", "", td).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", match.group(1), re.S)]


def test_pricing_comparison_table_maps_photos_and_cad_to_the_right_tiers():
    table = _page("/pricing/")
    assert 'class="cmp-yes"' in table and 'class="col-featured"' in table
    assert _row_cells(table, "Site photos included") == ["Yes", "Yes", "Yes"]
    assert _row_cells(table, "AutoCAD files (.dwg + .dxf)") == ["No", "Yes", "Yes"]


def test_homepage_dual_audience_switch_and_cad_photo_value_props():
    home = _page("/")
    assert 'data-aud="diy"' in home and 'data-aud="electrician"' in home
    assert "Editable AutoCAD (.DWG + .DXF) & City Photo Sheets Included" in home
    assert "Grab 3 Instant Permit Packets for $" in home
    sample = _page("/sample-packet/")
    assert "Also included when you unlock: AutoCAD (.dwg + .dxf) & Site Photo Sheets" in sample
    llms_full = _page("/llms-full.txt")
    assert "Editable AutoCAD Drawings (.dwg + .dxf)" in llms_full
