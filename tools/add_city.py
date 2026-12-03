#!/usr/bin/env python3
"""Deterministic city scaffolder: add one or more cities with 6-job templates and Census geometry.

Usage:
    .venv/bin/python tools/add_city.py "Bakersfield, CA"
    .venv/bin/python tools/add_city.py "Bakersfield, CA" "Santa Barbara, CA" --dry-run
    .venv/bin/python tools/add_city.py --file target_cities.txt
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from permit_packets.jurisdictions import KNOWN  # noqa: E402
from permit_packets.jurisdictions.states import STATE_BASE, state_base  # noqa: E402

MODULES_DIR = ROOT / "permit_packets" / "jurisdictions"
INIT_FILE = MODULES_DIR / "__init__.py"
TIGER_PLACES_URL = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/MapServer/4/query"

STATE_FIPS: dict[str, str] = {
    "AL": "01", "AK": "02", "AZ": "04", "AR": "05", "CA": "06", "CO": "08", "CT": "09",
    "DE": "10", "DC": "11", "FL": "12", "GA": "13", "HI": "15", "ID": "16", "IL": "17",
    "IN": "18", "IA": "19", "KS": "20", "KY": "21", "LA": "22", "ME": "23", "MD": "24",
    "MA": "25", "MI": "26", "MN": "27", "MS": "28", "MO": "29", "MT": "30", "NE": "31",
    "NV": "32", "NH": "33", "NJ": "34", "NM": "35", "NY": "36", "NC": "37", "ND": "38",
    "OH": "39", "OK": "40", "OR": "41", "PA": "42", "RI": "44", "SC": "45", "SD": "46",
    "TN": "47", "TX": "48", "UT": "49", "VT": "50", "VA": "51", "WA": "53", "WV": "54",
    "WI": "55", "WY": "56",
}


def slugify_city(name: str, state: str) -> tuple[str, str, str]:
    """Return (jurisdiction_key, module_stem, CONST_NAME)."""
    clean = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    st = state.strip().lower()
    key = f"{clean}-{st}"
    mod = key.replace("-", "_")
    const = clean.replace("-", "_").upper()
    return key, mod, const


def parse_city_spec(spec: str) -> tuple[str, str]:
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 2 or not parts[0] or parts[1].upper() not in STATE_BASE:
        raise ValueError(f"Expected 'City, ST' with a valid US state code, got: {spec!r}")
    return parts[0], parts[1].upper()


def resolve_census_geometry(
    city: str,
    state: str,
    client: httpx.Client | None = None,
) -> tuple[tuple[float, float, float, float], tuple[float, float]]:
    """Query US Census TIGERweb Incorporated Places for exact municipal (bbox, center)."""
    st_fips = STATE_FIPS[state]
    safe_city = city.replace("'", "''")
    close = client is None
    http = client or httpx.Client(timeout=20, follow_redirects=True)
    try:
        resp = http.get(
            TIGER_PLACES_URL,
            params={
                "where": f"STATE='{st_fips}' AND UPPER(BASENAME)='{safe_city.upper()}'",
                "outFields": "BASENAME,CENTLAT,CENTLON",
                "returnGeometry": "true",
                "outSR": "4326",
                "f": "json",
            },
        )
        resp.raise_for_status()
        feats = resp.json().get("features") or []
    finally:
        if close:
            http.close()

    if not feats:
        raise LookupError(f"Census TIGERweb found no incorporated place for {city}, {state}")

    feat = feats[0]
    rings = (feat.get("geometry") or {}).get("rings") or []
    pts = [pt for ring in rings for pt in ring]
    if not pts:
        raise LookupError(f"Census TIGERweb returned empty geometry for {city}, {state}")

    west = round(min(p[0] for p in pts), 4)
    south = round(min(p[1] for p in pts), 4)
    east = round(max(p[0] for p in pts), 4)
    north = round(max(p[1] for p in pts), 4)
    attrs = feat.get("attributes") or {}
    c_lon = round(float(attrs.get("CENTLON") or (west + east) / 2), 4)
    c_lat = round(float(attrs.get("CENTLAT") or (south + north) / 2), 4)
    return (west, south, east, north), (c_lon, c_lat)


def render_city_module(
    city: str,
    state: str,
    bbox: tuple[float, float, float, float],
    center: tuple[float, float],
) -> str:
    """Render a clean, 6-job starter Jurisdiction module inheriting verified StateBase defaults."""
    key, _, const = slugify_city(city, state)
    sb = state_base(state)
    code_name = sb.code_name if sb else "NEC"
    nec_edition = sb.nec_edition if (sb and sb.adoption_scope == "statewide") else ""
    code_note = sb.code_note if sb else f"Confirm the adopted electrical code edition with {city}."
    source_url = sb.source_url if sb else ""

    return f'''"""{city}, {state}: starter jurisdiction module scaffolded by tools/add_city.py.

