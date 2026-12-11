"""Read and reconcile approved V6 historical inputs without writing to R2."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from functools import partial
import json
import re
from threading import local

from botocore.config import Config

from app.api.european_league_r2 import read_season
from app.archive import v6_cc0
from app.archive.v6_daily_records import ROOT, read_final
from app.archive.bzzoiro_reader import read_r2_bzzoiro_archive
from app.archive.team_identity import resolve_verified_team_id
from app.jobs.archive_inventory import read_legacy
from app.jobs.european_league_r2 import BUCKET, LEAGUES, source_block, source_for
from app.jobs.v511_inventory import norm, pair
from app.storage.r2 import R2ObjectStore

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


def merge(rows, *, protected=0):
    """Use two exact identity keys, each independent of home/away orientation."""
    indexed = {}
    accepted = []
    disputed = set()
    duplicates = conflicts = 0
    for row in rows:
        prefix = (row["league"], row["date"])
        names = tuple(norm(row[f"{side}_team"]) for side in ("home", "away"))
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
            norm(previous["home_team"]), norm(previous["away_team"])) == names
        if (len(matches) != 1 or not ordered or previous["date"] != row["date"]
                or previous["league"] != row["league"]
                or (previous["home_score"], previous["away_score"]) != (row["home_score"], row["away_score"])):
            conflicts += 1
            disputed.update(i for i in matches if i >= protected)
        elif row["score_source"] == "V6_VERIFIED_FINAL":
            previous["field_evidence_json"] = row["field_evidence_json"]
        # The first source owns the observation when the scores agree.
        if len(matches) == 1:
            for key in keys:
                indexed.setdefault(key, index)
    return [row for index, row in enumerate(accepted) if index not in disputed], duplicates, conflicts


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


def load_archive():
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
        # The independent final archive grows under its own prefix. Each
        # completed manifest is reverified on the next hourly snapshot.
        independent = []
        for season in SEASONS:
            for obj in store.list_objects(f"{ROOT}archive/season={season}/league=de.bl1/"):
                if not obj.key.endswith(".json"):
                    continue
                verified = read_final(store, obj.key)
                row = project({**verified, "regulation": verified["score"]}, "V6_VERIFIED_FINAL")
                row["field_evidence_json"] = json.dumps({"score": [{
                    "observed_at": verified["verified_at"], "regulation_verified": True,
                    "values": verified["score"]}]})
                independent.append(row)
        baseline, duplicates, conflicts = merge((*rows, *staged))
        if independent:
            scopes = {(row["league"], row["date"]) for row in independent}
            untouched, comparable = [], []
            for row in baseline:
                (comparable if (row["league"], row["date"]) in scopes else untouched).append(row)
            with_finals, overlap, new_conflicts = merge((*comparable, *independent), protected=len(comparable))
            baseline = untouched + with_finals
            duplicates += overlap
            conflicts += new_conflicts
        return baseline, {"cc0_rows": len(staged), "duplicates": duplicates,
                          "score_or_identity_conflicts": conflicts,
                        "quarantined_bzzoiro": quarantined, "sources": dict(Counter(r["score_source"] for r in baseline)),
                        "technical_licences": sorted({r["technical_licence"] for r in baseline if "technical_licence" in r})}
    finally:
        store.client.close()
