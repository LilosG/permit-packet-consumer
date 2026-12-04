"""Nationwide parcel fallback tests: free county GIS first, Regrid v2 fallback when REGRID_TOKEN is set."""
from __future__ import annotations

import httpx

from permit_packets.core import property_lookup as pl


def _regrid_geojson(apn: str = "123-456-78", saddno: str = "1600", multi: bool = False) -> dict:
    ring = [[-97.7435, 30.2670], [-97.7430, 30.2670], [-97.7430, 30.2674], [-97.7435, 30.2674], [-97.7435, 30.2670]]
    geom = {"type": "MultiPolygon", "coordinates": [[ring]]} if multi else {"type": "Polygon", "coordinates": [ring]}
    return {
        "parcels": {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "fields": {
                        "parcelnumb": apn,
                        "saddno": saddno,
                        "owner": "SHOULD NEVER BE READ",
                    }
                },
            }],
        }
    }


def test_unmapped_county_uses_regrid_fallback_when_token_is_set(monkeypatch):
    monkeypatch.setenv("REGRID_TOKEN", "regrid-test-token")
    seen_hosts = []

    def serve(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        if request.url.host == "app.regrid.com":
            assert request.url.params["token"] == "regrid-test-token"
            return httpx.Response(200, json=_regrid_geojson("020604-0102", "1600"))
        return httpx.Response(200, json={"features": []})

    client = httpx.Client(transport=httpx.MockTransport(serve))
    parcel = pl.parcel_at(client, "48453", (30.2672, -97.7432))  # Travis County (Austin), not in COUNTIES
    assert parcel is not None
    assert parcel.number == "020604-0102"
    assert parcel.house_number == "1600"
    assert parcel.credit == pl.REGRID_CREDIT
    assert len(parcel.outline) == 4
    assert seen_hosts == ["app.regrid.com"]


def test_unmapped_county_makes_no_regrid_calls_without_token(monkeypatch):
    monkeypatch.delenv("REGRID_TOKEN", raising=False)
    called = []

    def serve(request: httpx.Request) -> httpx.Response:
        called.append(request.url.host)
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(serve))
    assert pl.parcel_at(client, "48453", (30.2672, -97.7432)) is None
    assert called == []


def test_free_county_layer_takes_priority_over_regrid(monkeypatch):
    monkeypatch.setenv("REGRID_TOKEN", "regrid-test-token")
    seen_hosts = []

    def serve(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        return httpx.Response(200, json={
            "features": [{
                "attributes": {"APN": "003-022-002-000", "SITUS": "1665 ESPLANADE"},
                "geometry": {"rings": [[[-121.85, 39.74], [-121.849, 39.74], [-121.849, 39.741], [-121.85, 39.741], [-121.85, 39.74]]]},
            }]
        })

    client = httpx.Client(transport=httpx.MockTransport(serve))
    parcel = pl.parcel_at(client, "06007", (39.7405, -121.8495))  # Butte County is in COUNTIES
    assert parcel is not None
    assert parcel.number == "003-022-002-000"
    assert "Butte County GIS" in parcel.credit
    assert "app.regrid.com" not in seen_hosts


def test_regrid_multipolygon_and_http_error_handling(monkeypatch):
    monkeypatch.setenv("REGRID_TOKEN", "regrid-test-token")
    ok_client = httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json=_regrid_geojson("MP-99", "42", multi=True))
    ))
    parcel = pl.parcel_at(ok_client, "06029", (35.37, -119.01))
    assert parcel is not None and parcel.number == "MP-99" and len(parcel.outline) == 4

    err_client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401)))
    assert pl.parcel_at(err_client, "06029", (35.37, -119.01)) is None
