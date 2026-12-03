"""Zero-defect city factory tests: semantic deduplication, URL hygiene, and deterministic scaffolding."""
from __future__ import annotations

import ast
import httpx

from permit_packets.jurisdictions import KNOWN, Requirement
from permit_packets.jurisdictions.audit import (
    audit_jurisdiction_structure,
    deduplicate_requirements,
    extract_form_codes,
    is_duplicate_requirement,
)
from tools import add_city


def test_form_code_and_semantic_deduplication_catches_paraphrased_forms():
    assert extract_form_codes("Completed Circuit Card (DS-1779A) on site") == frozenset({"ds1779a"})
    assert extract_form_codes("Load calculations included on Circuit Card DS1779A") == frozenset({"ds1779a"})
    assert is_duplicate_requirement(
        "Completed City of San Diego Circuit Card DS-1779A on site for inspection",
        "Completed Circuit Card (DS-1779A) with load calculations provided on site for inspection",
    )
    assert is_duplicate_requirement(
        "Owner-Builder Verification form DS-3042 if owner performs work",
        "Owner-Builder Verification Form (DS-3042) uploaded if property owner pulls the permit",
    )
    # Distinct NEC items must NOT collide
    assert not is_duplicate_requirement(
        "Surge protective device, Type 1 or 2 (NEC 230.67)",
        "Outdoor emergency disconnect (NEC 230.85)",
    )

    deduped = deduplicate_requirements([
        Requirement("Completed Circuit Card (DS-1779A) on site for inspection", "load"),
        Requirement("Completed City of San Diego Circuit Card DS-1779A on site for inspection", "panel_schedule"),
        Requirement("Permit application", "application"),
    ])
    assert len(deduped) == 2


def test_san_diego_and_chico_pass_strict_structural_audit():
    for key in ("san-diego-ca", "chico-ca"):
        city = next(j for j in KNOWN.values() if j.key == key)
        audit = audit_jurisdiction_structure(city, require_verified=True)
        assert audit.ok, f"{key} failed structural audit: {audit}"


def test_add_city_scaffolder_resolves_geometry_and_renders_valid_6_job_module():
    def serve(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "features": [{
                "attributes": {"BASENAME": "Bakersfield", "CENTLAT": "+35.3733", "CENTLON": "-119.0187"},
                "geometry": {"rings": [[[-119.15, 35.28], [-118.88, 35.28], [-118.88, 35.46], [-119.15, 35.46], [-119.15, 35.28]]]},
            }],
        })

    client = httpx.Client(transport=httpx.MockTransport(serve))
    bbox, center = add_city.resolve_census_geometry("Bakersfield", "CA", client=client)
    assert bbox == (-119.15, 35.28, -118.88, 35.46)
    assert center == (-119.0187, 35.3733)

    code = add_city.render_city_module("Bakersfield", "CA", bbox, center)
    ast.parse(code)
    ns = {}
    exec(compile(code, "bakersfield_ca.py", "exec"), ns)
    j = ns["BAKERSFIELD"]
    assert j.key == "bakersfield-ca"
    assert j.code_name == "CEC"
    assert len(j.checklists) == 6
    assert audit_jurisdiction_structure(j).duplicates == ()
