"""Code sections whose number changed between NEC editions, cited the way the city's adopted edition numbers them.

Where the edition is unknown, or its numbering for a rule isn't listed here, the citation falls back to the section
heading that every edition shares, which is never wrong.
"""
from __future__ import annotations

import re

_EDITION = re.compile(r"(\d{4}) NEC")

# rule: ({edition year: section}, the heading every edition shares)
_SECTIONS: dict[str, tuple[dict[int, str], str]] = {
    # The 120% busbar rule (opposite-end connection).
    "busbar_120": ({2017: "705.12(B)(2)(3)(b)", 2020: "705.12(B)(3)(2)", 2023: "705.12(B)(2)"}, "705.12(B)"),
    # Optional standby capacity where the load is connected automatically.
    "standby_automatic": ({2017: "702.4(B)(2)", 2020: "702.4(B)(2)", 2023: "702.4(A)(2)"}, "702.4"),
}


def nec_year(jurisdiction) -> int | None:
    """The NEC edition the city enforces, as a year: '2025 CEC (2023 NEC)' and '2023 NEC' are both 2023."""
    match = _EDITION.search(getattr(jurisdiction, "nec_edition", "") or "")
    return int(match.group(1)) if match else None


def load_article(jurisdiction) -> str:
    """The load calculation article: 220, moved to Article 120 in the 2026 NEC with the same section numbers."""
    return "120" if (nec_year(jurisdiction) or 0) >= 2026 else "220"


def section(jurisdiction, rule: str) -> str:
    """The rule's section number in the city's edition, or the shared heading when that isn't known."""
    by_year, shared = _SECTIONS[rule]
    return by_year.get(nec_year(jurisdiction), shared)