Run `tools/research.py --cities {key} --import` to populate verified municipal rules,
filing portal, and local checklist requirements from official .gov sources.
"""
from __future__ import annotations

from permit_packets.jurisdictions import Jurisdiction
from permit_packets.jurisdictions.general import GENERAL_CHECKLISTS

CODE_NOTE = {code_note!r}

{const} = Jurisdiction(
    key={key!r},
    name={city!r},
    state={state!r},
    known=True,
    bbox={bbox!r},
    center={center!r},
    code_name={code_name!r},
    nec_edition={nec_edition!r},
    code_note=CODE_NOTE,
    department=f"{city} Building Department",
    sources=({source_url!r},) if {bool(source_url)!r} else (),
    checklists=dict(GENERAL_CHECKLISTS),
)
'''


def register_in_init(mod_stem: str, const_name: str, init_path: Path = INIT_FILE) -> None:
    """Idempotently import and register a new city constant in jurisdictions/__init__.py."""
    src = init_path.read_text(encoding="utf-8")
    imp_line = f"from permit_packets.jurisdictions.{mod_stem} import {const_name}  # noqa: E402"
    if imp_line not in src:
        marker = "\nKNOWN = {"
        assert marker in src, "KNOWN registration block not found in jurisdictions/__init__.py"
        src = src.replace(marker, f"\n{imp_line}\n{marker}", 1)

    if f" {const_name}," not in src and f"({const_name}," not in src and f" {const_name})" not in src:
        src = re.sub(
            r"(KNOWN = \{\(j\.name\.lower\(\), j\.state\): j for j in \()([^)]+)(\)\})",
            lambda m: f"{m.group(1)}{m.group(2)}, {const_name}{m.group(3)}",
            src,
            count=1,
        )
    ast.parse(src)
    init_path.write_text(src, encoding="utf-8")


def scaffold_city(
    spec: str,
    *,
    dry_run: bool = False,
    client: httpx.Client | None = None,
) -> Path:
    city, state = parse_city_spec(spec)
    key, mod_stem, const_name = slugify_city(city, state)
    if (city.lower(), state) in KNOWN:
        raise FileExistsError(f"{city}, {state} ({key}) is already registered in KNOWN")

    bbox, center = resolve_census_geometry(city, state, client=client)
    code = render_city_module(city, state, bbox, center)
    ast.parse(code)

    target = MODULES_DIR / f"{mod_stem}.py"
    if dry_run:
        print(f"[dry-run] Would write {target} (bbox={bbox}, center={center}) and register {const_name}")
        return target

    target.write_text(code, encoding="utf-8")
    register_in_init(mod_stem, const_name)
    print(f"Scaffolded {city}, {state} -> {target.relative_to(ROOT)} (bbox={bbox}, center={center})")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cities", nargs="*", help='City specs, e.g. "Bakersfield, CA"')
    parser.add_argument("--file", type=Path, help="Optional newline-delimited file of 'City, ST' entries")
    parser.add_argument("--dry-run", action="store_true", help="Resolve geometry and validate without writing files")
    args = parser.parse_args()

    specs = list(args.cities)
    if args.file:
        specs.extend(
            line.strip() for line in args.file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
    if not specs:
        parser.error("Provide at least one 'City, ST' argument or --file")

    for spec in specs:
        scaffold_city(spec, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
