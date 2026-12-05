from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

import boto3
from botocore.exceptions import ClientError

from app.core.config import get_settings


@dataclass(frozen=True)
class ObjectInfo:
    key: str
    size: int
    etag: str | None = None
    metadata: dict[str, str] | None = None
    last_modified: datetime | None = None
    timestamp_resolution_seconds: int = 0


def same_list_receipt(listed: ObjectInfo, response: ObjectInfo) -> bool:
    stamp = listed.last_modified
    if stamp is not None and response.timestamp_resolution_seconds:
        stamp = stamp.replace(microsecond=0)
    return (listed.size == response.size and stamp == response.last_modified
            and (not listed.etag or listed.etag == response.etag))


@dataclass(frozen=True)
class ParquetReceipt:
    key: str
    size: int
    row_count: int
    checksum: str


class ObjectStore(Protocol):
    def put_object_if_absent(self, key: str, body: bytes, *, content_type: str, metadata: dict[str, str] | None = None) -> None: ...
    def put_object(self, key: str, body: bytes, *, content_type: str, metadata: dict[str, str] | None = None) -> None: ...
    def get_object(self, key: str) -> bytes: ...
    def head_object(self, key: str) -> ObjectInfo | None: ...
    def delete_object(self, key: str) -> None: ...
    def list_objects(self, prefix: str = "") -> list[ObjectInfo]: ...
    def object_exists(self, key: str) -> bool: ...
    def put_parquet(self, key: str, rows: list[dict]) -> ParquetReceipt: ...
    def read_parquet(self, key: str) -> list[dict]: ...


class R2NotConfigured(RuntimeError):
    pass


def parquet_bytes(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq
    sink = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(rows), sink, compression="zstd")
    return sink.getvalue()


def parquet_row_count(payload: bytes) -> int:
    import pyarrow.parquet as pq
    return pq.read_metadata(io.BytesIO(payload)).num_rows


def parquet_rows(payload: bytes) -> list[dict]:
    import pyarrow.parquet as pq
    return pq.read_table(io.BytesIO(payload)).to_pylist()


class ParquetObjectStoreMixin:
    def put_parquet(self, key: str, rows: list[dict]) -> ParquetReceipt:
        if not rows:
            raise ValueError("Cannot archive an empty Parquet partition")
        payload = parquet_bytes(rows)
        checksum = hashlib.sha256(payload).hexdigest()
        existing = self.head_object(key)
        if existing and existing.size == len(payload):
            current = self.get_object(key)
            if (hashlib.sha256(current).hexdigest() == checksum
                    and parquet_row_count(current) == len(rows)):
                return ParquetReceipt(key, len(payload), len(rows), checksum)
        self.put_object(key, payload, content_type="application/vnd.apache.parquet", metadata={"sha256": checksum, "row-count": str(len(rows))})
        info = self.head_object(key)
        if info is None or info.size != len(payload):
            raise IOError("Parquet object size verification failed")
        actual = self.get_object(key)
        actual_checksum = hashlib.sha256(actual).hexdigest()
        actual_rows = parquet_row_count(actual)
        if actual_checksum != checksum:
            raise IOError("Parquet object checksum verification failed")
        if actual_rows != len(rows):
            raise IOError("Parquet object row-count verification failed")
        return ParquetReceipt(key, len(payload), actual_rows, actual_checksum)

    def read_parquet(self, key: str) -> list[dict]:
        return parquet_rows(self.get_object(key))


