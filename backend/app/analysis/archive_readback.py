"""Verified R2 rows and observation times for downstream analysis consumers."""
from hashlib import sha256
import json
from pathlib import Path
import re

from botocore.exceptions import ClientError

from app.api.european_league_r2 import observed_at, read_season
from app.archive.bzzoiro_reader import read_local_bzzoiro_archive, read_r2_bzzoiro_archive, team_key
from app.archive.team_identity import resolve_verified_team_id
from app.archive import v6_cc0
from app.jobs.archive_inventory import match_key, merge_archives, read_legacy
from app.jobs.european_league_r2 import LEAGUES, SEASONS, source_block, source_for

_AFFILIATION_TOKENS = re.compile(r"\b(?:fc|cf|sc|sv|ac|as|ssc|rcd|rc|ud|cd|sd|bk|fk|sk|if|ik|1\.)\b")


def canonical_team_alias(name: str) -> str:
    """Strip common club prefixes/suffixes only for cross-provider fixture matching."""
    cleaned = _AFFILIATION_TOKENS.sub(" ", team_key(name))
    return " ".join(cleaned.split()) or team_key(name)


def _is_not_found_error(exc: Exception) -> bool:
    if isinstance(exc, (KeyError, FileNotFoundError)):
        return True
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return status == 404 or code in {"NoSuchKey", "404"}
    return False


def _provider_ids_conflict(existing: dict, candidate: dict) -> bool:
    for field in ("home_provider_team_id", "away_provider_team_id"):
        a, b = existing.get(field), candidate.get(field)
        if a is not None and b is not None and a != b:
            return True
    return False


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


