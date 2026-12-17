"""Offline unit tests for S3/Cloudflare R2 private ObjectStoragePort adapter."""

from __future__ import annotations

import io
from datetime import date
from typing import Any

import pytest
from botocore.exceptions import BotoCoreError, ClientError

from minhavez.adapters.r2_storage import R2ObjectStorage
from minhavez.domain.errors import SourceAuthError, SourceUnavailableError, StorageIntegrityError
from minhavez.domain.models import EditionMetadata, GazetteSection
from minhavez.domain.segmentation import compute_sha256


def _client_error(code: str, http_status: int) -> ClientError:
    return ClientError(
        error_response={
            "Error": {"Code": code, "Message": code},
            "ResponseMetadata": {"HTTPStatusCode": http_status},
        },
        operation_name="S3Op",
    )


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.raise_412_once = False
        self.raise_503 = False

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        if self.raise_503:
            raise _client_error("ServiceUnavailable", 503)
        if Key not in self.objects:
            raise _client_error("404", 404)
        _, meta = self.objects[Key]
        return {"Metadata": dict(meta)}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        del Bucket
        if Key not in self.objects:
            raise _client_error("NoSuchKey", 404)
        data, _ = self.objects[Key]
        return {"Body": io.BytesIO(data)}

    def put_object(
        self, *, Bucket: str, Key: str, Body: bytes, Metadata: dict[str, str], **kwargs: Any
    ) -> dict[str, Any]:
        del Bucket, kwargs
        if self.raise_412_once:
            self.raise_412_once = False
            raise _client_error("PreconditionFailed", 412)
        self.objects[Key] = (Body, dict(Metadata))
        return {}


def _metadata(
    data: bytes, key: str = "dou_inlabs/2026/12/11/DO2/abc_2026-12-11-DO2.zip"
) -> EditionMetadata:
    return EditionMetadata(
        source_key="dou_inlabs",
        section=GazetteSection.DO2,
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou",
        object_key=key,
        content_hash=compute_sha256(data),
        size_bytes=len(data),
    )


def test_r2_storage_validates_credentials_endpoints_and_keys() -> None:
    fake = _FakeS3Client()
    with pytest.raises(SourceAuthError):
        R2ObjectStorage(
            bucket="minhavez-test",
            endpoint_url="https://r2.example.com",
            access_key="replace_with_r2_access_key",
            secret_key="secret",
            s3_client=fake,
        )

    with pytest.raises(SourceAuthError, match="https://"):
        R2ObjectStorage(
            bucket="minhavez-test",
            endpoint_url="http://r2.example.com",
            access_key="access-key",
            secret_key="secret-key",
            s3_client=fake,
        )

    # Local MinIO/S3 emulator on localhost is permitted over http://
    local_r2 = R2ObjectStorage(
        bucket="minhavez-test",
        endpoint_url="http://localhost:9000",
        access_key="local-key",
        secret_key="local-secret",
        s3_client=fake,
    )
    with pytest.raises(StorageIntegrityError):
        local_r2.exists("../escape.zip")
    with pytest.raises(StorageIntegrityError):
        local_r2.exists("/leading/slash.zip")


def test_r2_storage_put_if_absent_enforces_sha256_retention_and_idempotency() -> None:
    fake = _FakeS3Client()
    r2 = R2ObjectStorage(
        bucket="minhavez-test",
        endpoint_url="https://account.r2.cloudflarestorage.com",
        access_key="r2-key",
        secret_key="r2-secret",
        s3_client=fake,
    )

    payload = b"synthetic-dou-zip-bytes"
    meta = _metadata(payload)

    # First write succeeds and sets 5-year retention + sha256 metadata
    assert r2.put_if_absent(meta.object_key, payload, meta) is True
    assert r2.exists(meta.object_key) is True
    assert r2.get_bytes(meta.object_key) == payload
    stored_meta = fake.objects[meta.object_key][1]
    assert stored_meta["sha256"] == meta.content_hash
    assert stored_meta["retention_days"] == "1825"

    # Idempotent replay returns False without error
    assert r2.put_if_absent(meta.object_key, payload, meta) is False

    # Pre-write payload corruption raises StorageIntegrityError
    bad_meta = meta.model_copy(update={"content_hash": "0" * 64})
    with pytest.raises(StorageIntegrityError):
        r2.put_if_absent("dou_inlabs/2026/12/11/DO2/new.zip", payload, bad_meta)

    # Stored remote hash mismatch raises StorageIntegrityError
    fake.objects[meta.object_key] = (payload, {"sha256": "f" * 64})
    with pytest.raises(StorageIntegrityError):
        r2.put_if_absent(meta.object_key, payload, meta)


