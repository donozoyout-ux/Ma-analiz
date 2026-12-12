"""Read and reconcile approved V6 historical inputs without writing to R2."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from functools import lru_cache, partial
from itertools import chain
import json
from os import getenv
import re
from threading import local

from botocore.config import Config

from app.api.european_league_r2 import read_season
from app.archive import v6_cc0, v6_daily
from app.archive.bzzoiro_reader import read_r2_bzzoiro_archive
from app.archive.team_identity import resolve_verified_team_id
from app.jobs.archive_inventory import read_legacy
from app.jobs.european_league_r2 import BUCKET, LEAGUES, source_block, source_for
from app.jobs.v511_inventory import norm, pair
from app.storage.r2 import ObjectInfo, R2ObjectStore

SEASONS = ("2024-2025", "2025-2026", "2026-2027")
BZZ_MANIFEST = re.compile(r"bzzoiro/archive/season=([^/]+)/league=([^/]+)/manifest\.json")


class ArchiveStore(R2ObjectStore):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._read = local()

    def get_object(self, key):
        body, self._read.info = self.get_object_with_info_bounded(key, 8_000_000)
        return body

    def head_object(self, key):
        info = getattr(self._read, "info", None)
        if info is not None and info.key == key:
            # Verify against the metadata returned with the very same bytes.
            self._read.info = None
            return info
        return super().head_object(key)

    def list_objects(self, prefix):
        return self.list_objects_bounded(prefix, 1000)


    def list_daily_objects(self, prefix, limit):
        paginator = self.client.get_paginator("list_objects_v2")
        entries = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            entries.extend(ObjectInfo(item["Key"], item["Size"]) for item in page.get("Contents", [])
                           if item["Key"].endswith(("/manifest.json", "/quarantine.json")))
            if len(entries) > 2 * limit:
                raise ValueError("V6_DAILY_MANIFEST_LIMIT")
        return entries


def team_identity(league, team, provider_id=None):
    known = resolve_verified_team_id(league, team, provider_id)
    return ("bzzoiro", known) if known is not None else ("name", norm(team))


def project(row, source):
    score = pair(row.get("regulation")) if source != "CC0_PACKAGE" else (row["home_score"], row["away_score"])
    if score is None:
        return None
    date.fromisoformat(row["date"])
    league = row["league"]
    result = {key: row[key] for key in ("date", "league", "season", "home_team", "away_team")}
    result.update(home_score=score[0], away_score=score[1], score_source=source, field_evidence_json="{}")
    for side in ("home", "away"):
        result[f"{side}_identity"] = json.dumps(team_identity(
            league, row[f"{side}_team"], row.get(f"{side}_provider_team_id") if source == "BZZOIRO" else None))
    if source == "BZZOIRO":
        result["provider_match_id"] = row["provider_match_id"]
        result["technical_licence"] = row["source_licence"]
        for field in v6_cc0.TECHNICAL:
            values = pair(row.get(field))
            if values is not None:
                result[f"home_{field}"], result[f"away_{field}"] = values
    return result


def merge(rows, *, protected_count=0):
    """Use two exact identity keys, each independent of home/away orientation."""
    indexed = {}
    normalize_name = lru_cache(maxsize=8192)(norm)
    accepted = []
    disputed = set()
    duplicates = conflicts = 0
    for row in rows:
        prefix = (row["league"], row["date"])
        names = tuple(normalize_name(row[f"{side}_team"]) for side in ("home", "away"))
        ids = tuple(row[f"{side}_identity"] for side in ("home", "away"))
        keys = [(*prefix, "name", *sorted(names)), (*prefix, "identity", *sorted(ids))]
        if "provider_match_id" in row:
            keys.append(("bzzoiro", row["provider_match_id"]))
        matches = {indexed[key] for key in keys if key in indexed}
        if not matches:
            index = len(accepted)
            accepted.append(row)
            indexed.update((key, index) for key in keys)
            continue
        duplicates += 1
        index = min(matches)
        previous = accepted[index]
        ordered = (previous["home_identity"], previous["away_identity"]) == ids or (
            normalize_name(previous["home_team"]), normalize_name(previous["away_team"])) == names
        if (len(matches) != 1 or not ordered or previous["date"] != row["date"]
                or previous["league"] != row["league"]
                or (previous["home_score"], previous["away_score"]) != (row["home_score"], row["away_score"])):
            conflicts += 1
            disputed.update(index for index in matches if index >= protected_count)
        # The first source owns the observation when the scores agree.
        if len(matches) == 1:
            for key in keys:
                indexed.setdefault(key, index)
    if disputed:
        accepted = [row for index, row in enumerate(accepted) if index not in disputed]
    return accepted, duplicates, conflicts


def _existing(store, bzz_scopes, scope):
    league, season = scope
    rows = []
    quarantined = 0
    if scope in bzz_scopes:
        provider = read_r2_bzzoiro_archive(store, league, season)
        quarantined = len(provider.quarantined)
        rows.extend(project(row, "BZZOIRO") for row in provider.rows)
    rows.extend(project(row, "R2_OPENFOOTBALL") for row in read_legacy(store, league, season))
    rows.extend(project(row, "R2_OPENFOOTBALL") for row in read_season(store, source_for(league, season)))
    return rows, quarantined


def load_archive(*, daily_store=None):
    store = ArchiveStore(client_config=Config(connect_timeout=4, read_timeout=8, max_pool_connections=8,
                                              retries={"total_max_attempts": 2}))
    try:
        if store.bucket != BUCKET:
            raise ValueError("V6_BUCKET_MISMATCH")
        bzz_scopes = set()
        for entry in store.list_objects("bzzoiro/archive/"):
            match = BZZ_MANIFEST.fullmatch(entry.key)
            if match:
                season, league = match.groups()
                bzz_scopes.add((league, season))
        scopes = [(league, season) for season in SEASONS for league in LEAGUES if not source_block(league, season)]
        with ThreadPoolExecutor(max_workers=8, thread_name_prefix="v6-r2") as executor:
            staged = v6_cc0.read_objects(store, v6_cc0.APPROVED_MANIFEST_SHA256,
                                         project=partial(project, source="CC0_PACKAGE"), executor=executor)
            existing = executor.map(partial(_existing, store, bzz_scopes), scopes)
            rows, quarantined = [], 0
            for partition, rejected in existing:
                rows.extend(row for row in partition if row is not None)
                quarantined += rejected
        cc0_rows = len(staged)
        merged, duplicates, conflicts = merge(chain(rows, staged))
        del rows, staged
        daily_count = daily_duplicates = daily_conflicts = 0
        daily_errors = Counter()
        if getenv("V6_DAILY_ARCHIVE_READ_ENABLED") == "1":
            additions = list(v6_daily.read_daily(daily_store or store, errors=daily_errors))
            daily_count = len(additions)
            if additions:
                merged, daily_duplicates, daily_conflicts = merge(chain(merged, additions), protected_count=len(merged))
        return merged, {"cc0_rows": cc0_rows, "daily_verified_rows": daily_count,
                        "daily_duplicates": daily_duplicates, "daily_conflicts": daily_conflicts,
                        "daily_errors": dict(daily_errors), "duplicates": duplicates, "score_or_identity_conflicts": conflicts,
                        "quarantined_bzzoiro": quarantined, "sources": dict(Counter(r["score_source"] for r in merged)),
                        "technical_licences": sorted({r["technical_licence"] for r in merged if "technical_licence" in r})}
    finally:
        store.client.close()
