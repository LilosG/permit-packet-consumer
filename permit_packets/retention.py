"""How long stored files are kept: the one place retention lives.

Every stored file sits under the prefix of one retention class, and the bucket deletes it once it is older than
that class's days. The bucket's lifecycle rules are built from CLASSES by `lifecycle_rules()`, so changing a
number here and re-applying the rules (tools/apply_storage_rules.py) is the whole change. Nothing ever rebuilds an
expired packet from its saved inputs: a rebuild could differ from the packet the city saw.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

DAY_SECONDS = 86_400
EXPIRY_NOTICE_DAYS = 14  # the buyer is emailed this many days before a stored packet is deleted


@dataclass(frozen=True)
class RetentionClass:
    key: str
    prefix: str  # always ends in "/", and no prefix starts with another
    days: int
    label: str


UPLOADS = RetentionClass("uploads", "uploads/", 7, "Unpaid uploads and drafts")
# Site photos attached to an order, kept until the order is paid and its packet (with the photos printed in it)
# is stored. An order paid after this has lost its photos; the order page says so instead of building without them.
ORDER_PHOTOS = RetentionClass("order_photos", "order-photos/", 90, "Site photos on an order awaiting payment")
PACKETS = RetentionClass("packets", "packets/r12/", 365, "Paid packets: Panel Capacity Report, Instant, City-Checked")
PRO_PACKETS = RetentionClass("pro_packets", "packets/r24/", 730, "Packets paid with contractor credits")

CLASSES: tuple[RetentionClass, ...] = (UPLOADS, ORDER_PHOTOS, PACKETS, PRO_PACKETS)
BY_KEY = {retention.key: retention for retention in CLASSES}

# Unfinished multipart uploads (a large file cut off part way) are cleared after a day in every class.
ABORT_MULTIPART_DAYS = 1


def for_order(order: Mapping[str, Any]) -> RetentionClass:
    """The class a paid order's packet files are stored under: credit orders are contractors and keep theirs longer."""
    return PRO_PACKETS if order.get("source") == "credit" else PACKETS


def lifecycle_rules() -> list[dict[str, Any]]:
    """The bucket's lifecycle rules, in the shape the Cloudflare R2 lifecycle API takes."""
    return [
        {
            "id": f"expire-{retention.key}-after-{retention.days}d",
            "enabled": True,
            "conditions": {"prefix": retention.prefix},
            "deleteObjectsTransition": {"condition": {"type": "Age", "maxAge": retention.days * DAY_SECONDS}},
            "abortMultipartUploadsTransition": {"condition": {"type": "Age", "maxAge": ABORT_MULTIPART_DAYS * DAY_SECONDS}},
        }
        for retention in CLASSES
    ]
