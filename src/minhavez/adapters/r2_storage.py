"""Private S3 / Cloudflare R2 ObjectStoragePort adapter with SHA-256 & 5-year retention."""

from __future__ import annotations

import re
from typing import Any, Protocol
from urllib.parse import urlparse

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError

from minhavez.domain.errors import (
    SourceAuthError,
    SourceUnavailableError,
    StorageIntegrityError,
)
from minhavez.domain.models import EditionMetadata
from minhavez.domain.segmentation import compute_sha256

DEFAULT_RETENTION_DAYS = 1825  # 5 years per docs/architecture/security-and-privacy.md
_BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


class _S3ClientProtocol(Protocol):
    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]: ...
    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]: ...
    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        Metadata: dict[str, str],
        **kwargs: Any,
    ) -> dict[str, Any]: ...


def _validate_object_key(object_key: str) -> str:
    cleaned = object_key.strip()
    if (
        not cleaned
        or cleaned.startswith("/")
        or "\\" in cleaned
        or any(ord(ch) < 32 for ch in cleaned)
        or ".." in cleaned.split("/")
    ):
        raise StorageIntegrityError(f"Invalid object_key escaping storage root: {object_key!r}")
    return cleaned


def _error_status_and_code(exc: ClientError) -> tuple[int, str]:
    resp = exc.response or {}
    meta = resp.get("ResponseMetadata") or {}
    err = resp.get("Error") or {}
    status = int(meta.get("HTTPStatusCode") or 0)
    code = str(err.get("Code") or "")
    return status, code


