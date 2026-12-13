"""The one place prices live: tier prices, the launch offer, credit packs and the bonus-credit window.

Everything else (templates, copy, JSON-LD, emails, JS) reads from here. Copy strings in the .py content files use
the tokens {price:TIER}, {regular:TIER} and {launch_end}; `resolve()` replaces them (pages.render and pages.fill
call it). Every function takes an optional `now` so tests can pin the date; without it the clock below is used.
"""
from __future__ import annotations

import datetime
import re
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Los_Angeles")

TIER_KEYS = ("load_calc", "instant_packet", "city_checked_24h")
REGULAR = {"load_calc": 39, "instant_packet": 89, "city_checked_24h": 149}
LAUNCH = {"load_calc": 29, "instant_packet": 59, "city_checked_24h": 109}
LAUNCH_ENDS = datetime.datetime(2026, 12, 31, 23, 59, 59, tzinfo=TZ)

PACKS = {"pack_5": 5, "pack_10": 10, "pack_25": 25}  # credits
PACK_REGULAR = {"pack_5": 275, "pack_10": 449, "pack_25": 875}
PACK_LAUNCH = {"pack_5": 175, "pack_10": 299, "pack_25": 625}

# The one-time Starter Pack (limit 1 per email). Kept out of PACKS: it isn't a repeat-purchase pack and gets no bonus.
STARTER_PACK = "pack_starter"
STARTER_CREDITS = 3
STARTER_REGULAR = 179
STARTER_LAUNCH = 89
UNLIMITED_PACK = "pack_unlimited_1y"
UNLIMITED_CREDITS = 9999
ALL_PACKS = (*PACKS, STARTER_PACK, UNLIMITED_PACK)  # every pack that can be bought

BONUS_START = datetime.datetime(2026, 11, 27, 0, 0, 0, tzinfo=TZ)
BONUS_END = datetime.datetime(2026, 12, 1, 23, 59, 59, tzinfo=TZ)
BONUS_CREDITS = {"pack_5": 6, "pack_10": 13, "pack_25": 33}

# Legacy ?tier= URL values (the old prices, and the new regular city-checked price) and their tiers.
TIER_ALIASES = {"39": "load_calc", "89": "instant_packet", "169": "city_checked_24h", "149": "city_checked_24h"}

# Display names. Internal keys never change.
TIER_NAMES = {
    "load_calc": "Panel Capacity Report",
    "instant_packet": "Instant Permit Packet",
    "city_checked_24h": "24-Hour City-Checked Packet",
}
PANEL_REPORT_DESCRIPTION = (
    "A submittal-ready NEC 220 load calculation and panel schedule for your address, so you know your panel's "
    "capacity before you get quotes.")


def _clock() -> datetime.datetime:
    return datetime.datetime.now(TZ)


def _at(now: datetime.datetime | None) -> datetime.datetime:
    """`now` as an aware Los Angeles time (a naive value is taken to be Los Angeles time already)."""
    if now is None:
        return _clock()
    return now.replace(tzinfo=TZ) if now.tzinfo is None else now.astimezone(TZ)


UNLIMITED_REGULAR = 499
UNLIMITED_INTRO = 399
UNLIMITED_INTRO_ENDS = datetime.datetime(2026, 12, 12, 19, 0, 0, tzinfo=TZ)
UNLIMITED_DEADLINE_LABEL = "Sat, Dec 12 at 7 PM PT"


def unlimited_intro_active(now: datetime.datetime | None = None) -> bool:
    return _at(now) <= UNLIMITED_INTRO_ENDS


def unlimited_price(now: datetime.datetime | None = None) -> int:
    return UNLIMITED_INTRO if unlimited_intro_active(now) else UNLIMITED_REGULAR


def launch_active(now: datetime.datetime | None = None) -> bool:
    return _at(now) <= LAUNCH_ENDS


def bonus_active(now: datetime.datetime | None = None) -> bool:
    return BONUS_START <= _at(now) <= BONUS_END


def regular_price(key: str, now: datetime.datetime | None = None) -> int:
    return REGULAR[key]


def on_sale(key: str, now: datetime.datetime | None = None) -> bool:
    return launch_active(now) and (key in LAUNCH or key in ALL_PACKS)


def price(key: str, now: datetime.datetime | None = None) -> int:
    """What a tier costs right now: the launch price while the offer runs, else the regular price."""
    return LAUNCH[key] if on_sale(key, now) else REGULAR[key]


def pack_price(key: str, now: datetime.datetime | None = None) -> int:
    if key == UNLIMITED_PACK:
        return unlimited_price(now)
    if not launch_active(now):
        return pack_regular_price(key)
    return STARTER_LAUNCH if key == STARTER_PACK else PACK_LAUNCH[key]


def pack_regular_price(key: str, now: datetime.datetime | None = None) -> int:
    if key == UNLIMITED_PACK:
        return UNLIMITED_REGULAR
    return STARTER_REGULAR if key == STARTER_PACK else PACK_REGULAR[key]


def pack_credits(key: str, now: datetime.datetime | None = None) -> int:
    """Credits in a pack: the bonus count during the Black Friday-Cyber Monday window, else the base count."""
    if key == UNLIMITED_PACK:
        return UNLIMITED_CREDITS
    if key == STARTER_PACK:
        return STARTER_CREDITS
    return BONUS_CREDITS[key] if bonus_active(now) else PACKS[key]


def per_credit(key: str, now: datetime.datetime | None = None) -> float:
    return round(pack_price(key, now) / pack_credits(key, now), 2)


def pack_savings_vs_single(key: str, now: datetime.datetime | None = None) -> tuple[int, int]:
    """(dollars saved, rounded percent saved) vs buying the same number of single Instant Permit Packets."""
    single_total = price("instant_packet", now) * pack_credits(key, now)
    saved = max(0, single_total - pack_price(key, now))
    pct = round(saved * 100 / single_total) if single_total else 0
    return saved, pct


def launch_end_label() -> str:
    return "Dec 31 (11:59 PM PT)"


def launch_end_exact() -> str:
    return "Dec 31, 2026 at 11:59 PM PT"


def money(amount: int) -> str:
    return f"${amount:,}"


def prices_json(now: datetime.datetime | None = None) -> dict:
    """The small object the server renders for JS and static pages (window.PP_PRICES)."""
    on = launch_active(now)
    return {"onSale": on, "launchEnd": launch_end_label(), "tiers": {
        key: {"price": price(key, now), "regular": REGULAR[key], "name": TIER_NAMES[key]} for key in TIER_KEYS}}


_TOKEN = re.compile(r"\{(price|regular):(load_calc|instant_packet|city_checked_24h)\}|\{launch_end\}")


def resolve(text: str, now: datetime.datetime | None = None) -> str:
    """Replace {price:TIER}, {regular:TIER} and {launch_end} with the current numbers."""
    def sub(match: re.Match) -> str:
        if match.group(1) == "price":
            return money(price(match.group(2), now))
        if match.group(1) == "regular":
            return money(REGULAR[match.group(2)])
        return launch_end_label()
    return _TOKEN.sub(sub, text) if "{" in text else text