def test_r2_storage_handles_412_race_not_found_and_sanitized_errors() -> None:
    fake = _FakeS3Client()
    r2 = R2ObjectStorage(
        bucket="minhavez-test",
        endpoint_url="https://account.r2.cloudflarestorage.com",
        access_key="r2-key",
        secret_key="super-secret-value",
        s3_client=fake,
    )

    payload = b"race-bytes"
    meta = _metadata(payload, key="dou_inlabs/2026/12/11/DO2/race.zip")
    # Simulate another worker already committed the exact object before our Conditional Put
    fake.objects[meta.object_key] = (payload, {"sha256": meta.content_hash})
    # Force head miss -> 412 race -> verify matching remote hash
    orig_head = fake.head_object
    calls = {"n": 0}

    def head_miss_then_hit(*, Bucket: str, Key: str) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise _client_error("404", 404)
        return orig_head(Bucket=Bucket, Key=Key)

    fake.head_object = head_miss_then_hit  # type: ignore[method-assign]
    fake.raise_412_once = True

    assert r2.put_if_absent(meta.object_key, payload, meta) is False

    with pytest.raises(FileNotFoundError):
        r2.get_bytes("dou_inlabs/2026/12/11/DO2/missing.zip")

    fake.raise_503 = True
    with pytest.raises(SourceUnavailableError) as exc_info:
        r2.exists("dou_inlabs/2026/12/11/DO2/missing.zip")
    assert exc_info.value.__cause__ is None
    assert "super-secret-value" not in str(exc_info.value)


def test_r2_storage_hardening_and_all_error_branches() -> None:
    fake = _FakeS3Client()
    with pytest.raises(StorageIntegrityError, match="bucket"):
        R2ObjectStorage(
            bucket="INVALID_BUCKET!",
            endpoint_url="https://r2.example.com",
            access_key="k",
            secret_key="s",
            s3_client=fake,
        )
    with pytest.raises(ValueError, match="retention_days"):
        R2ObjectStorage(
            bucket="valid-bucket",
            endpoint_url="https://r2.example.com",
            access_key="k",
            secret_key="s",
            retention_days=0,
            s3_client=fake,
        )
    with pytest.raises(SourceAuthError):
        R2ObjectStorage(
            bucket="valid-bucket",
            endpoint_url="https://",
            access_key="k",
            secret_key="s",
            s3_client=fake,
        )
    with pytest.raises(SourceAuthError):
        R2ObjectStorage(
            bucket="valid-bucket",
            endpoint_url="https://user:pass@r2.example.com",
            access_key="k",
            secret_key="s",
            s3_client=fake,
        )

    class _ErrorS3:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
            del Bucket, Key
            raise self.exc

        def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
            del Bucket, Key
            raise self.exc

        def put_object(
            self,
            *,
            Bucket: str,
            Key: str,
            Body: bytes,
            Metadata: dict[str, str],
            **kwargs: Any,
        ) -> dict[str, Any]:
            del Bucket, Key, Body, Metadata, kwargs
            raise self.exc

    r2_auth = R2ObjectStorage(
        bucket="valid-bucket",
        endpoint_url="https://r2.example.com",
        access_key="k",
        secret_key="s",
        s3_client=_ErrorS3(_client_error("AccessDenied", 403)),
    )
    with pytest.raises(SourceAuthError):
        r2_auth.get_bytes("a/b.zip")

    r2_boto = R2ObjectStorage(
        bucket="valid-bucket",
        endpoint_url="https://r2.example.com",
        access_key="k",
        secret_key="s",
        s3_client=_ErrorS3(BotoCoreError()),
    )
    with pytest.raises(SourceUnavailableError) as boto_exc:
        r2_boto.exists("a/b.zip")
    assert boto_exc.value.__cause__ is None

    # 412 race where object disappears before winner head check -> SourceUnavailableError
    class _DisappearingRaceS3(_FakeS3Client):
        def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
            del Bucket, Key
            raise _client_error("404", 404)

    race_s3 = _DisappearingRaceS3()
    race_s3.raise_412_once = True
    r2_race = R2ObjectStorage(
        bucket="valid-bucket",
        endpoint_url="https://r2.example.com",
        access_key="k",
        secret_key="s",
        s3_client=race_s3,
    )
    payload = b"race"
    meta = _metadata(payload, key="a/race.zip")
    with pytest.raises(SourceUnavailableError):
        r2_race.put_if_absent(meta.object_key, payload, meta)

    # 412 race where winner object has wrong SHA-256 -> StorageIntegrityError
    fake_bad = _FakeS3Client()
    fake_bad.objects[meta.object_key] = (payload, {"sha256": "0" * 64})
    orig_bad_head = fake_bad.head_object
    step = {"n": 0}

    def miss_then_bad_head(*, Bucket: str, Key: str) -> dict[str, Any]:
        step["n"] += 1
        if step["n"] == 1:
            raise _client_error("404", 404)
        return orig_bad_head(Bucket=Bucket, Key=Key)

    fake_bad.head_object = miss_then_bad_head  # type: ignore[method-assign]
    fake_bad.raise_412_once = True
    r2_bad_race = R2ObjectStorage(
        bucket="valid-bucket",
        endpoint_url="https://r2.example.com",
        access_key="k",
        secret_key="s",
        s3_client=fake_bad,
    )
    with pytest.raises(StorageIntegrityError):
        r2_bad_race.put_if_absent(meta.object_key, payload, meta)
