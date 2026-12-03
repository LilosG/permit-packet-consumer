"""Paid packets are built once, stored, and served from the stored copy (permit_packets/delivery.py).

Storage here is an in-process S3 fake (moto) standing in for the R2 bucket; requests are signed exactly as they
are in production. With storage off, every other test in the suite exercises the same files served directly.
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse

import boto3
import pypdfium2
import pytest
from botocore.config import Config
from fastapi.testclient import TestClient
from moto import mock_aws

import app as app_module
from app import app
from permit_packets import delivery, orders, retention, storage
from permit_packets.core import capacity_summary
from tests import payment_helpers
from tests.payment_helpers import pay_order
from tests.test_ev_golden import GOLDEN, to_current_request

BUCKET = "myelectricalpermit-files-test"
ADMIN = ("x", "admin-pw")


@pytest.fixture(autouse=True)
def fresh_database(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DEV_AUTO_APPROVE", raising=False)
    monkeypatch.setattr(orders, "SQLITE_PATH", str(tmp_path / "orders.db"))
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pw")
    payment_helpers.install(monkeypatch)


@pytest.fixture
def bucket(monkeypatch):
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test",
                              config=Config(signature_version="s3v4"))
        client.create_bucket(Bucket=BUCKET)
        store = storage.Storage(client, BUCKET)
        monkeypatch.setattr(storage, "active", lambda: store)
        yield store


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def renders(monkeypatch):
    """How many times a paid order's packet was rendered."""
    count = {"n": 0}
    real = app_module._render_paid

    def counted(order):
        count["n"] += 1
        return real(order)

    monkeypatch.setattr(app_module, "_render_paid", counted)
    return count


def ev_payload(**changes) -> dict:
    payload = to_current_request(json.loads((GOLDEN / "cases" / "oro_valley_attached_no_plan.json").read_text()))
    return {**payload, **changes}


def place_order(client, tier="instant_packet", payload=None) -> dict:
    response = client.post("/api/public/orders", json={
        "job_slug": "ev-charger", "customer_email": "buyer@example.com", "tier": tier, "payload": payload or ev_payload()})
    assert response.status_code == 200, response.text
    return response.json()


def paid_order(client, tier="instant_packet", payload=None) -> dict:
    order = place_order(client, tier, payload)
    pay_order(client, order)
    return order


def manifest_of(order: dict) -> delivery.Manifest | None:
    return delivery.stored_manifest(orders.get_by_token(order["access_token"]))


def objects(store: storage.Storage) -> list[str]:
    listing = store._client.list_objects_v2(Bucket=store.bucket)
    return sorted(item["Key"] for item in listing.get("Contents", []))


def followed(store: storage.Storage, response) -> tuple[str, bytes, dict]:
    """The stored object a download redirect points at: its key, its bytes and the signed URL's query."""
    assert response.status_code == 303, response.text
    assert response.headers["cache-control"] == "private, no-store"
    url = response.headers["location"]
    query = {name: values[0] for name, values in parse_qs(urlparse(url).query).items()}
    key = next(key for key in objects(store) if unquote(urlparse(url).path).endswith("/" + key))
    return key, store.get(key), query


def pdf_text(content: bytes) -> str:
    return " ".join(page.get_textpage().get_text_bounded() for page in pypdfium2.PdfDocument(content))


# ---- built once, at the first touch ----

def test_an_unpaid_order_stores_nothing(client, bucket):
    order = place_order(client)
    assert client.get(f"/api/orders/{order['access_token']}").status_code == 200
    assert client.get(f"/api/orders/{order['access_token']}/pdf").status_code == 402
    assert manifest_of(order) is None and objects(bucket) == []


