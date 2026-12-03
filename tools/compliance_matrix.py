#!/usr/bin/env python3
"""Audit all registered cities and grade them into compliance tiers (Layer 3 operator dashboard).

Usage:
    .venv/bin/python tools/compliance_matrix.py
    .venv/bin/python tools/compliance_matrix.py --next-batch 5
    .venv/bin/python tools/compliance_matrix.py --tier 1
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from permit_packets.jurisdictions import KNOWN, Jurisdiction  # noqa: E402
from permit_packets.jurisdictions.audit import audit_jurisdiction_structure  # noqa: E402
from permit_packets.jurisdictions.states import state_base  # noqa: E402

MODULES_DIR = ROOT / "permit_packets" / "jurisdictions"
VERIFIED_DIR = ROOT / "evidence" / "verified"
CORE_JOBS = ("ev_charger", "service_upgrade", "subpanel", "appliance_circuit", "generator", "solar_storage")
TOTAL_CORE_FACTS = 2 + len(CORE_JOBS) * 2


@dataclass(frozen=True)
class CityAudit:
    key: str
    city: str
    state: str
    tier: int  # 3=Full Verified, 2=Rules Verified, 1=Thin Stub
    is_stub: bool
    has_state_base: bool
    owner_verified: bool
    last_verified: str
    verified_facts: int
    checklist_jobs: int
    duplicate_items: int
    insecure_urls: int
    missing_gaps: tuple[str, ...]


def _verified_fact_summary(key: str) -> tuple[int, tuple[str, ...]]:
    path = VERIFIED_DIR / f"{key}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def ok(block) -> bool:
        return isinstance(block, dict) and bool(block.get("ok"))

    def known(block) -> bool:
        return ok(block) and block.get("value") not in (None, "", "unknown")

    missing: list[str] = []
    who = data.get("who_may_file")
    if not (ok(who) and isinstance(who.get("owner_may_file"), bool)):
        missing.append("who_may_file")
    if not ok(data.get("code_edition")):
        missing.append("code_edition")
    jobs = data.get("jobs") or {}
    for job in CORE_JOBS:
        block = jobs.get(job) or {}
        if not known(block.get("permit_required")):
            missing.append(f"{job}.permit_required")
        if not known(block.get("plans_required_single_family")):
            missing.append(f"{job}.plans_required")
    return TOTAL_CORE_FACTS - len(missing), tuple(missing)


def _is_stub_module(j: Jurisdiction) -> bool:
    mod_file = MODULES_DIR / f"{j.key.replace('-', '_')}.py"
    if not mod_file.exists():
        return True
    return mod_file.stat().st_size < 3000


def audit_city(j: Jurisdiction) -> CityAudit:
    is_stub = _is_stub_module(j)
    verified_facts, missing = _verified_fact_summary(j.key)
    owner_verified = isinstance(j.owner_may_file, bool)
    has_sb = state_base(j.state) is not None

    if not is_stub and bool(j.last_verified) and owner_verified and verified_facts >= 8:
        tier = 3
    elif not is_stub and (bool(j.last_verified) or verified_facts >= 4):
        tier = 2
    else:
        tier = 1

    struct = audit_jurisdiction_structure(j)
    return CityAudit(
        key=j.key, city=j.name, state=j.state, tier=tier, is_stub=is_stub,
        has_state_base=has_sb, owner_verified=owner_verified,
        last_verified=j.last_verified or "-", verified_facts=verified_facts,
        checklist_jobs=len(j.checklists),
        duplicate_items=len(struct.duplicates),
        insecure_urls=len(struct.insecure_urls),
        missing_gaps=missing,
    )


def audit_all() -> list[CityAudit]:
    seen: dict[str, Jurisdiction] = {j.key: j for j in KNOWN.values()}
    return sorted((audit_city(j) for j in seen.values()), key=lambda a: (a.tier, not a.is_stub, a.verified_facts, a.key))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tier", type=int, choices=(1, 2, 3), help="filter output to one tier")
    parser.add_argument("--next-batch", type=int, default=0, help="print comma-separated next N cities to upgrade")
    args = parser.parse_args()

    audits = audit_all()
    if args.next_batch > 0:
        candidates = [a for a in audits if a.tier < 3]
        batch = candidates[: args.next_batch]
        print(",".join(a.key for a in batch))
        return

    counts = {t: sum(1 for a in audits if a.tier == t) for t in (3, 2, 1)}
    print(f"Compliance Matrix: {len(audits)} registered cities | "
          f"Tier 3 (Full Verified): {counts[3]} | "
          f"Tier 2 (Rules Verified): {counts[2]} | "
          f"Tier 1 (Thin Stub): {counts[1]}")
    print("-" * 104)
    print(f"{'TIER':<6} {'KEY':<22} {'STATE':<6} {'STUB':<5} {'OWNER':<6} {'VERIFIED':<11} {'FACTS':<8} {'JOBS':<5} {'DUPS':<5} {'TOP GAPS'}")
    print("-" * 104)
    for a in audits:
        if args.tier and a.tier != args.tier:
            continue
        gaps_preview = ", ".join(a.missing_gaps[:3]) + (" ..." if len(a.missing_gaps) > 3 else "")
        print(
            f"T{a.tier:<5} {a.key:<22} {a.state:<6} {'yes' if a.is_stub else 'no':<5} "
            f"{'yes' if a.owner_verified else 'no':<6} {a.last_verified:<11} "
            f"{a.verified_facts:>2}/{TOTAL_CORE_FACTS:<5} {a.checklist_jobs:<5} {a.duplicate_items:<5} {gaps_preview or 'complete'}"
        )


if __name__ == "__main__":
    main()
