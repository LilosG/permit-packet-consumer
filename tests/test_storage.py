"""File storage: safe keys, signed URLs, the R2 client settings, and the bucket rules built from retention.py."""
from urllib.parse import parse_qs, unquote, urlparse

import boto3
import pytest
from botocore.config import Config
from moto import mock_aws

from permit_packets import retention, storage
from permit_packets.retention import PACKETS, PRO_PACKETS, UPLOADS
from permit_packets.storage import Storage, object_key

BUCKET = "permit-packets-test"


@pytest.fixture
def bucket():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test",
                              config=Config(signature_version="s3v4"))  # signed the way production signs
        client.create_bucket(Bucket=BUCKET)
        yield Storage(client, BUCKET)


# ---- keys ----

def test_keys_sit_under_their_retention_prefix():
    assert object_key(UPLOADS, "draft-1", "photo-1.jpg") == "uploads/draft-1/photo-1.jpg"
    assert object_key(PACKETS, "PP-1001", "packet.pdf") == "packets/r12/PP-1001/packet.pdf"
    assert object_key(PRO_PACKETS, "PP-1002", "site-plan.dwg") == "packets/r24/PP-1002/site-plan.dwg"


@pytest.mark.parametrize("part", ["", "..", "../x", "a/b", "/abs", ".hidden", "a..b", "x" * 129, "sp ace", "é.jpg", None])
def test_unsafe_key_parts_are_refused(part):
    with pytest.raises(ValueError):
        object_key(UPLOADS, part)


def test_a_key_needs_a_part():
    with pytest.raises(ValueError):
        object_key(UPLOADS)


# ---- the bucket ----

def test_put_get_head_delete(bucket):
    key = object_key(PACKETS, "PP-1001", "packet.pdf")
    bucket.put(key, b"%PDF-1.7 test", "application/pdf")
    assert bucket.get(key) == b"%PDF-1.7 test"
    assert bucket.head(key) == storage.StoredObject(key, 13, "application/pdf")
    bucket.delete(key)
    assert bucket.head(key) is None
    bucket.delete(key)  # deleting what is already gone is not an error


def test_copy_stays_inside_the_bucket(bucket):
    source, target = object_key(UPLOADS, "photo-1", "photo.jpg"), object_key(retention.ORDER_PHOTOS, "order-1", "photo-1.jpg")
    bucket.put(source, b"\xff\xd8jpeg", "image/jpeg")
    bucket.copy(source, target)
    assert bucket.get(target) == b"\xff\xd8jpeg" and bucket.head(target).content_type == "image/jpeg"


def test_head_of_a_missing_key_is_none(bucket):
    assert bucket.head(object_key(UPLOADS, "nothing-here.jpg")) is None


def test_a_bad_content_type_is_refused(bucket):
    with pytest.raises(ValueError):
        bucket.put(object_key(UPLOADS, "a.jpg"), b"x", "image/jpeg\r\nX-Injected: 1")


# ---- signed URLs ----

def test_upload_url_is_a_signed_put_bound_to_its_content_type(bucket):
    url = bucket.upload_url(object_key(UPLOADS, "draft-1", "photo-1.jpg"), "image/jpeg")
    query = parse_qs(urlparse(url).query)
    assert urlparse(url).path.endswith("/uploads/draft-1/photo-1.jpg")
    assert query["X-Amz-Expires"] == [str(storage.UPLOAD_URL_SECONDS)]
    assert "content-type" in query["X-Amz-SignedHeaders"][0].split(";")


def test_download_url_names_the_file_and_is_short_lived(bucket):
    key = object_key(PACKETS, "PP-1001", "packet.pdf")
    url = bucket.download_url(key, "PP-1001-permit-packet.pdf", "application/pdf")
    query = parse_qs(urlparse(url).query)
    assert query["X-Amz-Expires"] == [str(storage.DOWNLOAD_URL_SECONDS)]
    disposition = unquote(query["response-content-disposition"][0])
    assert disposition.startswith('attachment; filename="PP-1001-permit-packet.pdf"')
    assert query["response-cache-control"] == ["private, no-store"]


def test_attachment_names_are_safe_for_every_browser():
    assert storage.attachment_disposition('Plan "A"\r\n.pdf').startswith('attachment; filename="Plan _A___.pdf"')
    assert storage.attachment_disposition("Señor.pdf").startswith('attachment; filename="Senor.pdf"; filename*=UTF-8\'\'Se%C3%B1or.pdf')


# ---- configuration ----

def test_storage_is_off_until_every_variable_is_set(monkeypatch):
    assert not storage.configured()
    with pytest.raises(storage.StorageNotConfigured):
        storage.get_storage()
    for name in storage.ENV_VARS[:-1]:
        monkeypatch.setenv(name, "x")
    assert not storage.configured()
    monkeypatch.setenv(storage.ENV_VARS[-1], "  ")
    assert not storage.configured()


def test_the_r2_client_uses_the_account_endpoint_and_documented_settings(monkeypatch):
    for name, value in zip(storage.ENV_VARS, ("abc123", "key-id", "secret", "permit-packets")):
        monkeypatch.setenv(name, value)
    bucket = storage.get_storage()
    assert bucket.bucket == "permit-packets"
    client = bucket._client
    assert client.meta.endpoint_url == "https://abc123.r2.cloudflarestorage.com"
    assert client.meta.region_name == "auto"
    assert client.meta.config.signature_version == "s3v4"
    assert client.meta.config.request_checksum_calculation == "when_required"
    assert storage.get_storage() is bucket  # one client per warm function


def test_signing_needs_no_network(monkeypatch):
    """Signing is local maths: making an upload or download link never calls R2."""
    client = storage.r2_client("abc123", "key-id", "secret")
    url = Storage(client, "permit-packets").upload_url(object_key(UPLOADS, "a.jpg"), "image/jpeg")
    assert url.startswith("https://")
    assert "abc123.r2.cloudflarestorage.com" in url


# ---- retention ----

def test_prefixes_are_distinct_and_never_nest():
    prefixes = [r.prefix for r in retention.CLASSES]
    assert len(set(prefixes)) == len(prefixes)
    assert all(p.endswith("/") for p in prefixes)
    assert not any(a != b and b.startswith(a) for a in prefixes for b in prefixes)


def test_lifecycle_rules_follow_the_retention_table():
    rules = {rule["conditions"]["prefix"]: rule for rule in retention.lifecycle_rules()}
    assert {p: r["deleteObjectsTransition"]["condition"]["maxAge"] // retention.DAY_SECONDS for p, r in rules.items()} == {
        "uploads/": 7, "order-photos/": 90, "packets/r12/": 365, "packets/r24/": 730}
    assert all(rule["enabled"] for rule in rules.values())
    assert len({rule["id"] for rule in rules.values()}) == len(rules)


def test_credit_orders_are_kept_longer():
    assert retention.for_order({"source": "credit"}) is PRO_PACKETS
    assert retention.for_order({"source": "checkout"}) is PACKETS
    assert retention.for_order({"source": "preview_saved"}) is PACKETS
    assert retention.for_order({}) is PACKETS


def test_the_expiry_notice_comes_before_the_shortest_paid_retention():
    assert retention.EXPIRY_NOTICE_DAYS < min(PACKETS.days, PRO_PACKETS.days)
