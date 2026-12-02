"""Site photos (permit_packets/photos.py, core/site_photos.py): uploaded straight to the bucket, cleaned by the server,
printed four to a sheet before the Pre-Submittal Review, and copied to the order's own folder when it is saved.

Storage is an in-process S3 fake (moto), signed exactly as production signs; the browser's PUT to the signed URL is
stood in for by writing the original under the key that URL is signed for.
"""
from io import BytesIO

import pytest
from PIL import Image

from permit_packets import delivery, orders, photos, retention, storage
from permit_packets.core import site_photos
from permit_packets.core.preview import _named_groups
from permit_packets.core.schemas import MAX_SITE_PHOTOS
from permit_packets.job_types import REGISTRY
from tests.packet_helpers import build, page_texts, sample
from tests.payment_helpers import pay_order
from tests.test_packet_delivery import (  # noqa: F401 - pytest fixtures
    bucket, client, ev_payload, followed, fresh_database, manifest_of, objects, pdf_text,
)


def jpeg(width=4000, height=3000, color=(200, 60, 40), exif: Image.Exif | None = None) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, "JPEG", **({"exif": exif.tobytes()} if exif else {}))
    return buffer.getvalue()


def png(mode="RGBA", size=(300, 200), color=(0, 0, 0, 0)) -> bytes:
    buffer = BytesIO()
    Image.new(mode, size, color).save(buffer, "PNG")
    return buffer.getvalue()


def phone_exif() -> Image.Exif:
    """What a phone writes: rotate 90 degrees to view, a GPS position, the camera make and a timestamp."""
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "Apple"
    exif[0x0132] = "2026:11:30 09:14:02"
    exif[0x8825] = {1: "N", 2: (32.0, 42.0, 51.0), 3: "W", 4: (117.0, 9.0, 40.0)}
    return exif


def upload(client, store, data: bytes, content_type="image/jpeg") -> str:
    """The browser's side: ask for a slot, PUT the file, ask the server to finish it. Returns the photo id."""
    response = client.post("/api/photos", json={"content_type": content_type, "size_bytes": len(data)})
    assert response.status_code == 200, response.text
    slot = response.json()
    assert slot["content_type"] == content_type and photos.ID.match(slot["id"])
    assert f"/{photos.original_key(slot['id'])}?" in slot["upload_url"]
    store.put(photos.original_key(slot["id"]), data, content_type)
    finished = client.post(f"/api/photos/{slot['id']}/finish")
    assert finished.status_code == 200, finished.text
    return slot["id"]


def refs(*ids: str, slot="panel_open") -> list[dict]:
    return [{"id": photo_id, "slot": slot} for photo_id in ids]


# ---- cleaning a photo ----

def test_a_phone_photo_is_turned_upright_and_stripped_of_every_tag():
    out, width, height = photos.normalize(jpeg(exif=phone_exif()))
    image = Image.open(BytesIO(out))
    assert (width, height) == image.size == (1500, 2000), "rotated upright and scaled to the long side"
    assert dict(image.getexif()) == {}, "no GPS, camera or time tags survive"
    assert "exif" not in image.info and "icc_profile" not in image.info
    assert image.format == "JPEG" and image.mode == "RGB"


def test_small_photos_are_not_enlarged():
    _, width, height = photos.normalize(jpeg(800, 600))
    assert (width, height) == (800, 600)


def test_iphone_heic_is_accepted():
    from pillow_heif import register_heif_opener

    register_heif_opener()
    buffer = BytesIO()
    Image.new("RGB", (1200, 900), (20, 120, 20)).save(buffer, "HEIF")
    assert photos.normalize(buffer.getvalue())[1:] == (1200, 900)


def test_webp_is_accepted():
    buffer = BytesIO()
    Image.new("RGB", (640, 480), (20, 20, 120)).save(buffer, "WEBP")
    assert photos.normalize(buffer.getvalue())[1:] == (640, 480)


