"""Read-only, SQL-free V0 archive and match analysis contract."""
from datetime import date, datetime
from threading import Lock
from hashlib import sha256
from os import getenv
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from botocore.config import Config
from fastapi import APIRouter, HTTPException, Query

from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.daily_prediction import nearby_fixtures
from app.api.r2_daily_bulletin import DOMESTIC_LEAGUES
from app.archive.bzzoiro_reader import bzzoiro_manifest_r2_key, read_r2_bzzoiro_archive
from app.archive.team_identity import resolve_verified_team_id
from app.core.config import get_settings
from app.jobs.european_league_r2 import BUCKET, source_block
from app.storage import v6610
from app.archive import v72_views
from app.api import public_views
from app.api.cup_fixture_display import approved as approved_cup, extend_report
from app.archive.versioned_archive import CUPS
from app.storage.r2 import R2ObjectStore
from app.storage.r2_daily import canonical
from local_archive import archive as load_local_parquet, profile, PIN, FIELDS

router = APIRouter(tags=["Verified archive"])
ISTANBUL = ZoneInfo("Europe/Istanbul")
SEASONS = ("2024-2025", "2025-2026", "2026-2027")
_CACHE = VerifiedReadCache(ttl_seconds=60, max_entries=2)


class ReadOnlyArchive:
    """Expose only bounded HEAD/GET operations to the existing manifest reader."""
    def __init__(self, store):
        self.store = store

    def get_object(self, key):
        return self.store.get_object_bounded(key, 16 * 1024 * 1024)


def _r2_archive(usage=None):
    settings = get_settings()
    if not settings.r2_configured:
        raise HTTPException(503, "R2_NOT_CONFIGURED")
    store = R2ObjectStore(settings=settings, client_config=Config(
        connect_timeout=20 if getenv("MA_ANALIZ_R2_READ_ONLY") == "1" else 3,
        read_timeout=30 if getenv("MA_ANALIZ_R2_READ_ONLY") == "1" else 5, retries={"total_max_attempts": 2 if getenv("MA_ANALIZ_R2_READ_ONLY") == "1" else 1}))
    try:
        if store.bucket != BUCKET:
            raise ValueError("R2_BUCKET_MISMATCH")
        matches, parts, identities = {}, [], set()
        reader = ReadOnlyArchive(store)
        snapshot = None
        if v6610.enabled():
            scopes = [(league, season) for season in SEASONS for league in DOMESTIC_LEAGUES
                      if not source_block(league, season)]
            snapshot = v6610.load_history(store.client, scopes, usage)
        for season in SEASONS:
            for league in DOMESTIC_LEAGUES:
                reason = source_block(league, season)
                part = {"league": league, "season": season, "counts": {},
                        "updated": None, "blocked": bool(reason)}
                if reason:
                    parts.append({**part, "status": reason})
                    continue
                if snapshot is None and store.head_object(bzzoiro_manifest_r2_key(league, season)) is None:
                    parts.append({**part, "status": "MANIFEST_MISSING"})
                    continue
                result = snapshot[league, season] if snapshot is not None else read_r2_bzzoiro_archive(reader, league, season)
                if result.quarantined:
                    raise ValueError("PARTITION_CONFLICT")
                rows = [r for r in result.rows if r["status"] == "FINISHED" and r["regulation"] is not None]
                parts.append({**part, "status": "MANIFEST_VERIFIED", "sha256": result.sha256,
                              "counts": {k: sum(r[k] is not None for r in rows) for k in FIELDS},
                              "updated": max((r["observed_at"] for r in rows if r["observed_at"]), default=None)})
                for row in rows:
                    uid = str(uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{row['provider_match_id']}"))
                    identity = (league, row["date"], row["home_provider_team_id"], row["away_provider_team_id"])
                    if uid in matches or identity in identities:
                        raise ValueError("DUPLICATE_FIXTURE")
                    matches[uid] = row
                    identities.add(identity)
        if not matches:
            raise HTTPException(503, "NO_VERIFIED_R2_HISTORY")
        # Fingerprint the verified partition checksums; not an independent source certificate.
        manifest = sha256(canonical([{"league": p["league"], "season": p["season"], "sha256": p["sha256"]}
                                    for p in parts if p.get("sha256")])).hexdigest()
        if snapshot is not None and (manifest != v6610.HISTORY_SHA or len(matches) != 5264):
            raise ValueError("HISTORY_PIN")
        return matches, parts, manifest, "R2_MANIFEST_VERIFIED"
    finally:
        store.client.close()


_archive_lock = Lock()
_pinned = None


def _load():
    global _pinned
    # The production manifest hash is fixed for this release. Handlers only read it.
    if v6610.enabled() and getenv("MA_ANALIZ_R2_READ_ONLY") == "1":
        with _archive_lock:
            if _pinned is None:
                _pinned = _r2_archive()
            return _pinned
    if v6610.enabled():
        return _CACHE.get(("v6610",), _r2_archive)
    root = getenv("MA_ANALIZ_LOCAL_ARCHIVE_ROOT")
    if root:
        if get_settings().app_env == "production":
            raise HTTPException(503, "LOCAL_ARCHIVE_DISABLED_IN_PRODUCTION")
        def local():
            matches, parts = load_local_parquet(Path(root))
            return {str(k): v for k, v in matches.items()}, parts, PIN, "VERIFIED_LOCAL_PARQUET"
        return _CACHE.get(("local", root), local)
    return _CACHE.get(("r2",), _r2_archive)


def archive_data():
    try:
        return _load()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "ARCHIVE_INTEGRITY_OR_ACCESS_FAILED") from None