def test_the_first_look_after_payment_stores_the_whole_packet(client, bucket, renders):
    order = paid_order(client)
    assert manifest_of(order) is None  # paying records the payment; the packet is stored at its first touch
    view = client.get(f"/api/orders/{order['access_token']}").json()
    manifest = manifest_of(order)
    assert manifest is not None and renders["n"] == 1
    row = orders.get_by_token(order["access_token"])
    stems = [document.file_stem for document in app_module._job_type("ev-charger").documents]
    assert set(manifest.files) == {delivery.PDF, delivery.CAD, delivery.ZIP, *(delivery.SHEET + stem for stem in stems)}
    prefix = f"packets/r12/{row['id']}/{manifest.build_id}/"
    assert objects(bucket) == sorted(stored.key for stored in manifest.files.values())
    assert all(key.startswith(prefix) for key in objects(bucket))
    assert view["portal_fields"] and view["submission_email"] and view["jurisdiction"]
    assert view["portal_fields"] == manifest.info["portal_fields"]


def test_every_later_read_uses_the_stored_copy(client, bucket, renders):
    order = paid_order(client)
    token = order["access_token"]
    for _ in range(3):
        client.get(f"/api/orders/{token}")
    client.get(f"/api/orders/{token}/pdf")
    client.get(f"/api/orders/{token}/documents")
    client.get(f"/api/orders/{token}/documents/05-load-calculation")
    assert renders["n"] == 1  # built once; polls and downloads never build again


def test_a_download_is_a_short_lived_link_to_the_stored_file(client, bucket):
    order = paid_order(client)
    token = order["access_token"]
    key, content, query = followed(bucket, client.get(f"/api/orders/{token}/pdf"))
    manifest = manifest_of(order)
    assert key == manifest.files[delivery.PDF].key
    assert content.startswith(b"%PDF") and len(content) == manifest.files[delivery.PDF].size
    assert "PREVIEW PACKET" not in pdf_text(content)
    assert query["X-Amz-Expires"] == str(storage.DOWNLOAD_URL_SECONDS)
    assert unquote(query["response-content-disposition"]) == f'attachment; filename="{order["order_code"]}-permit-packet.pdf"'
    row = orders.get_by_token(token)
    assert row["status"] == "delivered" and row["downloaded_at"]


def test_the_stored_files_are_the_files_the_order_delivers_without_storage(client, bucket, monkeypatch):
    """Both modes serve one definition of each file: the stored zip lists exactly what the direct zip lists."""
    order = paid_order(client)
    token = order["access_token"]
    _, stored_zip, _ = followed(bucket, client.get(f"/api/orders/{token}/documents"))
    monkeypatch.setattr(storage, "active", lambda: None)
    direct = client.get(f"/api/orders/{token}/documents")
    assert direct.status_code == 200
    from io import BytesIO
    from zipfile import ZipFile
    assert ZipFile(BytesIO(stored_zip)).namelist() == ZipFile(BytesIO(direct.content)).namelist()


# ---- one packet per order, whatever the timing ----

def test_two_first_touches_at_once_store_one_packet(client, bucket, renders):
    order = paid_order(client)
    stale = orders.get_by_token(order["access_token"])  # both requests read the order before either stored it
    first = delivery.ensure(stale, app_module._render_paid, bucket)
    second = delivery.ensure(stale, app_module._render_paid, bucket)
    assert renders["n"] == 2  # both rendered and uploaded
    assert second == first  # but the loser returns the winner's packet
    assert objects(bucket) == sorted(stored.key for stored in first.files.values())  # and removed its own uploads
    assert manifest_of(order) == first


def test_a_storage_failure_stores_nothing_and_the_next_touch_succeeds(client, bucket, monkeypatch):
    order = paid_order(client)
    real_put, calls = bucket.put, {"n": 0}

    def failing_put(key, data, content_type):
        calls["n"] += 1
        if calls["n"] == 3:
            raise ConnectionError("R2 unreachable")
        real_put(key, data, content_type)

    monkeypatch.setattr(bucket, "put", failing_put)
    response = client.get(f"/api/orders/{order['access_token']}/pdf")
    assert response.status_code == 503 and "Try again" in response.json()["detail"]
    assert manifest_of(order) is None and objects(bucket) == []  # the partial upload was removed
    assert orders.get_by_token(order["access_token"])["downloaded_at"] is None  # a failed download isn't a download
    monkeypatch.setattr(bucket, "put", real_put)
    followed(bucket, client.get(f"/api/orders/{order['access_token']}/pdf"))


