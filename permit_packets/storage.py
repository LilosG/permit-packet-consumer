"""File storage: site photos and finished packets in a private Cloudflare R2 bucket, through the S3 API.

Nothing here is tied to the host: any S3-compatible bucket works by changing the four R2_* variables, and the app
can move from Vercel without touching this module. Files never pass through a function body on the way in or out.
Browsers upload straight to the bucket with a short-lived signed PUT URL and download with a short-lived signed GET
URL, so Vercel's 4.5 MB request and response limits never apply to a photo or a packet.

The bucket is private. Every key is built by `object_key`, under a retention prefix (see retention.py), from parts
the server chose, so a client never names a key. Storage is optional: when the R2_* variables are unset,
`configured()` is False and the features that need it stay off; nothing else changes.

Environment: R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET.
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import quote

from permit_packets.retention import RetentionClass

ENV_VARS = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")
UPLOAD_URL_SECONDS = 15 * 60  # long enough for a phone on a slow connection, short enough to be useless if leaked
DOWNLOAD_URL_SECONDS = 5 * 60  # a download link is made per click, so it only has to outlive the redirect
CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 30

_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_CONTENT_TYPE = re.compile(r"^[a-z]+/[a-z0-9.+-]+$")

# Browsers may PUT uploads to the bucket from these origins only (the bucket's CORS policy, applied by
# tools/apply_storage_rules.py). Downloads are plain navigations to a signed URL and need no CORS.
UPLOAD_ORIGINS = ("https://myelectricalpermit.com", "http://localhost:8000", "http://127.0.0.1:8000")


class StorageNotConfigured(RuntimeError):
    """Raised when storage is used while the R2_* variables are unset."""


@dataclass(frozen=True)
class StoredObject:
    key: str
    size: int
    content_type: str


def object_key(retention: RetentionClass, *parts: str) -> str:
    """The key for a file: the retention prefix, then each part. Parts are server-chosen ids and file names."""
    if not parts:
        raise ValueError("a key needs at least one part after the retention prefix")
    for part in parts:
        if not isinstance(part, str) or not _PART.match(part) or ".." in part:
            raise ValueError(f"unsafe key part: {part!r}")
    return retention.prefix + "/".join(parts)


def attachment_disposition(filename: str, inline: bool = False) -> str:
    """A Content-Disposition that saves (or, inline, shows) the file under this name in every browser (RFC 6266).

    A plain ASCII name goes in `filename` alone; any other name also gets the UTF-8 `filename*` form (RFC 5987),
    with an ASCII stand-in in `filename` for the few clients that ignore it."""
    ascii_name = unicodedata.normalize("NFKD", filename).encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", ascii_name).strip() or "download"
    kind = "inline" if inline else "attachment"
    if ascii_name == filename:
        return f'{kind}; filename="{filename}"'
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def failures() -> tuple[type[BaseException], ...]:
    """The errors a storage call raises when the bucket can't be reached or refuses: catch these, not Exception."""
    from botocore.exceptions import BotoCoreError, ClientError

    return BotoCoreError, ClientError


_MISSING = ("404", "NoSuchKey", "NotFound")  # the error codes S3 and R2 give for an object that isn't there


class Storage:
    """A private bucket. `client` is a boto3 S3 client; tests pass one bound to an in-process fake."""

    def __init__(self, client, bucket: str):
        self._client = client
        self.bucket = bucket

    def put(self, key: str, data: bytes, content_type: str) -> None:
        _check_content_type(content_type)
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get(self, key: str) -> bytes:
        response = self._client.get_object(Bucket=self.bucket, Key=key)
        with response["Body"] as body:
            return body.read()

    def get_or_none(self, key: str) -> bytes | None:
        """The object's bytes, or None when there is no such object."""
        from botocore.exceptions import ClientError

        try:
            return self.get(key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in _MISSING:
                return None
            raise

    def head(self, key: str) -> StoredObject | None:
        """The object's size and type, or None when there is no such object."""
        from botocore.exceptions import ClientError

        try:
            response = self._client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in _MISSING:
                return None
            raise
        return StoredObject(key, int(response["ContentLength"]), response.get("ContentType", ""))

    def copy(self, source_key: str, key: str) -> None:
        """Copy an object inside the bucket. The bytes never leave the bucket."""
        self._client.copy_object(Bucket=self.bucket, Key=key, CopySource={"Bucket": self.bucket, "Key": source_key},
                                 MetadataDirective="COPY")

    def delete(self, key: str) -> None:
        """Delete the object. Deleting a key that does not exist is not an error."""
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def upload_url(self, key: str, content_type: str, seconds: int = UPLOAD_URL_SECONDS) -> str:
        """A signed URL the browser PUTs one file to. The upload must send exactly this Content-Type.

        A signed PUT cannot cap the size, so whoever finalizes an upload checks it with `head` (and the file's
        bytes) before using it; an unused upload expires with the uploads prefix.
        """
        _check_content_type(content_type)
        return self._client.generate_presigned_url(
            "put_object", Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=seconds, HttpMethod="PUT",
        )

    def download_url(self, key: str, filename: str, content_type: str, seconds: int = DOWNLOAD_URL_SECONDS,
                     inline: bool = False) -> str:
        """A signed URL that downloads the object under `filename` (or, inline, opens it in the browser)."""
        _check_content_type(content_type)
        return self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key,
                    "ResponseContentDisposition": attachment_disposition(filename, inline),
                    "ResponseContentType": content_type, "ResponseCacheControl": "private, no-store"},
            ExpiresIn=seconds, HttpMethod="GET",
        )


def _check_content_type(content_type: str) -> None:
    if not _CONTENT_TYPE.match(content_type or ""):
        raise ValueError(f"not a content type: {content_type!r}")


def configured() -> bool:
    return all(os.environ.get(name, "").strip() for name in ENV_VARS)


def r2_client(account_id: str, access_key_id: str, secret_access_key: str):
    """A boto3 S3 client for R2, set up the way Cloudflare documents it."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        region_name="auto",
        config=Config(
            signature_version="s3v4",
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            read_timeout=READ_TIMEOUT_SECONDS,
            retries={"max_attempts": 3, "mode": "standard"},
            # R2 does not take every checksum the newest SDKs add by default; send them only when an API requires one.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


@lru_cache(maxsize=1)
def _from_env(account_id: str, access_key_id: str, secret_access_key: str, bucket: str) -> Storage:
    return Storage(r2_client(account_id, access_key_id, secret_access_key), bucket)


def active() -> Storage | None:
    """The configured bucket, or None when storage is not set up. The one way the app reaches storage."""
    return get_storage() if configured() else None


def get_storage() -> Storage:
    """The configured bucket. One client per set of credentials, reused across requests in a warm function."""
    if not configured():
        raise StorageNotConfigured("File storage is not set up: set " + ", ".join(ENV_VARS))
    return _from_env(*(os.environ[name].strip() for name in ENV_VARS))
