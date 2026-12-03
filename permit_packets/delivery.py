"""Paid packets are built once, stored, and every later read comes from that stored copy.

The first time a paid order is touched (the order page right after payment, the reviewer opening a City-Checked
order, or a download), its files are rendered, uploaded to the bucket under the order's retention prefix, and
published by one guarded database update (orders.set_packet_manifest). From then on the order's packet never
changes: code or city-data updates after the sale cannot alter what the buyer bought, and the copy a reviewer
approves is the copy the buyer downloads.

Concurrency needs no locks. Two first touches at once both render and upload, each under its own build id, and
both try to publish; the database lets exactly one win. The loser deletes its uploads and returns the winner's
packet. A failure before publishing leaves nothing behind but uploads the bucket's lifecycle would expire anyway,
and those are deleted on the spot.

Downloads leave the function as short-lived signed links (storage.Storage.download_url), so no file passes
through a function body and Vercel's response limit never applies. When storage is not configured (local runs
and tests), the same renderer's bytes are served directly, so both modes deliver the same files.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from permit_packets import orders, retention, storage

log = logging.getLogger(__name__)

MANIFEST_VERSION = 1
PDF = "pdf"  # the combined packet
ZIP = "zip"  # the split-file portal ZIP
CAD = "cad"  # AutoCAD DXF drawings archive (.zip)
SHEET = "sheet:"  # prefix of one sheet's own PDF, e.g. "sheet:05-load-calculation"


@dataclass(frozen=True)
class RenderedFile:
    filename: str  # the name the buyer's browser saves it under
    content_type: str
    data: bytes


@dataclass(frozen=True)
class Rendered:
    """Everything a paid order delivers: its files, and the extras the order page shows (portal fields, email)."""
    files: Mapping[str, RenderedFile]
    info: Mapping[str, Any] = field(default_factory=dict)


Renderer = Callable[[Mapping[str, Any]], Rendered]


@dataclass(frozen=True)
class StoredFile:
    key: str
    filename: str
    content_type: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Manifest:
    build_id: str
    built_at: datetime
    retention_key: str
    files: Mapping[str, StoredFile]
    info: Mapping[str, Any]

    @property
    def expires_at(self) -> datetime:
        """When the bucket deletes these files. Measured from the build's start, before any upload, so this is
        never later than the bucket's own deletion."""
        return self.built_at + timedelta(days=retention.BY_KEY[self.retention_key].days)

    def to_json(self) -> str:
        return json.dumps({
            "version": MANIFEST_VERSION, "build_id": self.build_id, "built_at": self.built_at.isoformat(),
            "retention": self.retention_key, "info": dict(self.info),
            "files": {name: vars(stored) for name, stored in self.files.items()},
        }, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "Manifest":
        data = json.loads(text)
        if data.get("version") != MANIFEST_VERSION:
            raise ValueError(f"Unknown packet manifest version {data.get('version')!r}")
        return cls(
            build_id=data["build_id"], built_at=datetime.fromisoformat(data["built_at"]),
            retention_key=data["retention"], info=data["info"],
            files={name: StoredFile(**stored) for name, stored in data["files"].items()},
        )


class PacketUnavailable(Exception):
    """The stored packet can't be served right now: storage failed while building it. Safe to retry."""


class PacketExpired(Exception):
    """The stored packet is past its retention period and its files are gone."""


class PacketMissing(Exception):
    """A stored packet's file is not in the bucket before its expiry. Not the buyer's doing; needs a person."""


DELIVERABLE = ("in_review", "paid", "delivered")


def stored_manifest(order: Mapping[str, Any]) -> Manifest | None:
    text = order.get("packet_manifest")
    return Manifest.from_json(text) if text else None


def ensure(order: Mapping[str, Any], render: Renderer, bucket: storage.Storage) -> Manifest:
    """The order's stored packet, building and storing it the first time. Only a paid (or in-review) order has one."""
    if order["status"] not in DELIVERABLE:
        raise ValueError(f"Order {order['order_code']} is {order['status']}; only a paid order's packet is stored")
    existing = stored_manifest(order)
    if existing is not None:
        return existing
    built_at = datetime.now(timezone.utc)
    rendered = render(order)
    build_id = uuid.uuid4().hex
    keep = retention.for_order(order)
    uploaded: list[str] = []
    try:
        files: dict[str, StoredFile] = {}
        for name, item in rendered.files.items():
            key = storage.object_key(keep, order["id"], build_id, _object_name(name, item))
            bucket.put(key, item.data, item.content_type)
            uploaded.append(key)
            files[name] = StoredFile(key, item.filename, item.content_type, len(item.data),
                                     hashlib.sha256(item.data).hexdigest())
        manifest = Manifest(build_id, built_at, keep.key, files, dict(rendered.info))
        won = orders.set_packet_manifest(order["id"], manifest.to_json(), built_at)
    except Exception as error:
        _discard(bucket, uploaded)
        log.exception("Storing the packet for order %s failed", order["order_code"])
        raise PacketUnavailable(order["order_code"]) from error
    if won:
        log.info("Stored packet %s for order %s (%d files, %s retention)",
                 build_id, order["order_code"], len(files), keep.key)
        return manifest
    _discard(bucket, uploaded)  # another request stored this order's packet first; that one is the packet
    fresh = orders.get_by_id(order["id"])
    winner = stored_manifest(fresh) if fresh else None
    if winner is None:  # pragma: no cover - the guarded update only fails when a packet is already set
        raise PacketUnavailable(order["order_code"])
    return winner


def download_url(manifest: Manifest, name: str, bucket: storage.Storage, *, inline: bool = False,
                 now: datetime | None = None) -> str:
    """A short-lived link to one stored file. Raises KeyError for a file this packet doesn't have."""
    stored = manifest.files[name]
    if (now or datetime.now(timezone.utc)) >= manifest.expires_at:
        raise PacketExpired(manifest.build_id)
    try:
        present = bucket.head(stored.key)
    except Exception as error:
        log.exception("Checking stored file %s failed", stored.key)
        raise PacketUnavailable(manifest.build_id) from error
    if present is None or present.size != stored.size:
        log.error("Stored file %s is missing or changed before its expiry (expected %d bytes, found %s)",
                  stored.key, stored.size, present.size if present else "nothing")
        raise PacketMissing(stored.key)
    return bucket.download_url(stored.key, stored.filename, stored.content_type, inline=inline)


_OBJECT_STEMS = {PDF: "packet", ZIP: "documents", CAD: "cad-drawings"}


def _object_name(name: str, item: RenderedFile) -> str:
    """The object's own name inside the build's folder: the file's role, with the extension of what it is."""
    extension = item.filename.rsplit(".", 1)[-1].lower() if "." in item.filename else "bin"
    return f"{_OBJECT_STEMS.get(name, name.replace(':', '-'))}.{extension}"


def _discard(bucket: storage.Storage, keys: list[str]) -> None:
    for key in keys:
        try:
            bucket.delete(key)
        except Exception:  # left for the prefix's lifecycle to expire; logged so it can be found sooner
            log.exception("Could not delete unpublished packet file %s", key)