def test_a_transparent_png_goes_onto_white():
    image = Image.open(BytesIO(photos.normalize(png())[0]))
    assert image.mode == "RGB" and image.getpixel((5, 5)) == (255, 255, 255)


def test_an_unreadable_color_profile_keeps_the_photo():
    buffer = BytesIO()
    Image.new("RGB", (100, 100), (90, 90, 90)).save(buffer, "JPEG", icc_profile=b"not a profile")
    assert photos.normalize(buffer.getvalue())[1:] == (100, 100)


@pytest.mark.parametrize("data", [
    b"not an image at all",
    b"\xff\xd8\xff\xe0" + b"\x00" * 100,  # a JPEG header and nothing else
], ids=["text", "truncated-jpeg"])
def test_a_file_that_is_not_a_photo_is_refused(data):
    with pytest.raises(photos.PhotoRejected, match="isn't a photo we can read"):
        photos.normalize(data)


def test_other_image_formats_are_refused():
    buffer = BytesIO()
    Image.new("RGB", (10, 10)).save(buffer, "GIF")
    with pytest.raises(photos.PhotoRejected, match="JPEG, PNG, HEIC or WebP"):
        photos.normalize(buffer.getvalue())


def test_a_decompression_bomb_is_refused_without_decoding_it():
    bomb = png("1", (12000, 12000), 0)  # 144 megapixels in a few kilobytes
    assert len(bomb) < 50_000
    with pytest.raises(photos.PhotoRejected, match="larger than we can use"):
        photos.normalize(bomb)


# ---- the upload API ----

def test_an_upload_is_finished_into_a_clean_copy_and_the_original_is_deleted(client, bucket):
    photo_id = upload(client, bucket, jpeg(exif=phone_exif()))
    assert objects(bucket) == [photos.upload_key(photo_id)]
    stored = Image.open(BytesIO(bucket.get(photos.upload_key(photo_id))))
    assert stored.size == (1500, 2000) and dict(stored.getexif()) == {}
    assert photos.upload_key(photo_id).startswith(retention.UPLOADS.prefix), "kept only as long as unpaid uploads"


def test_finishing_twice_answers_the_same_photo(client, bucket):
    photo_id = upload(client, bucket, jpeg(1000, 800))
    again = client.post(f"/api/photos/{photo_id}/finish")
    assert again.status_code == 200
    assert (again.json()["width"], again.json()["height"]) == (1000, 800)
    assert again.json()["thumbnail_url"].startswith("https://") and "photo.jpg" in again.json()["thumbnail_url"]
    assert again.headers["cache-control"] == "private, no-store"


def test_a_refused_upload_is_deleted(client, bucket):
    response = client.post("/api/photos", json={"content_type": "image/png", "size_bytes": 20})
    photo_id = response.json()["id"]
    bucket.put(photos.original_key(photo_id), b"<html>not a photo</html>", "image/png")
    finished = client.post(f"/api/photos/{photo_id}/finish")
    assert finished.status_code == 422 and "isn't a photo we can read" in finished.json()["detail"]
    assert objects(bucket) == []


def test_an_upload_over_the_size_limit_is_refused_and_deleted(client, bucket, monkeypatch):
    response = client.post("/api/photos", json={"content_type": "image/jpeg", "size_bytes": 1000})
    photo_id = response.json()["id"]
    monkeypatch.setattr(photos, "MAX_UPLOAD_BYTES", 500)  # the signed PUT can't cap the size, so finish checks it
    bucket.put(photos.original_key(photo_id), jpeg(), "image/jpeg")
    finished = client.post(f"/api/photos/{photo_id}/finish")
    assert finished.status_code == 422 and objects(bucket) == []


@pytest.mark.parametrize("body, message", [
    ({"content_type": "image/gif", "size_bytes": 100}, "JPEG, PNG, HEIC or WebP"),
    ({"content_type": "image/jpeg", "size_bytes": photos.MAX_UPLOAD_BYTES + 1}, "under 20 MB"),
])
def test_a_slot_is_refused_for_the_wrong_type_or_size(client, bucket, body, message):
    response = client.post("/api/photos", json=body)
    assert response.status_code == 422 and message in response.json()["detail"]