def test_a_packet_never_changes_once_stored(client, bucket):
    order = paid_order(client)
    token = order["access_token"]
    client.get(f"/api/orders/{token}")
    first = manifest_of(order)
    row = orders.get_by_token(token)
    assert not orders.set_packet_manifest(row["id"], "{}", datetime.now(timezone.utc))
    assert manifest_of(order) == first


# ---- City-Checked: the reviewed copy is the delivered copy ----

def test_the_copy_the_reviewer_opens_is_the_copy_the_buyer_downloads(client, bucket):
    order = paid_order(client, "city_checked_24h")
    token = order["access_token"]
    view = client.get(f"/api/orders/{token}").json()
    assert view["in_review"] and "pdf_url" not in view
    stored = manifest_of(order)
    assert stored is not None  # stored while still in review
    row = orders.get_by_token(token)
    assert client.get(f"/api/orders/{token}/pdf").status_code == 403

    review_key, _, review_query = followed(bucket, client.get(f"/api/admin/orders/{row['id']}/pdf", auth=ADMIN))
    assert unquote(review_query["response-content-disposition"]).startswith("inline;")
    assert orders.get_by_token(token)["downloaded_at"] is None  # a reviewer's look isn't a download

    assert client.post(f"/api/admin/orders/{row['id']}/release", auth=ADMIN).status_code == 200
    buyer_key, _, _ = followed(bucket, client.get(f"/api/orders/{token}/pdf"))
    assert buyer_key == review_key == stored.files[delivery.PDF].key
    assert manifest_of(order) == stored


def test_the_admin_look_at_an_unpaid_order_is_built_and_not_kept(client, bucket):
    order = place_order(client)
    row = orders.get_by_token(order["access_token"])
    response = client.get(f"/api/admin/orders/{row['id']}/pdf", auth=ADMIN)
    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert manifest_of(order) is None and objects(bucket) == []


# ---- what each package stores ----

def test_a_panel_capacity_report_stores_only_its_sheets(client, bucket):
    order = paid_order(client, "load_calc")
    token = order["access_token"]
    client.get(f"/api/orders/{token}")
    manifest = manifest_of(order)
    assert set(manifest.files) == {delivery.PDF, delivery.ZIP, delivery.SHEET + capacity_summary.STEM,
                                   delivery.SHEET + "05-load-calculation", delivery.SHEET + "06-panel-schedule"}
    assert manifest.info == {}
    assert manifest.files[delivery.PDF].filename == f'{order["order_code"]}-panel-capacity-report.pdf'
    assert client.get(f"/api/orders/{token}/documents/03-site-plan").status_code == 403
    _, summary, _ = followed(bucket, client.get(f"/api/orders/{token}/documents/{capacity_summary.STEM}"))
    assert summary.startswith(b"%PDF")


def test_a_one_pdf_city_stores_only_the_combined_pdf(client, bucket):
    payload = ev_payload(jurisdiction_key="san-francisco-ca", city="San Francisco", state="CA")
    order = paid_order(client, payload=payload)
    token = order["access_token"]
    view = client.get(f"/api/orders/{token}").json()
    assert view["documents_url"] is None
    assert set(manifest_of(order).files) == {delivery.PDF, delivery.CAD}
    assert client.get(f"/api/orders/{token}/documents").status_code == 409
    assert client.get(f"/api/orders/{token}/documents/05-load-calculation").status_code == 409
    followed(bucket, client.get(f"/api/orders/{token}/pdf"))


