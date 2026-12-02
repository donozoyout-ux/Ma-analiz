"""Offline contract: no network, SQL, production R2, cron or secret access."""
from copy import deepcopy
from hashlib import sha256

import pytest

from app.jobs.daily_analysis_snapshot import read_snapshot, save_snapshot, snapshot_key
from app.storage.r2 import InMemoryObjectStore


def sample():
    return {
        "league": "en.pl", "season": "2026-2027", "day": "2026-12-03",
        "home_team": "Hull City AFC", "away_team": "Nottingham Forest FC",
        "model_version": "descriptive-v1",
        "permission_reference": "https://example.invalid/explicit-grant",
        "evidence": {
            "status": "VERIFIED", "reuse_grant": "APPROVED",
            "observed_before_cutoff": True, "verified_archive_sha256": "a"*64,
        },
        "analysis": {"status": "ANALYZED", "sample_size": 10,
                     "limitations": ["SYNTHETIC_TEST_ONLY"]},
    }


def test_daily_snapshot_requires_separate_write_approval():
    store = InMemoryObjectStore()
    with pytest.raises(PermissionError, match="WRITE_NOT_APPROVED"):
        save_snapshot(store, sample())
    assert not store.list_objects("analysis-snapshots/")


@pytest.mark.parametrize("field,value", [
    ("league", "unknown"), ("season", "2025-2026"), ("day", "not-a-day"),
    ("permission_reference", ""), ("home_team", ""),
])
def test_invalid_identity_never_writes(field, value):
    entry = sample()
    entry[field] = value
    with pytest.raises(ValueError):
        save_snapshot(InMemoryObjectStore(), entry, authorized=True)


def test_source_evidence_and_reuse_required():
    for patch in ({"status": "NOT_VERIFIED"}, {"reuse_grant": "NOT_VERIFIED"},
                  {"observed_before_cutoff": False},
                  {"verified_archive_sha256": "not-a-sha"}):
        entry = sample()
        entry["evidence"].update(patch)
        with pytest.raises(ValueError):
            save_snapshot(InMemoryObjectStore(), entry, authorized=True)


def test_immutable_snapshot_and_readback():
    store = InMemoryObjectStore()
    entry = sample()
    first = save_snapshot(store, entry, authorized=True)
    assert first["status"] == "ARCHIVED"
    assert first["key"] == snapshot_key(entry)
    assert read_snapshot(store, first["key"], first["sha256"]) == entry
    again = save_snapshot(store, entry, authorized=True)
    assert again["status"] == "IDEMPOTENT_REUSED"
    assert again["sha256"] == first["sha256"]
    assert len(store.list_objects("analysis-snapshots/")) == 1


def test_conflict_cannot_overwrite_old_snapshot():
    store = InMemoryObjectStore()
    entry = sample()
    first = save_snapshot(store, entry, authorized=True)
    conflicting = deepcopy(entry)
    conflicting["analysis"]["sample_size"] = 12
    with pytest.raises(RuntimeError, match="SNAPSHOT_CONFLICT"):
        save_snapshot(store, conflicting, authorized=True)
    assert read_snapshot(store, first["key"], first["sha256"]) == entry


def test_corrupted_snapshot_read_fails():
    store = InMemoryObjectStore()
    entry = sample()
    first = save_snapshot(store, entry, authorized=True)
    store.put_object(first["key"], b"corrupt", content_type="application/json")
    with pytest.raises(RuntimeError, match="CHECKSUM_MISMATCH"):
        read_snapshot(store, first["key"], first["sha256"])