@pytest.mark.parametrize("body", [
    {"content_type": "image/jpeg"}, {"content_type": "image/jpeg", "size_bytes": 0},
    {"content_type": "image/jpeg", "size_bytes": 10, "key": "packets/r12/x"},
])
def test_a_malformed_slot_request_is_refused(client, bucket, body):
    assert client.post("/api/photos", json=body).status_code == 422


def test_finishing_needs_a_real_upload(client, bucket):
    assert client.post(f"/api/photos/{'a' * 32}/finish").status_code == 404
    assert client.post("/api/photos/..%2Fpackets/finish").status_code == 404
    assert client.post("/api/photos/ABC/finish").status_code == 404


def test_without_storage_photo_uploads_say_so(client):
    response = client.post("/api/photos", json={"content_type": "image/jpeg", "size_bytes": 100})
    assert response.status_code == 503 and "without photos" in response.json()["detail"]
    assert client.post(f"/api/photos/{'a' * 32}/finish").status_code == 503


def test_photo_uploads_are_rate_limited(client, bucket, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PHOTOS", "2")
    import app as app_module

    app_module._hits.clear()
    for _ in range(2):
        assert client.post("/api/photos", json={"content_type": "image/jpeg", "size_bytes": 10}).status_code == 200
    blocked = client.post("/api/photos", json={"content_type": "image/jpeg", "size_bytes": 10})
    assert blocked.status_code == 429 and "photos" in blocked.json()["detail"]
    app_module._hits.clear()


def test_job_types_list_their_photo_slots(client):
    for job_type in client.get("/api/job-types").json()["job_types"]:
        keys = [slot["key"] for slot in job_type["photo_slots"]]
        assert "panel_open" in keys and keys[-1] == "other" and len(keys) == len(set(keys))
        assert all(slot["label"] and slot["hint"] for slot in job_type["photo_slots"])
        assert job_type["max_photos"] == MAX_SITE_PHOTOS


# ---- photos in the preview ----

def preview(client, payload):
    return client.post("/api/public/preview/ev-charger", json=payload)


def test_photos_print_on_their_own_sheets_before_the_review(client, bucket):
    ids = [upload(client, bucket, jpeg(color=(10 * i, 80, 160))) for i in range(5)]
    plain = preview(client, ev_payload()).json()
    response = preview(client, ev_payload(photos=refs(*ids[:1]) + [
        {"id": photo_id, "slot": "charger_location", "caption": "  West garage\n wall  "} for photo_id in ids[1:]]))
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["packet_page_images"]) == len(plain["packet_page_images"]) + 2, "five photos, two sheets"
    stems = [document["file_stem"] for document in body["documents"]]
    assert stems[-3:] == ["site-photos", "site-photos-2", "08-pre-submittal-review"]


def test_the_photo_sheets_show_each_label_and_caption(bucket):
    photo = photos.normalize(jpeg())
    printed = (site_photos.SitePhoto(photo[0], photo[1], photo[2], "Main panel, cover off", "Garage, north wall"),)
    with site_photos.use_site_photos(printed):
        result = build("ev_charger", sample("ev_charger"))
    texts = page_texts(result.pdf)
    sheet = next(text for text in texts if "Site Photos" in text)
    assert "Photo 1: Main panel, cover off" in sheet and "Garage, north wall" in sheet
    assert texts.index(sheet) == len(texts) - 2, "just before the Pre-Submittal Review"


def test_a_photo_slot_the_job_does_not_offer_is_refused(client, bucket):
    photo_id = upload(client, bucket, jpeg())
    response = preview(client, ev_payload(photos=refs(photo_id, slot="roof")))
    assert response.status_code == 422 and "no photo slot" in response.json()["detail"]


