"""Real content dates: a page's date changes only when the text inside its <main> changes.

permit_packets/content_dates.json maps path -> {sha256, date}. Refresh it with
.venv/bin/python tools/update_content_dates.py after changing any page's content.
"""
from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
from pathlib import Path

from permit_packets import seo

DATA_FILE = Path(__file__).with_name("content_dates.json")

_MAIN = re.compile(r"<main\b[^>]*>.*?</main>", re.S | re.I)
_BYLINE = re.compile(r"<p\s+class=\"byline\"[^>]*>.*?</p>", re.S | re.I)
_SCRIPT_STYLE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.S | re.I)
_TAGS = re.compile(r"<[^>]+>")
_DOLLARS = re.compile(r"\$\d[\d,]*(?:\.\d+)?")
_cache: dict | None = None


def fingerprint(page_html: str) -> str:
    match = _MAIN.search(page_html)
    text = match.group(0) if match else ""
    text = _BYLINE.sub("", text)
    text = _SCRIPT_STYLE.sub("", text)
    text = html.unescape(_TAGS.sub(" ", text))
    text = _DOLLARS.sub("$X", re.sub(r"\s+", " ", text).strip())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load() -> dict:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            _cache = {}
    return _cache


def date_for(path: str, fallback: str) -> str:
    entry = load().get(seo.canonical_path(path))
    return entry["date"] if entry else fallback


def display_date(iso: str) -> str:
    return datetime.date.fromisoformat(iso).strftime("%B %-d, %Y")