class R2ObjectStore(ParquetObjectStoreMixin):
    def __init__(self, *, settings=None, client_config=None, session_token=None) -> None:
        cfg = settings or get_settings()
        if not cfg.r2_configured:
            raise R2NotConfigured("R2_NOT_CONFIGURED")
        self.bucket = cfg.r2_bucket or ""
        self.client = boto3.client("s3", endpoint_url=cfg.r2_endpoint,
            aws_access_key_id=cfg.r2_access_key_id,
            aws_secret_access_key=cfg.r2_secret_access_key, region_name=cfg.r2_region,
            **({"aws_session_token": session_token} if session_token else {}),
            **({"config": client_config} if client_config is not None else {}))

    def put_object(self, key: str, body: bytes, *, content_type: str, metadata: dict[str, str] | None = None) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType=content_type, Metadata=metadata or {})

    def put_object_if_absent(self, key: str, body: bytes, *, content_type: str, metadata: dict[str, str] | None = None) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType=content_type,
                                   Metadata=metadata or {}, IfNoneMatch="*")
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 412:
                raise FileExistsError(key) from exc
            raise

    def get_object(self, key: str) -> bytes:
        body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def get_object_bounded(self, key: str, limit: int) -> bytes:
        return self.get_object_with_info(key, limit)[0]

    def get_object_with_info(self, key: str, limit: int) -> tuple[bytes, ObjectInfo]:
        """Read content and receipt headers from the same bounded GET."""
        if limit <= 0:
            raise ValueError("ARCHIVE_BYTE_BUDGET")
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        with response["Body"] as body:
            if response["ContentLength"] > limit:
                raise ValueError("ARCHIVE_BYTE_BUDGET")
            payload = body.read(limit + 1)
        if len(payload) > limit or len(payload) != response["ContentLength"]:
            raise ValueError("ARCHIVE_BYTE_BUDGET")
        return payload, ObjectInfo(key, response["ContentLength"], response.get("ETag"),
                                   response.get("Metadata", {}), response.get("LastModified"), timestamp_resolution_seconds=1)

    def list_objects_bounded(self, prefix: str, limit: int) -> list[ObjectInfo]:
        response = self.client.list_objects_v2(Bucket=self.bucket, Prefix=prefix, MaxKeys=limit)
        if response.get("IsTruncated"):
            raise ValueError("ARCHIVE_LIST_LIMIT")
        return [ObjectInfo(item["Key"], item["Size"], item.get("ETag"),
                           last_modified=item.get("LastModified")) for item in response.get("Contents", [])]

    def head_object(self, key: str) -> ObjectInfo | None:
        try:
            result = self.client.head_object(Bucket=self.bucket, Key=key)
            return ObjectInfo(key, result["ContentLength"], result.get("ETag"),
                              result.get("Metadata", {}), result.get("LastModified"))
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return None
            raise

    def delete_object(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def list_objects(self, prefix: str = "") -> list[ObjectInfo]:
        paginator = self.client.get_paginator("list_objects_v2")
        found = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            found.extend(ObjectInfo(item["Key"], item["Size"], item.get("ETag"),
                                    last_modified=item.get("LastModified"))
                         for item in page.get("Contents", []))
        return found

    def object_exists(self, key: str) -> bool:
        return self.head_object(key) is not None


class InMemoryObjectStore(ParquetObjectStoreMixin):
    """Explicit test/local adapter; never selected as a production fallback."""
    def __init__(self) -> None:
        self._objects: dict[str, tuple[bytes, str, dict[str, str]]] = {}
        self._last_modified: dict[str, datetime] = {}

    def put_object(self, key: str, body: bytes, *, content_type: str, metadata: dict[str, str] | None = None) -> None:
        self._objects[key] = (bytes(body), content_type, dict(metadata or {}))
        self._last_modified[key] = datetime.now(timezone.utc)

    def put_object_if_absent(self, key: str, body: bytes, *, content_type: str, metadata: dict[str, str] | None = None) -> None:
        if key in self._objects:
            raise FileExistsError(key)
        self.put_object(key, body, content_type=content_type, metadata=metadata)

    def get_object(self, key: str) -> bytes:
        try:
            return self._objects[key][0]
        except KeyError as exc:
            raise FileNotFoundError(key) from exc

    def head_object(self, key: str) -> ObjectInfo | None:
        item = self._objects.get(key)
        if item is None:
            return None
        payload, _, metadata = item
        return ObjectInfo(key, len(payload), hashlib.md5(payload).hexdigest(), metadata.copy(),
                          self._last_modified.get(key))

    def delete_object(self, key: str) -> None:
        self._objects.pop(key, None)
        self._last_modified.pop(key, None)

    def list_objects(self, prefix: str = "") -> list[ObjectInfo]:
        return [self.head_object(key) for key in sorted(self._objects) if key.startswith(prefix)]

    def get_object_bounded(self, key: str, limit: int) -> bytes:
        body = self.get_object(key)
        if limit <= 0 or len(body) > limit:
            raise ValueError("ARCHIVE_BYTE_BUDGET")
        return body

    def list_objects_bounded(self, prefix: str, limit: int) -> list[ObjectInfo]:
        objects = self.list_objects(prefix)
        if len(objects) > limit:
            raise ValueError("ARCHIVE_LIST_LIMIT")
        return objects

    def object_exists(self, key: str) -> bool:
        return key in self._objects
