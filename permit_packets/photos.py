"""Site photos: uploaded straight to the bucket, made safe by the server, printed in the packet.

The flow, and why each step is where it is:

1. The browser asks for an upload slot (`start`). It gets a fresh random id and a short-lived signed PUT URL for
   `uploads/photos/<id>/original`, so the photo goes straight to the bucket and never through a function body.
2. The browser asks the server to finish it (`finish`). The server reads the original, refuses anything that is
   not a readable JPEG, PNG, HEIC or WebP within the size and pixel limits, turns it upright from its EXIF
   orientation, converts it to sRGB, scales it to at most LONG_SIDE pixels, and saves a fresh JPEG with no
   metadata at all: no GPS position, camera serial or timestamp leaves the buyer's phone in a packet. The
   original is deleted. Only the server-made `photo.jpg` is ever printed.
3. An order keeps its own copies (`promote`) under `order-photos/<order id>/`, kept 90 days (retention.py), so a
   payment days after the preview still finds them. Once paid, the photos live inside the stored packet.

A photo's id is 128 random bits, and an order's photos are only ever read from that order's own folder. A
request can name only ids in the upload area's format, so it can't reach anything else in the bucket.
"""
from __future__ import annotations

import re
import uuid
import warnings
from dataclasses import dataclass
from io import BytesIO
from typing import Iterable

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from permit_packets import retention, storage
from permit_packets.core.schemas import MAX_SITE_PHOTOS

ID = re.compile(r"^[0-9a-f]{32}$")
ACCEPTED_TYPES = frozenset({"image/jpeg", "image/png", "image/heic", "image/heif", "image/webp"})
READABLE_FORMATS = frozenset({"JPEG", "MPO", "PNG", "HEIF", "WEBP"})  # MPO: the JPEG some cameras write
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # a 48 MP phone photo is well under this
MAX_PIXELS = 60_000_000  # refuses decompression bombs before decoding them
LONG_SIDE = 2000  # pixels: sharp at four photos to a printed sheet, small enough to keep packets light
JPEG_QUALITY = 85
MAX_PHOTOS = MAX_SITE_PHOTOS
PER_SHEET = 4

_heif_ready = False


class PhotoRejected(ValueError):
    """The upload isn't a photo the packet can use. The message is safe to show the buyer."""


@dataclass(frozen=True)
class Finished:
    id: str
    width: int
    height: int


def new_id() -> str:
    return uuid.uuid4().hex


def original_key(photo_id: str) -> str:
    return storage.object_key(retention.UPLOADS, "photos", _checked(photo_id), "original")


def upload_key(photo_id: str) -> str:
    return storage.object_key(retention.UPLOADS, "photos", _checked(photo_id), "photo.jpg")


def order_key(order_id: str, photo_id: str) -> str:
    return storage.object_key(retention.ORDER_PHOTOS, order_id, f"{_checked(photo_id)}.jpg")


def sheet_count(photo_count: int) -> int:
    return -(-photo_count // PER_SHEET)


def start(bucket: storage.Storage, content_type: str, size_bytes: int) -> tuple[str, str]:
    """A new photo id and the signed URL the browser PUTs the original to."""
    if content_type not in ACCEPTED_TYPES:
        raise PhotoRejected("Choose a JPEG, PNG, HEIC or WebP photo.")
    if not 0 < size_bytes <= MAX_UPLOAD_BYTES:
        raise PhotoRejected(f"Choose a photo under {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    photo_id = new_id()
    return photo_id, bucket.upload_url(original_key(photo_id), content_type)


def finish(bucket: storage.Storage, photo_id: str) -> Finished:
    """Turn an uploaded original into the photo the packet prints. Finishing a finished photo changes nothing."""
    original = bucket.head(original_key(photo_id))
    if original is None:
        done = bucket.head(upload_key(photo_id))
        if done is not None:
            with Image.open(BytesIO(bucket.get(upload_key(photo_id)))) as image:
                return Finished(photo_id, image.width, image.height)
        raise LookupError(photo_id)
    try:
        if original.size > MAX_UPLOAD_BYTES:
            raise PhotoRejected(f"Choose a photo under {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
        jpeg, width, height = normalize(bucket.get(original_key(photo_id)))
        bucket.put(upload_key(photo_id), jpeg, "image/jpeg")
    finally:
        bucket.delete(original_key(photo_id))  # kept or refused, the raw upload (with its metadata) is gone
    return Finished(photo_id, width, height)


def normalize(data: bytes) -> tuple[bytes, int, int]:
    """A clean JPEG of the photo: upright, sRGB, at most LONG_SIDE pixels, with no metadata. Raises PhotoRejected."""
    _register_heif()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.format not in READABLE_FORMATS:
                    raise PhotoRejected("Choose a JPEG, PNG, HEIC or WebP photo.")
                if image.width * image.height > MAX_PIXELS:
                    raise PhotoRejected("That photo is larger than we can use. Choose a smaller one.")
                image.seek(0)  # the first frame of a multi-frame file
                image.load()
                icc = image.info.get("icc_profile")
                upright = ImageOps.exif_transpose(image)
                rgb = _to_srgb(_flatten(upright), icc)
                rgb.thumbnail((LONG_SIDE, LONG_SIDE), Image.Resampling.LANCZOS)
                out = BytesIO()
                rgb.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)  # no exif, no icc
                return out.getvalue(), rgb.width, rgb.height
    except PhotoRejected:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise PhotoRejected("That photo is larger than we can use. Choose a smaller one.") from error
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise PhotoRejected("That file isn't a photo we can read. Choose a JPEG, PNG, HEIC or WebP photo.") from error


def missing(bucket: storage.Storage, keys: Iterable[str]) -> list[str]:
    return [key for key in keys if bucket.head(key) is None]


def promote(bucket: storage.Storage, order_id: str, photo_ids: Iterable[str]) -> None:
    """Give an order its own copies of its photos, kept until it is paid (retention.ORDER_PHOTOS)."""
    for photo_id in photo_ids:
        bucket.copy(upload_key(photo_id), order_key(order_id, photo_id))


def _checked(photo_id: str) -> str:
    if not isinstance(photo_id, str) or not ID.match(photo_id):
        raise ValueError(f"not a photo id: {photo_id!r}")
    return photo_id


def _flatten(image: Image.Image) -> Image.Image:
    """A photo with transparency goes onto white; everything else just becomes RGB."""
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        white = Image.new("RGB", rgba.size, (255, 255, 255))
        white.paste(rgba, mask=rgba.getchannel("A"))
        return white
    return image.convert("RGB") if image.mode != "RGB" else image


def _to_srgb(image: Image.Image, icc: bytes | None) -> Image.Image:
    """Phones shoot in wide-gamut color; printed without its profile it would look dull. Convert it to sRGB."""
    if not icc:
        return image
    try:
        source = ImageCms.ImageCmsProfile(BytesIO(icc))
        return ImageCms.profileToProfile(image, source, ImageCms.createProfile("sRGB"), outputMode="RGB")
    except (ImageCms.PyCMSError, OSError, ValueError):
        return image  # an unreadable profile: keep the pixels as they are rather than refuse the photo


def _register_heif() -> None:
    global _heif_ready
    if not _heif_ready:
        from pillow_heif import register_heif_opener

        register_heif_opener()
        _heif_ready = True