def _candidate():
    pin = getenv("MA_ANALIZ_V72_MANIFEST_SHA")
    if pin:
        from app.api.routes import _archive
        return _archive(pin)


@router.get("/local-archive/status")
def local_archive_status():
    if a := _candidate():
        return dict(status="V72_PINNED", storage_mode="R2_ONLY", verified=True,
                    matches=len(v72_views.index(a)), manifest=a.pin, partitions=v72_views.summary(a))
    try:
        matches, parts, manifest, source = archive_data()
    except HTTPException as exc:
        return {"status": exc.detail, "storage_mode": "R2_ONLY", "verified": False}
    return {"status": source, "reader": source, "storage_mode": "R2_ONLY", "verified": True,
            "matches": len(matches), "manifest": manifest,
            "partial": any(not p.get("blocked") and p.get("status") == "MANIFEST_MISSING" for p in parts),
            "partitions": parts}


@router.get("/local-archive")
def local_archive(league: str = "", season: str = "", team: str = "", day: str = ""):
    if a := _candidate():
        if any(len(v)>100 for v in (league,season,team,day)):
            raise HTTPException(422, "INVALID_FILTER")
        # The pinned v72 archive is licence-scope validated at load (scope());
        # tr.1 2026-27 is included under the account-holder-approved Bzzoiro
        # licence (issue #201). The raw-partition path below still enforces
        # source_block via the parts' blocked flags.
        return v72_views.listing(a,league,season,team,day)
    matches, parts, manifest, source = archive_data()
    if any(p.get("blocked") and p["league"] == league and p["season"] == season for p in parts):
        raise HTTPException(403, "BLOCKED_SOURCE_LICENSE")
    items = []
    for uid, row in matches.items():
        if (league and row["league"] != league or season and row["season"] != season
                or day and row["date"] != day):
            continue
        if team.casefold() not in (row["home_team"] + " " + row["away_team"]).casefold():
            continue
        items.append({"id": uid, **{k: row[k] for k in ("league", "date", "home_team", "away_team",
                      "kickoff_utc", "regulation", "provider_match_id")}})
    items.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    return {"items": items[:60], "total": len(items), "partitions": parts, "manifest": manifest, "source": source}


@router.get("/local-archive/leagues/{league_id}")
def local_archive_league(league_id: str, day: date | None = None):
    if league_id not in DOMESTIC_LEAGUES:
        raise HTTPException(422, "LEAGUE_NOT_SUPPORTED")
    now = datetime.now(ISTANBUL)
    day = day or now.date()
    report = nearby_fixtures(day, now)
    return {"league_id": league_id, "day": day.isoformat(),
            "matches": [r for r in report["matches"] if r["league_id"] == league_id],
            "failures": report["failures"], "blocked_leagues": report["blocked_leagues"]}


def visible_archive_match(match_id):
    # Only the fixed, unfiltered list rendered by V0 can authorize archive detail.
    if not any(item["id"] == match_id for item in local_archive()["items"]):
        raise HTTPException(404, "MATCH_NOT_FOUND")
    if a := _candidate():
        i,j,_ = v72_views.index(a)[match_id]
        return a.partition(i)[j]
    return archive_data()[0][match_id]


def _display_profile(rows, target, side, now, *, bzzoiro=False):
    """Attach only the selected team's identification media, never a bulk ID list."""
    result = profile(rows, target, side, now)
    pid = target.get(side + "_provider_team_id")
    if bzzoiro and type(pid) is int and 0 < pid <= 2**31 - 1:
        result["logo_url"] = f"https://sports.bzzoiro.com/img/team/{pid}/"
    # Normalize technical statistics: fill missing with None (to distinguish from real 0)
    for side_key in ("home", "away"):
        t = target.get(side_key, {})
        for field in ("corners", "first_half_corners", "yellow_cards", "red_cards"):
            val = t.get(field)
            # Keep real 0 values, convert missing None to a sentinel -1
            # (caller must check for -1 meaning "missing data")
            if val is None:
                t[field] = -1  # sentinel: missing, not zero
    return result