def test_an_expired_photo_asks_to_be_added_again(client, bucket):
    response = preview(client, ev_payload(photos=refs("b" * 32)))
    assert response.status_code == 422 and "add it again" in response.json()["detail"]


@pytest.mark.parametrize("photo_list", [
    [{"id": "c" * 32, "slot": "panel_open"}] * 2,
    [{"id": f"{i:032x}", "slot": "panel_open"} for i in range(MAX_SITE_PHOTOS + 1)],
    [{"id": "../../packets/r12/x", "slot": "panel_open"}],
    [{"id": "C" * 32, "slot": "panel_open"}],
    [{"id": "c" * 32, "slot": "Panel Open"}],
    [{"id": "c" * 32, "slot": "panel_open", "caption": "x" * 81}],
], ids=["duplicate", "too-many", "path", "uppercase-id", "bad-slot", "long-caption"])
def test_bad_photo_references_are_refused_before_storage_is_touched(client, photo_list):
    assert preview(client, ev_payload(photos=photo_list)).status_code == 422


def test_photos_without_storage_say_so(client):
    response = preview(client, ev_payload(photos=refs("d" * 32)))
    assert response.status_code == 503


# ---- photos on an order ----

def place(client, payload) -> dict:
    response = client.post("/api/public/orders", json={
        "job_slug": "ev-charger", "customer_email": "buyer@example.com", "tier": "instant_packet", "payload": payload})
    assert response.status_code == 200, response.text
    return response.json()


def test_an_order_keeps_its_own_copies_and_no_longer_needs_the_uploads(client, bucket):
    ids = [upload(client, bucket, jpeg(color=(i * 40, 90, 90))) for i in range(2)]
    order = place(client, ev_payload(photos=refs(*ids)))
    saved = orders.get_by_token(order["access_token"])
    copies = [photos.order_key(saved["id"], photo_id) for photo_id in ids]
    assert all(bucket.head(key) for key in copies)
    assert all(key.startswith(retention.ORDER_PHOTOS.prefix) for key in copies)
    for photo_id in ids:  # the upload area expires after 7 days; the order must not depend on it
        bucket.delete(photos.upload_key(photo_id))
    pages = client.get(f"/api/orders/{order['access_token']}/preview-pages")
    assert pages.status_code == 200
    pay_order(client, order)
    status = client.get(f"/api/orders/{order['access_token']}")
    assert status.status_code == 200, status.text
    manifest = manifest_of(order)
    assert "sheet:site-photos" in manifest.files
    sheet = client.get(f"/api/orders/{order['access_token']}/documents/site-photos")
    _, content, _ = followed(bucket, sheet)
    assert "Site Photos" in pdf_text(content) and "Main panel, cover off" in pdf_text(content)
    assert "Site Photos" in pdf_text(followed(bucket, client.get(f"/api/orders/{order['access_token']}/pdf"))[1])


def test_an_order_with_an_expired_upload_is_not_saved(client, bucket):
    photo_id = upload(client, bucket, jpeg())
    bucket.delete(photos.upload_key(photo_id))
    response = client.post("/api/public/orders", json={
        "job_slug": "ev-charger", "customer_email": "buyer@example.com", "tier": "instant_packet",
        "payload": ev_payload(photos=refs(photo_id))})
    assert response.status_code == 422 and "add it again" in response.json()["detail"]
    assert not any(key.startswith(retention.ORDER_PHOTOS.prefix) for key in objects(bucket))


def test_a_saved_preview_and_a_credit_order_copy_their_photos_too(client, bucket):
    photo_id = upload(client, bucket, jpeg())
    saved = client.post("/api/public/preview/ev-charger/email", json={
        "customer_email": "buyer@example.com", "payload": ev_payload(photos=refs(photo_id))})
    assert saved.status_code == 200, saved.text
    credit = client.post("/api/public/orders/credit", json={
        "job_slug": "ev-charger", "customer_email": "pro@example.com", "role": "electrician",
        "payload": ev_payload(photos=refs(photo_id))})
    assert credit.status_code == 200, credit.text
    copies = [key for key in objects(bucket) if key.startswith(retention.ORDER_PHOTOS.prefix)]
    assert len(copies) == 2 and len({key.split("/")[1] for key in copies}) == 2, "one copy per order"