def test_credit_orders_are_kept_under_the_longer_retention(client, bucket):
    order = orders.create_order(customer_email="pro@example.com", tier="instant_packet", job_slug="ev-charger",
                                address="1 Test St", jurisdiction_key="oro-valley-az", payload=ev_payload(),
                                source="credit", amount_cents=0)
    orders.set_status(order["id"], "paid")
    client.get(f"/api/orders/{order['access_token']}")
    manifest = delivery.stored_manifest(orders.get_by_id(order["id"]))
    assert manifest.retention_key == retention.PRO_PACKETS.key
    assert all(key.startswith(f"packets/r24/{order['id']}/") for key in objects(bucket))


# ---- after storage: expiry and a lost file ----

def _age(order: dict, days: int) -> None:
    row = orders.get_by_token(order["access_token"])
    manifest = delivery.stored_manifest(row)
    older = delivery.Manifest(manifest.build_id, manifest.built_at - timedelta(days=days), manifest.retention_key,
                              manifest.files, manifest.info)
    orders._run("UPDATE orders SET packet_manifest = ? WHERE id = ?", (older.to_json(), row["id"]))


def test_an_expired_packet_says_so_and_is_never_rebuilt(client, bucket, renders, monkeypatch):
    monkeypatch.setenv("SUPPORT_EMAIL", "support@example.com")
    order = paid_order(client)
    token = order["access_token"]
    client.get(f"/api/orders/{token}")
    _age(order, retention.PACKETS.days)
    response = client.get(f"/api/orders/{token}/pdf")
    assert response.status_code == 410
    assert "365 days" in response.json()["detail"] and "support@example.com" in response.json()["detail"]
    assert renders["n"] == 1


def test_a_lost_file_is_an_error_a_person_fixes_not_a_rebuild(client, bucket, renders, monkeypatch):
    monkeypatch.setenv("SUPPORT_EMAIL", "support@example.com")
    order = paid_order(client)
    token = order["access_token"]
    client.get(f"/api/orders/{token}")
    bucket.delete(manifest_of(order).files[delivery.PDF].key)
    response = client.get(f"/api/orders/{token}/pdf")
    assert response.status_code == 500 and "support@example.com" in response.json()["detail"]
    assert renders["n"] == 1
    assert orders.get_by_token(token)["downloaded_at"] is None


def test_expiry_is_measured_from_before_the_upload():
    built = datetime(2026, 1, 1, tzinfo=timezone.utc)
    manifest = delivery.Manifest("b", built, retention.PACKETS.key, {}, {})
    assert manifest.expires_at == built + timedelta(days=365)


# ---- the manifest and the database ----

def test_a_manifest_survives_the_database_round_trip(client, bucket):
    order = paid_order(client)
    client.get(f"/api/orders/{order['access_token']}")
    manifest = manifest_of(order)
    assert delivery.Manifest.from_json(manifest.to_json()) == manifest
    with pytest.raises(ValueError):
        delivery.Manifest.from_json(json.dumps({"version": 99}))


def test_a_database_from_before_stored_packets_gets_the_new_columns(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setattr(orders, "SQLITE_PATH", str(path))
    old_schema = orders._SCHEMA.replace(",\n    packet_manifest  TEXT,\n    packet_built_at  TEXT", "")
    assert "packet_" not in old_schema
    with sqlite3.connect(path) as conn:
        conn.execute(old_schema)
    orders._migrated.discard(str(path))
    orders.init_db()
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(orders)")}
    assert {"packet_manifest", "packet_built_at"} <= columns


def test_object_keys_follow_the_retention_layout():
    item = delivery.RenderedFile("PP-1001-permit-packet.pdf", "application/pdf", b"%PDF")
    assert delivery._object_name(delivery.PDF, item) == "packet.pdf"
    assert delivery._object_name(delivery.ZIP, delivery.RenderedFile("x.zip", "application/zip", b"")) == "documents.zip"
    assert delivery._object_name(delivery.SHEET + "05-load-calculation", item) == "sheet-05-load-calculation.pdf"