@router.get("/local-archive/{match_id}")
def local_archive_match(match_id: str, day: date | None = Query(None)):
    now = datetime.now(ISTANBUL)
    a = _candidate()
    if day is None and public_views.enabled():
        visible_archive_match(match_id)
    if day is None and a:
        entry = v72_views.index(a).get(match_id)
        if not entry:
            raise HTTPException(404, "MATCH_NOT_FOUND")
        i,j,_ = entry
        target = v72_views.adapt(a.partition(i)[j])
        rows = list(v72_views.related(a,target))
        return dict(analysis=None,id=match_id,day=target["date"],source="BZZOIRO_V72",manifest=a.pin,
                    analysis_kind="RETROSPECTIVE_STATISTICS_NOT_PREMATCH_PUBLICATION",
                    teams=[_display_profile(rows,target,s,now,bzzoiro=True) for s in ("home","away")])
    if a:
        matches, manifest, source = {}, a.pin, "BZZOIRO_V72"
    else:
        matches, _, manifest, source = archive_data()
    analysis = None
    if day is None:
        target = matches.get(match_id)
        if target is None:
            raise HTTPException(404, "MATCH_NOT_FOUND")
    else:
        report = nearby_fixtures(day, now)
        if not any(r["id"] == match_id for r in report["matches"]):
            report = extend_report(report, day, now)
        selected = [r for r in report["matches"] if r["id"] == match_id and r["date"] == day.isoformat()
                    and not r.get("schedule_conflict")]
        if len(selected) != 1:
            raise HTTPException(404, "VERIFIED_FIXTURE_NOT_FOUND")
        fixture = selected[0]
        league = fixture["league_id"]
        if league in CUPS or league not in DOMESTIC_LEAGUES:
            # Cups and the V10.8 Bzzoiro feed-scope leagues share one identity gate:
            # approved() re-validates licence scope, provider IDs and the Istanbul day.
            if not v6610.enabled() or not approved_cup(fixture):
                raise HTTPException(403, "BLOCKED_SOURCE_SCOPE")
        elif source_block(league, fixture["season"]):
            raise HTTPException(403, "BLOCKED_SOURCE_SCOPE")
        target = {"league": league, "date": day.isoformat()}
        for side in ("home", "away"):
            name = fixture[side + "_team"]
            native = fixture.get(side+"_provider_team_id")
            if v6610.enabled() and fixture.get("source") == "bzzoiro" and native:
                target[side+"_provider_team_id"] = native
                target[side+"_team"] = name
                continue
            if a:
                raise HTTPException(409, "TEAM_ID_UNAVAILABLE")
            verified = resolve_verified_team_id(league, name)
            ids = {r[pos + "_provider_team_id"] for r in matches.values()
                   for pos in ("home", "away") if r["league"] == league
                   and r[pos + "_team"].casefold() == name.casefold()}
            if verified is not None:
                ids.add(verified)
            if len(ids) != 1 or None in ids:
                raise HTTPException(409, "TEAM_ID_UNAVAILABLE")
            target[side + "_provider_team_id"] = ids.pop()
            target[side + "_team"] = name
        if target["home_provider_team_id"] == target["away_provider_team_id"]:
            raise HTTPException(409, "AMBIGUOUS_TEAM")
        if v6610.enabled() and league not in CUPS:
            from app.analysis.complete import resolve
            from app.jobs.v6610_daily import web_state
            state = web_state()
            saved = state["predictions"].get(match_id)
            analysis = state.get("analyses", {}).get(match_id)
            if analysis and (analysis["kickoff"] != fixture["kickoff_time"] or
                             fixture["status"] in {"POSTPONED", "UNCONFIRMED", "CANCELLED", "REPLACED"}):
                analysis = None
            if not a and "analyses" not in state and getenv("MA_ANALIZ_WORKER_STATE"):
                analysis = resolve(fixture, saved, matches.values(), manifest)
            if analysis:
                forecast = saved["payload"]["forecast"]
                analysis = dict(analysis, original_manifest=forecast["archive_sha256"],
                                model_version=forecast["model"], model_sha256=forecast["model_sha256"],
                                technical_manifest=v6610.HISTORY_SHA if a else manifest)
    rows = list(v72_views.related(a, target)) if a else matches.values()
    from app.api.v741_odds_view import view as odds_view
    # Provider team IDs here are always verified Bzzoiro identities: the day path
    # takes them from the bzzoiro fixture or resolve_verified_team_id(), and the
    # unpinning archive path from the R2 Bzzoiro manifest rows. _display_profile
    # still re-validates the integer range before attaching the identification URL.
    return {"odds_history": odds_view(fixture) if day is not None and fixture["league_id"] not in CUPS else {"status":"NO_OBSERVATIONS","observations":[]}, "analysis": analysis, "id": match_id, "day": target["date"], "source": source, "manifest": manifest,
            "analysis_kind": "RETROSPECTIVE_STATISTICS_NOT_PREMATCH_PUBLICATION",
            "teams": [_display_profile(rows, target, side, now, bzzoiro=True) for side in ("home", "away")]}
