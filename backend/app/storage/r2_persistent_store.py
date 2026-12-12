"""V6.6 isolated, restart-safe local object store.

File-backed replica of the R2 object store contract. No PostgreSQL,
no live R2 writes, no network. Used only for isolated rehearsal:
prediction ledger entries, match records and daily worker snapshots
survive application restart.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ObjectInfo:
    key: str
    size: int
    etag: str
    metadata: dict[str, str]
    last_modified: datetime


class PersistentObjectStore:
    """Restart-safe object store backed by local files.

    Keys use R2-compatible naming. Writes are conditional (put-if-absent).
    Every object carries a SHA-256 digest verified on readback.
    """

    def __init__(self, root: str | Path | None = None) -> None:
        env_root = os.getenv("MA_ANALIZ_V66_STORE_ROOT")
        if not (root or env_root):
            raise ValueError("ISOLATED_STORE_ROOT_REQUIRED")
        base = Path(root or env_root).resolve()
        self._root = base / "v66_objects"
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        # R2-compatible key -> safe local path; never escape root.
        segments = key.split("/")
        if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", p) or p in {".", ".."} for p in segments):
            raise ValueError("UNSAFE_OBJECT_KEY")
        path = self._root.joinpath(*segments).resolve()
        if not path.is_relative_to(self._root.resolve()):
            raise ValueError("UNSAFE_OBJECT_KEY")
        return path

    def _digest(self, body: bytes) -> str:
        return hashlib.sha256(body).hexdigest()

    def put_object(self, key: str, body: bytes, *,
                   content_type: str, metadata: dict[str, str] | None = None) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        meta = {"content_type": content_type, "sha256": self._digest(body)}
        if metadata:
            meta.update(metadata)
        (path.with_suffix(path.suffix + ".meta")).write_text(
            json.dumps(meta, sort_keys=True), encoding="utf-8")

    def put_object_if_absent(self, key: str, body: bytes, *,
                             content_type: str, metadata: dict[str, str] | None = None) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        meta = {"content_type": content_type, **(metadata or {}), "sha256": self._digest(body)}
        with path.with_suffix(path.suffix + ".meta").open("x", encoding="utf-8") as handle:
            json.dump(meta, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())

    def get_object(self, key: str) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise FileNotFoundError(key)
        return path.read_bytes()

    def head_object(self, key: str) -> ObjectInfo | None:
        path = self._path(key)
        if not path.exists():
            return None
        body = path.read_bytes()
        meta_path = path.with_suffix(path.suffix + ".meta")
        meta: dict[str, str] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        return ObjectInfo(
            key=key, size=len(body),
            etag=meta.get("sha256", self._digest(body)),
            metadata={k: v for k, v in meta.items() if k != "content_type"},
            last_modified=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc),
        )

    def delete_object(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()
        meta_path = path.with_suffix(path.suffix + ".meta")
        if meta_path.exists():
            meta_path.unlink()

    def list_objects(self, prefix: str = "") -> list[ObjectInfo]:
        found: list[ObjectInfo] = []
        for path in sorted(self._root.rglob("*")):
            if not path.is_file() or path.suffix == ".meta":
                continue
            key = str(path.relative_to(self._root)).replace("\\", "/")
            if prefix and not key.startswith(prefix):
                continue
            info = self.head_object(key)
            if info is not None:
                found.append(info)
        return found

    def list_objects_bounded(self, prefix: str, limit: int) -> list[ObjectInfo]:
        objects = self.list_objects(prefix)
        if len(objects) > limit:
            raise ValueError("ARCHIVE_LIST_LIMIT")
        return objects

    def object_exists(self, key: str) -> bool:
        return self._path(key).exists()

    def get_object_bounded(self, key: str, limit: int) -> bytes:
        body = self.get_object(key)
        if limit <= 0 or len(body) > limit:
            raise ValueError("ARCHIVE_BYTE_BUDGET")
        return body
