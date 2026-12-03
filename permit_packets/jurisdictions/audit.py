"""Canonical structural validator and semantic deduplicator for Jurisdiction modules.

Shared by pytest, tools/import_evidence.py, tools/compliance_matrix.py, and tools/add_city.py
so every city—whether #54 or #500—is held to the exact same zero-defect contract.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from permit_packets.jurisdictions import Jurisdiction, Requirement

CORE_JOBS: tuple[str, ...] = (
    "ev_charger",
    "service_upgrade",
    "subpanel",
    "appliance_circuit",
    "generator",
    "solar_storage",
)

# Matches municipal form codes like DS-1779A, DS-3042, DS1779, Form 71, Form E-12, IB-187
_FORM_CODE_RE = re.compile(
    r"\b(?:(?:[A-Z]{2,4}[- ]?\d{2,5}[A-Z]?)|(?:form\s+[A-Z0-9-]{1,8}))\b",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "if", "in",
    "into", "is", "it", "of", "on", "or", "per", "the", "to", "with", "when",
    "city", "completed", "provided", "required", "available", "site", "job",
})


def extract_form_codes(text: str) -> frozenset[str]:
    """Return canonicalized form identifiers (e.g., 'form DS-3042' or '(DS-3042)' -> 'ds3042')."""
    codes = set()
    for match in _FORM_CODE_RE.finditer(text or ""):
        raw = match.group(0).lower().strip()
        # If "form DS-3042", strip the "form " prefix; keep "form 71" as "form71"
        if raw.startswith("form "):
            rest = raw[5:].strip()
            if re.match(r"^[a-z]{2,4}[- ]?\d", rest):
                raw = rest
        if raw.startswith(("nec", "cec", "ul", "awg", "ibc", "irc", "nfpa")):
            continue
        norm = re.sub(r"[^a-z0-9]", "", raw)
        if len(norm) >= 4:
            codes.add(norm)
    return frozenset(codes)


def content_tokens(text: str) -> frozenset[str]:
    """Normalized informative tokens for semantic similarity comparison."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return frozenset(w for w in words if len(w) > 1 and w not in _STOPWORDS)


def is_duplicate_requirement(candidate: str, existing: str, *, jaccard_threshold: float = 0.65) -> bool:
    """True if two checklist requirement strings describe the same deliverable or form."""
    c_norm = " ".join((candidate or "").lower().split())
    e_norm = " ".join((existing or "").lower().split())
    if not c_norm or not e_norm:
        return False
    if c_norm == e_norm:
        return True

    # 1. Shared municipal form code + overlapping intent (excluding form-code tokens themselves)
    c_forms = extract_form_codes(candidate)
    e_forms = extract_form_codes(existing)
    if c_forms and (c_forms & e_forms):
        c_toks = content_tokens(_FORM_CODE_RE.sub(" ", candidate))
        e_toks = content_tokens(_FORM_CODE_RE.sub(" ", existing))
        if not c_toks or not e_toks:
            return True
        overlap = len(c_toks & e_toks) / min(len(c_toks), len(e_toks))
        if overlap >= 0.50:
            return True

    # 2. High token Jaccard similarity
    c_toks = content_tokens(candidate)
    e_toks = content_tokens(existing)
    if len(c_toks) >= 3 and len(e_toks) >= 3:
        union = c_toks | e_toks
        jaccard = len(c_toks & e_toks) / len(union)
        if jaccard >= jaccard_threshold:
            return True
    return False


def deduplicate_requirements(items: Iterable[Requirement]) -> list[Requirement]:
    """Preserve order while dropping semantically duplicate Requirement entries."""
    kept: list[Requirement] = []
    for req in items:
        if not any(is_duplicate_requirement(req.item, prev.item) for prev in kept):
            kept.append(req)
    return kept


def find_checklist_duplicates(jurisdiction: Jurisdiction) -> list[tuple[str, str, str]]:
    """Return list of (job, first_item, duplicate_item) found in a jurisdiction's checklists."""
    dups: list[tuple[str, str, str]] = []
    for job, checklist in sorted(jurisdiction.checklists.items()):
        seen: list[str] = []
        for req in checklist.items:
            match = next((prev for prev in seen if is_duplicate_requirement(req.item, prev)), None)
            if match is not None:
                dups.append((job, match, req.item))
            else:
                seen.append(req.item)
    return dups


def find_insecure_urls(jurisdiction: Jurisdiction) -> list[str]:
    """Return any non-HTTPS http:// URLs referenced anywhere on the jurisdiction."""
    urls: list[str] = [
        jurisdiction.website,
        jurisdiction.portal_url,
        *jurisdiction.sources,
        *jurisdiction.no_plan_jobs.values(),
    ]
    for checklist in jurisdiction.checklists.values():
        urls.append(checklist.source_url)
        urls.extend(req.source for req in checklist.items)
        urls.extend(note.source for note in checklist.notes)
    return sorted({u for u in urls if u and u.startswith("http://")})


@dataclass(frozen=True)
class StructuralAudit:
    key: str
    duplicates: tuple[tuple[str, str, str], ...]
    insecure_urls: tuple[str, ...]
    missing_core_jobs: tuple[str, ...]
    metadata_issues: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not (self.duplicates or self.insecure_urls or self.missing_core_jobs or self.metadata_issues)


def audit_jurisdiction_structure(jurisdiction: Jurisdiction, *, require_verified: bool = False) -> StructuralAudit:
    """Run all structural & hygiene invariants against a Jurisdiction."""
    dups = tuple(find_checklist_duplicates(jurisdiction))
    insecure = tuple(find_insecure_urls(jurisdiction))
    missing_jobs = tuple(j for j in CORE_JOBS if j not in jurisdiction.checklists)
    meta: list[str] = []

    if jurisdiction.last_verified and not _ISO_DATE_RE.match(jurisdiction.last_verified):
        meta.append(f"invalid last_verified date: {jurisdiction.last_verified!r}")
    if jurisdiction.permit_rules_verified and not _ISO_DATE_RE.match(jurisdiction.permit_rules_verified):
        meta.append(f"invalid permit_rules_verified date: {jurisdiction.permit_rules_verified!r}")

    if require_verified or bool(jurisdiction.last_verified):
        if not jurisdiction.last_verified:
            meta.append("missing last_verified")
        if not isinstance(jurisdiction.owner_may_file, bool):
            meta.append("owner_may_file must be True or False")
        if not (jurisdiction.who_may_pull or "").strip():
            meta.append("missing who_may_pull")
        if not (jurisdiction.portal_url or jurisdiction.website):
            meta.append("missing portal_url/website")

    return StructuralAudit(
        key=jurisdiction.key,
        duplicates=dups,
        insecure_urls=insecure,
        missing_core_jobs=missing_jobs,
        metadata_issues=tuple(meta),
    )
