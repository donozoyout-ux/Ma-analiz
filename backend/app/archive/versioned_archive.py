"""Versioned, SHA-256 verified historical archive reader.

Replaces the fixed HISTORY_SHA / APPROVED_MANIFEST_SHA256 hard dependency with a
small, auditable set of approved archive versions. Each version pins a manifest
SHA-256 and the match count it covers, so the reader can never silently drift
to an unapproved archive.

No writes to R2; read-only manifest + partition verification.
"""
from __future__ import annotations

from hashlib import sha256
from typing import Any

from app.archive.v6_cc0 import read_objects

# Approved archive versions. Each entry pins:
#   sha256   - SHA-256 of the archive manifest object in R2
#   match_count - number of matches the manifest covers (sanity check)
#   approved_at - ISO date the version was approved
KNOWN_VERSIONS: dict[str, dict[str, Any]] = {
    "v7.1.4": {
        "sha256": "e7ce7e1aa5b54b64d2abaef420bcf61502ab6703fdb21b73fa57054bb3e445f7",
        "match_count": 6472,
        "approved_at": "2026-12-13",
        "note": "V7.1.3 merged archive: 5,680 existing + 792 newly collected 2026-2027 matches, all referee names applied.",
    },
}


class VersionNotApproved(ValueError):
    """Raised when a requested archive version is not in KNOWN_VERSIONS."""


class VersionMismatch(ValueError):
    """Raised when the live manifest SHA-256 does not match the pinned version."""


def get_approved_sha(version: str = "v7.1.3") -> str:
    """Return the pinned manifest SHA-256 for ``version``."""
    if version not in KNOWN_VERSIONS:
        raise VersionNotApproved(
            f"VERSION_NOT_APPROVED: {version} is not in KNOWN_VERSIONS "
            f"({sorted(KNOWN_VERSIONS)})"
        )
    return KNOWN_VERSIONS[version]["sha256"]


def version_info(version: str = "v7.1.3") -> dict[str, Any]:
    """Return full info for ``version``."""
    if version not in KNOWN_VERSIONS:
        raise VersionNotApproved(
            f"VERSION_NOT_APPROVED: {version} is not in KNOWN_VERSIONS "
            f"({sorted(KNOWN_VERSIONS)})"
        )
    return dict(KNOWN_VERSIONS[version])


def read_approved(store: Any, version: str = "v7.1.3", **kwargs: Any) -> list[dict]:
    """Read the archive pinned to ``version`` from R2.

    Delegates to ``v6_cc0.read_objects`` with the pinned manifest SHA-256, so
    every partition is SHA-256 / size / row-count verified against the manifest.
    """
    expected_sha = get_approved_sha(version)
    return read_objects(store, expected_sha, **kwargs)