class R2ObjectStorage:
    """Private S3-compatible / Cloudflare R2 storage for raw official gazette editions."""

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        region_name: str = "auto",
        retention_days: int = DEFAULT_RETENTION_DAYS,
        timeout_seconds: float = 30.0,
        s3_client: _S3ClientProtocol | None = None,
    ) -> None:
        cleaned_access = access_key.strip()
        cleaned_secret = secret_key.strip()
        if (
            not cleaned_access
            or not cleaned_secret
            or cleaned_access.startswith("replace_with_")
            or cleaned_secret.startswith("replace_with_")
        ):
            raise SourceAuthError("Valid OBJECT_STORAGE_ACCESS_KEY and SECRET_KEY are required.")

        cleaned_bucket = bucket.strip()
        if not _BUCKET_RE.fullmatch(cleaned_bucket):
            raise StorageIntegrityError(f"Invalid S3/R2 bucket name: {bucket!r}")

        parsed = urlparse(endpoint_url.strip().rstrip("/"))
        host = (parsed.hostname or "").lower()
        if not host or parsed.username is not None or parsed.password is not None:
            raise SourceAuthError("R2 endpoint_url must specify a valid host without credentials.")
        if parsed.query or parsed.fragment:
            raise SourceAuthError("R2 endpoint_url must not contain query parameters or fragments.")
        is_local = host in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and is_local):
            raise SourceAuthError("R2 endpoint_url must use https:// (except localhost).")
        if retention_days < 1:
            raise ValueError("retention_days must be >= 1.")

        self._bucket = cleaned_bucket
        self._retention_days = retention_days
        if s3_client is not None:
            self._client: _S3ClientProtocol = s3_client
        else:
            self._client = boto3.client(
                "s3",
                endpoint_url=f"{parsed.scheme}://{parsed.netloc}",
                aws_access_key_id=cleaned_access,
                aws_secret_access_key=cleaned_secret,
                region_name=region_name,
                config=BotoConfig(
                    signature_version="s3v4",
                    connect_timeout=timeout_seconds,
                    read_timeout=timeout_seconds,
                    retries={"max_attempts": 2, "mode": "standard"},
                ),
            )

    def exists(self, object_key: str) -> bool:
        """Return True if the raw artifact already exists in private R2 storage."""
        key = _validate_object_key(object_key)
        return self._head_metadata(key) is not None

    def get_bytes(self, object_key: str) -> bytes:
        """Download raw bytes for `object_key` from private R2 storage."""
        key = _validate_object_key(object_key)
        try:
            resp = self._client.get_object(Bucket=self._bucket, Key=key)
            body = resp["Body"]
            raw = body.read()
            return raw if isinstance(raw, bytes) else bytes(raw)
        except ClientError as exc:
            status, code = _error_status_and_code(exc)
            if status == 404 or code in {"NoSuchKey", "NotFound", "404"}:
                raise FileNotFoundError(f"Object not found at {key!r}") from None
            if status in {401, 403}:
                raise SourceAuthError("R2 authentication/authorization rejected.") from None
            raise SourceUnavailableError(
                f"R2 get_object failed (HTTP {status or 'unknown'})."
            ) from None
        except BotoCoreError as exc:
            raise SourceUnavailableError(
                f"R2 transport error during get_object ({type(exc).__name__})."
            ) from None

    def put_if_absent(
        self,
        object_key: str,
        data: bytes,
        metadata: EditionMetadata,
    ) -> bool:
        """Persist raw bytes atomically once (`IfNoneMatch='*'`) and verify SHA-256."""
        key = _validate_object_key(object_key)
        actual_hash = compute_sha256(data)
        if actual_hash != metadata.content_hash:
            raise StorageIntegrityError(
                f"Payload SHA-256 {actual_hash} does not match metadata {metadata.content_hash}."
            )

        existing = self._head_metadata(key)
        if existing is not None:
            self._verify_remote_hash(key, existing, metadata.content_hash)
            return False

        obj_meta = {
            "sha256": metadata.content_hash,
            "retention_days": str(self._retention_days),
            "source_key": metadata.source_key,
            "section": metadata.section.value,
            "publication_date": metadata.publication_date.isoformat(),
        }
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=data,
                ContentType="application/zip",
                Metadata=obj_meta,
                IfNoneMatch="*",
            )
            return True
        except ClientError as exc:
            status, code = _error_status_and_code(exc)
            if status == 412 or code == "PreconditionFailed":
                # Concurrent worker committed first; verify SHA-256 of winning object.
                winner = self._head_metadata(key)
                if winner is None:
                    raise SourceUnavailableError(
                        "R2 returned 412 PreconditionFailed but object could not be read."
                    ) from None
                self._verify_remote_hash(key, winner, metadata.content_hash)
                return False
            if status in {401, 403}:
                raise SourceAuthError("R2 authentication/authorization rejected.") from None
            raise SourceUnavailableError(
                f"R2 put_object failed (HTTP {status or 'unknown'})."
            ) from None
        except BotoCoreError as exc:
            raise SourceUnavailableError(
                f"R2 transport error during put_object ({type(exc).__name__})."
            ) from None

    def _head_metadata(self, key: str) -> dict[str, str] | None:
        try:
            resp = self._client.head_object(Bucket=self._bucket, Key=key)
            raw_meta = resp.get("Metadata") or {}
            return {str(k).lower(): str(v) for k, v in raw_meta.items()}
        except ClientError as exc:
            status, code = _error_status_and_code(exc)
            if status == 404 or code in {"NoSuchKey", "NotFound", "404"}:
                return None
            if status in {401, 403}:
                raise SourceAuthError("R2 authentication/authorization rejected.") from None
            raise SourceUnavailableError(
                f"R2 head_object failed (HTTP {status or 'unknown'})."
            ) from None
        except BotoCoreError as exc:
            raise SourceUnavailableError(
                f"R2 transport error during head_object ({type(exc).__name__})."
            ) from None

    @staticmethod
    def _verify_remote_hash(key: str, meta: dict[str, str], expected_hash: str) -> None:
        remote_hash = meta.get("sha256", "").strip()
        if remote_hash != expected_hash:
            raise StorageIntegrityError(
                f"Archived object {key!r} hash mismatch ({remote_hash!r} != {expected_hash!r})."
            )