def merge_with_bzzoiro(base_rows: list[dict], bzzoiro_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Merge OpenFootball/lifecycle rows with Bzzoiro rows using verified identity matching.

    Keeps score ``observed_at`` and ``technical_observed_at`` strictly separate so new
    technical observations never inherit an older score timestamp. Quarantines conflicts.
    """
    quarantined: list[dict] = []
    quarantined_keys: set[tuple] = set()
    by_slot: dict[tuple, dict] = {}
    by_exact: dict[tuple[str, str, str], list[tuple]] = {}
    by_pid: dict[tuple[str, int, int], tuple] = {}
    by_fixture_pair: dict[tuple[str | None, str | None, int, int], list[tuple]] = {}

    for idx, row in enumerate(base_rows):
        slot = ("base", idx, row.get("id"))
        copy = dict(row)
        lg, se = copy.get("league"), copy.get("season")
        hp = resolve_verified_team_id(lg, copy["home_team"], copy.get("home_provider_team_id"))
        ap = resolve_verified_team_id(lg, copy["away_team"], copy.get("away_provider_team_id"))
        if hp is not None:
            copy["home_provider_team_id"] = hp
        if ap is not None:
            copy["away_provider_team_id"] = ap
        if copy.get("regulation") is not None and "score_source" not in copy:
            copy["score_source"] = copy.get("source_url") or "openfootball"

        exact = (copy["date"], team_key(copy["home_team"]), team_key(copy["away_team"]))
        by_slot[slot] = copy
        by_exact.setdefault(exact, []).append(slot)
        if isinstance(hp, int) and isinstance(ap, int):
            by_pid.setdefault((copy["date"], hp, ap), slot)
            by_fixture_pair.setdefault((lg, se, hp, ap), []).append(slot)

    for idx, bzz in enumerate(bzzoiro_rows):
        lg, se = bzz.get("league"), bzz.get("season")
        exact = (bzz["date"], team_key(bzz["home_team"]), team_key(bzz["away_team"]))
        hp = resolve_verified_team_id(lg, bzz["home_team"], bzz.get("home_provider_team_id"))
        ap = resolve_verified_team_id(lg, bzz["away_team"], bzz.get("away_provider_team_id"))
        pid_key = (bzz["date"], hp, ap) if isinstance(hp, int) and isinstance(ap, int) else None
        pair_key = (lg, se, hp, ap) if isinstance(hp, int) and isinstance(ap, int) else None

        if exact in quarantined_keys or (pid_key and pid_key in quarantined_keys):
            quarantined.append({"reason": "PERMANENTLY_QUARANTINED", "date": bzz["date"], "id": bzz.get("id")})
            continue

        # Match only via verified (date, home_pid, away_pid) or unambiguous exact normalized name.
        target_slot = by_pid.get(pid_key) if pid_key else None
        if target_slot is None:
            exact_cands = [s for s in by_exact.get(exact, []) if s in by_slot and not _provider_ids_conflict(by_slot[s], bzz)]
            if len(exact_cands) == 1:
                target_slot = exact_cands[0]

        # If same (league, season, home_pid, away_pid) exists on a different date, hold for review instead of auto-merging or duplicating.
        if target_slot is None and pair_key and pair_key in by_fixture_pair:
            other_slots = [s for s in by_fixture_pair[pair_key] if s in by_slot]
            if len(other_slots) == 1:
                other = by_slot[other_slots[0]]
                quarantined.append({
                    "reason": "DATE_MISMATCH_REVIEW",
                    "league": lg,
                    "season": se,
                    "home_provider_team_id": hp,
                    "away_provider_team_id": ap,
                    "base_date": other["date"],
                    "bzzoiro_date": bzz["date"],
                })
                quarantined_keys.add(exact)
                if pid_key:
                    quarantined_keys.add(pid_key)
                by_slot.pop(other_slots[0], None)
                continue

        if target_slot is None:
            slot = ("bzz", idx, bzz.get("id"))
            by_slot[slot] = {
                **bzz,
                "score_source": bzz.get("source_url") if bzz.get("regulation") is not None else None,
                "technical_source": bzz.get("source_url"),
                "technical_licence": bzz.get("source_licence"),
                "technical_observed_at": bzz.get("technical_observed_at") or bzz.get("observed_at"),
            }
            if pid_key:
                by_pid.setdefault(pid_key, slot)
            if pair_key:
                by_fixture_pair.setdefault(pair_key, []).append(slot)
            by_exact.setdefault(exact, []).append(slot)
            continue

        existing = by_slot[target_slot]
        existing_score = tuple(existing["regulation"]) if existing.get("regulation") is not None else None
        bzz_score = tuple(bzz["regulation"]) if bzz.get("regulation") is not None else None
        if existing_score is not None and bzz_score is not None and existing_score != bzz_score:
            quarantined.append({
                "reason": "CROSS_SOURCE_SCORE_CONFLICT",
                "date": bzz["date"],
                "home_team": existing["home_team"],
                "away_team": existing["away_team"],
                "existing_score": existing_score,
                "bzzoiro_score": bzz_score,
            })
            quarantined_keys.add(exact)
            if pid_key:
                quarantined_keys.add(pid_key)
            by_slot.pop(target_slot, None)
            continue

        merged = dict(existing)
        if merged.get("regulation") is None and bzz_score is not None:
            merged["regulation"] = bzz["regulation"]
            # Score observed_at MUST reflect the new score's actual observation time, never the unscored fixture's timestamp.
            merged["observed_at"] = bzz.get("observed_at")
            merged["score_source"] = bzz.get("source_url")

        tech_obs = bzz.get("technical_observed_at") or bzz.get("observed_at")
        has_tech = any(
            bzz.get(f) is not None
            for f in ("corners", "first_half_corners", "yellow_cards", "red_cards", "referee")
        )
        if has_tech and tech_obs is not None:
            merged["technical_observed_at"] = tech_obs
            merged["technical_source"] = bzz.get("source_url")
            merged["technical_licence"] = bzz.get("source_licence")

        for field in (
            "corners", "first_half_corners", "yellow_cards", "red_cards",
            "referee", "referee_id", "home_provider_team_id", "away_provider_team_id",
            "kickoff_utc", "competition_scope",
        ):
            if merged.get(field) is None and bzz.get(field) is not None:
                merged[field] = bzz[field]
        by_slot[target_slot] = merged

    merged_rows = sorted(by_slot.values(), key=lambda row: (row["date"], row["id"]))
    return merged_rows, quarantined



# Content-addressed UEFA TXT season checked during the V6 archive review.
UEFA_2024_MANIFEST = "73a4373cf514767d8c7e17e2a29cf01d5e691557cbb00da9290d0648cb29bfa9"


def read_verified_uefa_history(store, league, season):
    if (league, season) != ("uefa.cl", "2024-2025"):
        return []
    from app.jobs.v6_r2_legacy_review import uefa_txt

    prefix = f"season-bulk/openfootball/season={season}/league={league}"
    body = store.get_object_bounded(f"{prefix}/manifests/{UEFA_2024_MANIFEST}.json", 10_000)
    if sha256(body).hexdigest() != UEFA_2024_MANIFEST:
        raise ValueError("UEFA_MANIFEST_HASH")
    manifest = json.loads(body)
    if (manifest.get("league"), manifest.get("season"), manifest.get("licence")) != (league, season, "CC0-1.0"):
        raise ValueError("UEFA_MANIFEST_SCOPE")
    refs = (manifest["raw"], manifest["matches"])
    observations, _ = uefa_txt(store, manifest, {ref["key"]: ref["size"] for ref in refs}, prefix, league, season)
    return [{**row, "archive_evidence": "CC0_SOURCE_REPORTED", "source_licence": "CC0-1.0",
             "reported_score": values["score"], "regulation": None, "observed_at": None,
             "technical_observed_at": None} for _, values, _, row in observations]


def read_combined_archive(
    store,
    league: str,
    season: str,
    *,
    bzzoiro_local_dir: Path | None = None,
    include_bzzoiro_r2: bool = True,
    cc0_manifest_sha256: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """Read OpenFootball/lifecycle archive and enrich with Bzzoiro if available.

    Only missing (404/NoSuchKey) Bzzoiro partitions are treated as absent;
    integrity, checksum, license, or transport failures are raised explicitly.
    """
    if cc0_manifest_sha256 is not None and store is None:
        raise ValueError("CC0_STORE_REQUIRED")
    # The fixed catalog has no legacy daily source for some CC0 competitions.
    supported = league in LEAGUES and season in SEASONS and source_block(league, season) is None
    base_rows = (read_analysis_archive(store, league, season) if cc0_manifest_sha256 is None or supported
                 else read_legacy_history(store, league, season))
    if cc0_manifest_sha256 is not None:
        base_rows.extend(read_verified_uefa_history(store, league, season))
    bzz_rows: list[dict] = []
    quarantined: list[dict] = []
    if include_bzzoiro_r2 and store is not None and (cc0_manifest_sha256 is None or supported):
        try:
            res = read_r2_bzzoiro_archive(store, league, season)
            bzz_rows.extend(res.rows)
            quarantined.extend(res.quarantined)
        except Exception as exc:
            if not _is_not_found_error(exc):
                raise
    if not bzz_rows and bzzoiro_local_dir is not None and (cc0_manifest_sha256 is None or supported):
        res = read_local_bzzoiro_archive(bzzoiro_local_dir, league, season, respect_license_block=True)
        bzz_rows.extend(res.rows)
        quarantined.extend(res.quarantined)
    merged, cross_quarantined = merge_with_bzzoiro(base_rows, bzz_rows)
    if cc0_manifest_sha256 is not None:
        rows = v6_cc0.read_objects(store, cc0_manifest_sha256, scope=(league, season))
        # The existing sources may have quarantined a score conflict. A staged
        # observation cannot bring the held fixture back into the sample.
        merged = v6_cc0.add_candidates(merged, map(v6_cc0.as_observation, rows),
                                       seen_rows=(*base_rows, *bzz_rows))
        merged.sort(key=lambda row: (row["date"], row["id"]))
    return merged, [*quarantined, *cross_quarantined]
