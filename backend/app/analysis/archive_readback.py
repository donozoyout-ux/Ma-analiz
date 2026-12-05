"""Verified R2 rows and observation times for downstream analysis consumers."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from time import monotonic

from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.european_league_r2 import observed_at, read_season
from app.jobs.archive_inventory import has_legacy_archive, match_key, merge_archives, read_legacy
from app.jobs.european_league_r2 import BUCKET, SEASONS, digest, prefix_for, source_block, source_for, source_versions

_MANIFESTS = VerifiedReadCache(ttl_seconds=30, max_entries=32)
_SEASON_ROWS = VerifiedReadCache(ttl_seconds=30, max_entries=32)
# Cap requested manifest objects, with all revisions of selected dates included.
ONLINE_PARTITIONS = (18, 5, 3)


@dataclass
class HistoryIndex:
    rows: list[dict]
    scopes: list[dict]
    complete: bool


def archive_epoch():
    """A fixed refresh window prevents independent cache layers extending data freshness."""
    return int(monotonic() // 30)


def history_seasons(league, season):
    index = SEASONS.index(season)
    return tuple(scope for scope in reversed(SEASONS[max(0, index - 2):index + 1])
                 if not source_block(league, scope))


def source_revisions(league, season):
    return tuple((pin.revision, pin.url, pin.licence) for pin in source_versions(league, season))


class LegacyEvidence:
    """Keep the same immutable receipt used by the production readers."""

    def __init__(self, store, inventory=None, *, keep_hashes=False):
        self.store = store
        self.heads = {}
        self.hashes = {}
        self.keep_hashes = keep_hashes
        self.inventory = inventory

    def list_objects(self, prefix):
        if self.inventory is not None:
            return [item for item in self.inventory if item.key.startswith(prefix)]
        return self.store.list_objects(prefix)

    def head_object(self, key):
        if key not in self.heads:
            self.heads[key] = self.store.head_object(key)
        return self.heads[key]

    def get_object(self, key):
        if hasattr(self.store, "get_object_with_info"):
            body, info = self.store.get_object_with_info(key, 4 * 1024 * 1024)
            self.heads[key] = info
        else:
            info = self.head_object(key)
            if info is None:
                raise ValueError("LEGACY_OBJECT_MISSING")
            body = self.store.get_object(key)
        if len(body) != info.size:
            raise ValueError("LEGACY_OBJECT_SIZE_CHANGED")
        if self.keep_hashes:
            self.hashes[key] = digest(body)
        return body


def read_legacy_history(store, league, season, *, inventory=None, with_receipts=False):
    proof = LegacyEvidence(store, inventory, keep_hashes=with_receipts)
    rows = read_legacy(proof, league, season)
    stamp = observed_at(*proof.heads.values())
    evidence = ({"objects": sorted(proof.hashes.items()), "revision": source_for(league, season).revision,
                 "observed_at": stamp.isoformat() if stamp else None} if with_receipts else None)
    return [{**row, "observed_at": stamp, **({"history_proof": evidence} if with_receipts else {})} for row in rows]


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



def merge_scored_history(rows):
    """Keep the earliest proven observation for identical scores and reject conflicts."""
    by_match = {}
    by_id = {}
    for row in rows:
        if row["regulation"] is None:
            continue
        key = match_key(row)
        if by_id.setdefault(row["id"], key) != key:
            raise ValueError("HISTORY_MATCH_ID_CONFLICT")
        previous = by_match.get(key)
        if previous is not None and tuple(previous["regulation"]) != tuple(row["regulation"]):
            raise ValueError("HISTORY_SCORE_CONFLICT")
        stamp = row["observed_at"]
        if previous is None or (stamp is not None and (
                previous["observed_at"] is None or stamp < previous["observed_at"])):
            by_match[key] = row
    return sorted(by_match.values(), key=lambda row: (row["date"], row["id"]), reverse=True)


def read_prediction_history(reads, league, season, before, *, full=False, cached=True, catalog_loader=None,
                            with_receipts=False):
    """Index verified archives from the target season and up to two approved prior seasons."""
    history, coverage = [], []
    epoch = archive_epoch()
    for index, scope in enumerate(history_seasons(league, season)):
        source = source_for(league, scope)
        daily_prefix = prefix_for(source)
        prefix = daily_prefix + "/manifests/"
        bulk = has_legacy_archive(league, scope)
        listing_prefix = daily_prefix.removesuffix("daily") if bulk else prefix
        scope_key = (BUCKET, league, scope, source_revisions(league, scope), epoch)

        def list_manifests():
            return reads.list_objects(listing_prefix)

        items = _MANIFESTS.get(scope_key, list_manifests) if cached else list_manifests()
        dates = defaultdict(list)
        for item in (item for item in items if item.key.startswith(prefix)):
            day = date.fromisoformat(item.key[len(prefix):][:10])
            if day < before:
                dates[day].append(item)

        eligible_partitions = sum(map(len, dates.values()))
        remaining = eligible_partitions if full else ONLINE_PARTITIONS[index]
        scored_days = set()
        if index == 0 and not bulk and eligible_partitions > remaining and catalog_loader is not None:
            # The pinned catalog orders reads only. The model consumes verified R2 rows.
            try:
                _, fixtures = catalog_loader(source)
                scored_days = {row["date"] for row in fixtures if row["regulation"] is not None}
            except Exception:
                pass
        selected = []
        for day in sorted(dates, key=lambda day: (day.isoformat() in scored_days, day), reverse=True):
            if len(dates[day]) > remaining:
                break
            selected.extend(dates[day])
            remaining -= len(dates[day])

        receipt_keys = tuple((obj.key, obj.etag, obj.size, obj.last_modified) for obj in selected)

        def load_season():
            legacy = read_legacy_history(reads, league, scope, inventory=items, with_receipts=with_receipts) if bulk else []
            daily = read_season(reads, source, with_observation=True, with_receipt=with_receipts,
                                manifest_items=selected, parallel=8)
            return merge_scored_history(row for row in (*legacy, *daily) if row["date"] < before.isoformat())

        bulk_manifest_prefix = listing_prefix + "manifests/"
        bulk_receipts = tuple((item.key, item.etag, item.size, item.last_modified) for item in items
                              if bulk and item.key.startswith(bulk_manifest_prefix))
        key = (*scope_key, before.isoformat(), bulk_receipts, receipt_keys, with_receipts)
        rows = _SEASON_ROWS.get(key, load_season) if cached else load_season()
        coverage.append({"season": scope, "manifest_objects": eligible_partitions,
                         "verified_manifest_objects": len(selected), "scored_matches": len(rows),
                         "observation_proven": sum(row["observed_at"] is not None for row in rows)})
        history.extend(rows)
    return HistoryIndex(merge_scored_history(history), coverage, all(
        scope["manifest_objects"] == scope["verified_manifest_objects"] for scope in coverage))
