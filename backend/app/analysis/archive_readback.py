"""Verified R2 rows and observation times for downstream analysis consumers."""
from app.api.european_league_r2 import observed_at, read_season
from app.jobs.archive_inventory import match_key, merge_archives, read_legacy
from app.jobs.european_league_r2 import source_for


class LegacyEvidence:
    """Keep the same immutable receipt used by the production readers."""

    def __init__(self, store):
        self.store = store
        self.heads = {}

    def list_objects(self, prefix):
        return self.store.list_objects(prefix)

    def head_object(self, key):
        if key not in self.heads:
            self.heads[key] = self.store.head_object(key)
        return self.heads[key]

    def get_object(self, key):
        info = self.head_object(key)
        if info is None:
            raise ValueError("LEGACY_OBJECT_MISSING")
        body = self.store.get_object(key)
        if len(body) != info.size:
            raise ValueError("LEGACY_OBJECT_SIZE_CHANGED")
        return body


def read_legacy_history(store, league, season):
    proof = LegacyEvidence(store)
    rows = read_legacy(proof, league, season)
    stamp = observed_at(*proof.heads.values())
    return [{**row, "observed_at": stamp} for row in rows]


def read_analysis_archive(store, league, season, *, expected_raw_sha=None, before=None):
    source = source_for(league, season)
    legacy = read_legacy_history(store, league, season)
    daily = read_season(store, source, expected_raw_sha=expected_raw_sha, with_observation=True, before=before)
    if before is not None:
        legacy = [row for row in legacy if row["date"] < before.isoformat()]
    rows = merge_archives(legacy, daily)
    ids = {row["id"] for row in rows}
    if len(ids) != len(rows) or any(row["league"] != league or row["season"] != season for row in rows):
        raise ValueError("ANALYSIS_MATCH_SCOPE_OR_ID_CONFLICT")
    return sorted(rows, key=lambda row: (match_key(row), row["id"]))