def test_an_order_whose_photos_are_gone_says_so_plainly(client, bucket):
    photo_id = upload(client, bucket, jpeg())
    order = place(client, ev_payload(photos=refs(photo_id)))
    saved = orders.get_by_token(order["access_token"])
    bucket.delete(photos.order_key(saved["id"], photo_id))
    response = client.get(f"/api/orders/{order['access_token']}/preview-pages")
    assert response.status_code == 410 and "photos are no longer stored" in response.json()["detail"]


def test_a_paid_packet_keeps_its_photos_after_the_order_copies_expire(client, bucket):
    photo_id = upload(client, bucket, jpeg())
    order = place(client, ev_payload(photos=refs(photo_id)))
    pay_order(client, order)
    assert client.get(f"/api/orders/{order['access_token']}").status_code == 200  # stores the packet
    saved = orders.get_by_token(order["access_token"])
    bucket.delete(photos.order_key(saved["id"], photo_id))
    _, content, _ = followed(bucket, client.get(f"/api/orders/{order['access_token']}/pdf"))
    assert "Site Photos" in pdf_text(content), "the stored packet carries the photos inside it"


# ---- pages and documents stay one-to-one ----

PHOTO_SETS = {count: tuple(site_photos.SitePhoto(*photos.normalize(jpeg(1600, 1200))[0:3], f"Photo {n}")
                           for n in range(count)) for count in (1, 4, 5, MAX_SITE_PHOTOS)}
PLACES = {
    "letter": {"sheet_size": "letter"},
    "tabloid": {"sheet_size": "tabloid"},
    "san-francisco": {"jurisdiction_key": "san_francisco_ca", "city": "San Francisco", "state": "CA"},
}


@pytest.mark.parametrize("count", sorted(PHOTO_SETS))
@pytest.mark.parametrize("place", sorted(PLACES))
@pytest.mark.parametrize("key", sorted(REGISTRY))
def test_every_document_is_its_pages_with_photos(key, place, count):
    with site_photos.use_site_photos(PHOTO_SETS[count]):
        result = build(key, {**sample(key), **PLACES[place]})
    stems = tuple(document["file_stem"] for document in result.body["documents"])
    groups = _named_groups(result.pdf, stems)
    assert [name for name, _ in groups] == list(stems), "one document per packet page, in order"
    texts = page_texts(result.pdf)
    sheets = [pages for name, pages in groups if name.startswith(site_photos.DOC_STEM)]
    assert len(sheets) == site_photos.sheet_count(count)
    assert all("Site Photos" in texts[pages[0]] for pages in sheets)
    review = next(index for index, name in enumerate(stems) if name.endswith(site_photos.REVIEW_STEM_SUFFIX))
    assert stems[review - len(sheets):review] == tuple(document["file_stem"] for document in site_photos.documents(count))
    assert "Pre-Submittal Review" in texts[groups[review][1][0]]
    assert len(set(stems)) == len(stems)


def test_without_photos_the_documents_are_the_job_types_own():
    for key, job_type in REGISTRY.items():
        result = build(key, {**sample(key), "sheet_size": "letter"})
        assert [d["file_stem"] for d in result.body["documents"]] == [d.file_stem for d in job_type.documents]


def test_the_privacy_page_says_how_long_photos_and_packets_are_kept(client):
    page = client.get("/privacy/").text
    assert "Site photos, if you add them" in page and "Cloudflare" in page
    for kept in (retention.UPLOADS, retention.ORDER_PHOTOS, retention.PACKETS, retention.PRO_PACKETS):
        assert f"{kept.days} days" in page
