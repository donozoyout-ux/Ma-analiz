"""Explicit Istanbul two-day rehearsal. No scheduler registration or remote mutation."""
from argparse import ArgumentParser
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from io import StringIO
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx
from dotenv import dotenv_values
import pyarrow as pa
import pyarrow.parquet as pq

from app.analysis.v66_archive_forecast import build_forecast
from app.archive.bzzoiro_reader import (BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS,
                                        BZZOIRO_V110_LEAGUE_IDS, BZZOIRO_V110_SEASON_IDS)
from app.jobs.bzzoiro_fixture_preview import LICENCE, REFERENCE
from app.jobs.european_league_r2 import source_block
from app.jobs.v666_preflight import verified_local, check_remote, upload_plan
from app.providers.base import ProviderUnavailable
from app.providers.bzzoiro import BzzoiroProvider
from app.storage.r2 import R2ObjectStore
from app.storage.r2_daily import canonical, instant, prepare, IST
from app.storage.r2_persistent_store import PersistentObjectStore
from app.storage.r2_prediction_ledger import capture, read, performance, validate_probabilities
from local_archive import PIN

# V110 (account-holder request 2027-01-01): the European top-division and
# second-tier expansion joins the daily tick so its fixtures enter the signed
# saved state like the core leagues. The V10.8 display leagues intentionally
# stay live-read only: en.2/nl.1/be.1/tr.1 keep their calendar preview models,
# which the saved-state rows do not carry.
LEAGUES = {**BZZOIRO_LEAGUE_IDS, **BZZOIRO_V110_LEAGUE_IDS,
           "uefa.cl": "7", "uefa.el": "8", "uefa.ecl": "83"}
TECH = ("corners", "first_half_corners", "yellow_cards", "red_cards")
SIDES = ("home", "away")


def clock():
    return datetime.now(timezone.utc)


def halftime(raw):
    if raw.get("status", "").upper() != "FINISHED":
        return None
    pair = [raw.get(side+"_score_ht") for side in SIDES]
    if all(type(v) is int and type(raw.get(s+"_score")) is int
           and 0 <= v <= raw[s+"_score"] for s,v in zip(SIDES,pair)):
        return pair
    return None


def collect(provider, today, *, close_previous=False):
    days = [today, today + timedelta(days=1)]
    if close_previous:
        days.insert(0, today - timedelta(days=1))
    reports = {}
    seen = set()
    refs = {}
    for day in days:
        year = day.year - int(day.month < 7)
        season = f"{year}-{year+1}"
        blocked = [{"league_id": k, "reason": reason} for k in BZZOIRO_LEAGUE_IDS
                   if (reason := source_block(k, season))]
        reports[day] = dict(day=day.isoformat(), matches=[], failures=[], blocked_leagues=blocked)
    # Scope each query to one licensed competition, including the preceding UTC evening.
    for league, native in LEAGUES.items():
        if all(any(b["league_id"] == league for b in r["blocked_leagues"]) for r in reports.values()):
            continue
        page = provider.list_events(league_id=native, date_from=days[0]-timedelta(days=1),
                                    date_to=days[-1], limit=200)
        if page["next"] or page["count"] != len(page["results"]):
            raise ValueError("INCOMPLETE_FIXTURES")
        for raw in page["results"]:
            # No invented kickoff. The worker retains any previous fixture for review.
            if not raw.get("event_date") and str(raw.get("status")).upper() == "POSTPONED":
                continue
            kickoff = instant(raw["event_date"])
            day = kickoff.astimezone(IST).date()
            if day not in reports:
                continue
            year = day.year - int(day.month < 7)
            season = f"{year}-{year+1}"
            if league in BZZOIRO_LEAGUE_IDS and source_block(league, season):
                continue
            if league in BZZOIRO_V110_LEAGUE_IDS:
                # Unattended robustness: skip rows whose season is not registered
                # (e.g. next season, before a future expansion) or whose provider
                # season id disagrees with the mapping, instead of failing runs.
                expected = BZZOIRO_V110_SEASON_IDS.get((league, season))
                if expected is None or expected != str(raw["season_id"]):
                    continue
            mid = str(raw["id"])
            teams = [raw[s+"_team_id"] for s in SIDES]
            if (str(raw["league_id"]) != native or not mid.isdecimal() or mid in seen
                    or any(type(v) is not int or v <= 0 for v in teams) or teams[0] == teams[1]
                    or (league in BZZOIRO_LEAGUE_IDS and
                        BZZOIRO_SEASON_IDS[league, season] != str(raw["season_id"]))):
                raise ValueError("FIXTURE_ID_CONFLICT")
            seen.add(mid)
            refs[mid] = raw.get("referee_id")
            if (half := halftime(raw)) is not None:
                refs[("half_time",mid)] = half
            status = raw["status"].upper()
            score = [raw.get(s+"_score") for s in SIDES]
            if score == [None, None]:
                score = None
            if raw.get("replaced_by") and status != "POSTPONED":
                status = "REPLACED"
            reports[day]["matches"].append(dict(
                id=str(uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{mid}")),
                source="bzzoiro", source_match_id=mid, league_id=league, season=season,
                provider_season_id=raw["season_id"], date=day.isoformat(),
                home_team=raw["home_team"], away_team=raw["away_team"],
                home_provider_team_id=teams[0], away_provider_team_id=teams[1],
                source_url=provider.base_url+f"events/{mid}/", licence=LICENCE, licence_url=REFERENCE,
                source_observed_at=clock().isoformat(), kickoff_time=kickoff.isoformat(),
                kickoff_istanbul=kickoff.astimezone(IST).isoformat(), provider_status=raw["status"],
                status="NOT_STARTED" if status == "NOTSTARTED" else status, score=score))
    return [prepare(d, r, clock()) for d, r in reports.items()], refs


def predict(store, bulletin, history, *, archive_sha=PIN, only_id=None):
    predictions = []
    for match in bulletin["matches"]:
        if only_id is not None and match["id"] != only_id:
            continue
        if match["league_id"] not in BZZOIRO_LEAGUE_IDS:
            continue
        try:
            saved = read(store, "prediction", match["id"])
        except FileNotFoundError:
            forecast = build_forecast(match, history, archive_sha, bulletin, now=clock())
            if forecast is None or clock() >= instant(match["kickoff_time"]):
                continue
            _, saved = capture(store, match, forecast, now=clock())
        p = saved["payload"]
        if (instant(p["created_at"]) >= instant(p["kickoff"])
                or p["kickoff"] != match["kickoff_time"]
                or p["league"] != match["league_id"]
                or [t["id"] for t in p["forecast"]["teams"]] !=
                [str(match[s+"_provider_team_id"]) for s in SIDES]):
            raise ValueError("PREDICTION_IDENTITY")
        validate_probabilities(p["forecast"]["output"])
        predictions.append(saved)
    return predictions


def technical(provider, mid, referee_id):
    data = {}
    try:
        stats = provider.get_event_statistics(mid)
        if str(stats["event_id"]) != mid:
            raise ValueError("STATS_ID_CONFLICT")
        data = provider.enrich_from_statistics({}, stats)
    except ProviderUnavailable:
        pass
    result = {}
    for field in TECH:
        keys = [f"first_half_{s}_corners" if field == "first_half_corners" else f"{s}_{field}"
                for s in SIDES]
        values = [data.get(k) for k in keys]
        result[field] = values if any(v is not None for v in values) else None
    result.update(referee_id=referee_id, referee=None)
    if type(referee_id) is int and referee_id > 0:
        try:
            ref = provider.get_referee(referee_id)
            if ref["id"] != referee_id:
                raise ValueError("REFEREE_ID_CONFLICT")
            result["referee"] = ref.get("name")
        except ProviderUnavailable:
            pass
    return result

def persist(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = sha256(body).hexdigest()
    if path.exists():
        expected = path.with_suffix(path.suffix + ".sha256").read_text().strip()
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("LOCAL_FILE_CORRUPT")
        if digest == expected:
            return
    for target, data in ((path, body), (path.with_suffix(path.suffix + ".sha256"), digest.encode())):
        tmp = target.with_suffix(target.suffix + ".tmp")
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(target)
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("LOCAL_READBACK")


def parquet(rows):
    # Explicit types keep even completely missing statistics nullable across days.
    fields = ("id", "source_match_id", "league_id", "season", "date", "kickoff_time",
              "home_team", "away_team", "provider_status", "status", "source_observed_at",
              "referee", "technical_observed_at", "source", "licence")
    optional = ("half_time",) if any("half_time" in row for row in rows) else ()
    schema = pa.schema([(k, pa.string()) for k in fields] +
                       [(k, pa.int64()) for k in ("home_provider_team_id", "away_provider_team_id",
                                                 "provider_season_id", "referee_id")] +
                       [(k, pa.list_(pa.int32())) for k in ("score", *TECH, *optional)])
    if len({r["source_match_id"] for r in rows}) != len(rows):
        raise ValueError("DUPLICATE_EVENT")
    table = pa.Table.from_pylist(rows, schema=schema)
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="zstd")
    buf = sink.getvalue()
    if not pq.read_table(pa.BufferReader(buf)).equals(table):
        raise ValueError("PARQUET_READBACK")
    return buf.to_pybytes()


def complete(pair):
    return pair is not None and None not in pair


def provisional(rows, predictions):
    # Single-source diagnostics remain entirely separate from two-source settlement.
    from app.analysis.local_calibration import Scores
    from app.storage.r2_prediction_ledger import TECH as markets
    scores = Scores()
    by_id = {p["payload"]["match_id"]: p["payload"] for p in predictions}
    for row in rows:
        p = by_id.get(row["id"])
        if (not p or row["status"] != "FINISHED" or not complete(row["score"])
                or instant(row["source_observed_at"]) <= instant(p["kickoff"])):
            continue
        h, a = row["score"]
        actual = {"1X2": 0 if h > a else 1 if h == a else 2,
                  "OVER_2_5": int(h + a > 2), "BTTS": int(min(h, a) > 0)}
        for market, (field, line) in markets.items():
            if complete(row[field]):
                actual[market] = int(sum(row[field]) > line)
        for market, probs in p["forecast"]["output"].items():
            if market in actual:
                scores.add(market, probs if market == "1X2" else probs[1], actual[market])
    return scores.report()


def previous_rows(root, day):
    path = root / f"daily/{day}.json"
    if not path.exists():
        return []
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != path.with_suffix(".json.sha256").read_text().strip():
        raise ValueError("SNAPSHOT_INTEGRITY")
    return json.loads(raw)["matches"]


def run(provider, remote, archive_root, root):
    # The approved export and its frozen copy must never become a mutable daily workspace.
    from app.jobs.v667_transfer import CSV, PLAN
    if (root / PLAN).exists() and sha256((root / PLAN).read_bytes()).hexdigest() == CSV:
        raise ValueError("APPROVED_BATCH_USE_SEPARATE_DAILY_ROOT")
    if root.resolve().is_relative_to(archive_root.resolve()) or archive_root.resolve().is_relative_to(root.resolve()):
        raise ValueError("SEPARATE_STORE_REQUIRED")
    history, local = verified_local(archive_root)
    store = PersistentObjectStore(root)
    today = clock().astimezone(IST).date()
    yesterday = previous_rows(root, today - timedelta(days=1))
    terminal = {"FINISHED", "POSTPONED", "CANCELLED", "CANCELED", "REPLACED"}
    close_previous = any(r["status"] not in terminal for r in yesterday)
    bulletins, refs = collect(provider, today, close_previous=close_previous)
    if close_previous:
        refreshed = {r["source_match_id"] for r in bulletins[0]["matches"]}
        if any(r["source_match_id"] not in refreshed for r in yesterday if r["status"] not in terminal):
            raise ValueError("MISSING_OVERNIGHT_EVENT")
    files = {}
    predictions = []
    for bulletin in bulletins:
        body = canonical(bulletin)
        path = "evidence/" + sha256(body).hexdigest() + ".json"
        persist(root / path, body)
        predictions.extend(predict(store, bulletin, history.values()))
    for pred in predictions:
        digest = pred["payload"]["forecast"]["bulletin_sha256"]
        path = f"evidence/{digest}.json"
        files[path] = (root / path).read_bytes()
        if sha256(files[path]).hexdigest() != digest:
            raise ValueError("MISSING_CAPTURE_EVIDENCE")
        files["predictions/" + pred["payload"]["match_id"] + ".json"] = canonical(pred)

    days = []
    for bulletin in bulletins:
        day = bulletin["day"]
        rows = []
        prior = {r["source_match_id"]: r for r in previous_rows(root, day)
                 if r["status"] == "FINISHED"}
        for match in bulletin["matches"]:
            mid = match["source_match_id"]
            old = prior.pop(mid, None)
            if old:
                for key in ("home_provider_team_id", "away_provider_team_id", "league_id",
                            "kickoff_time", "status", "score"):
                    if old[key] != match[key]:
                        raise ValueError("FINAL_CONFLICT")
                if all(complete(old[k]) for k in TECH) and old["referee"]:
                    rows.append(old)
                    continue
            row = {**match, **dict.fromkeys(TECH), "referee": None,
                   "referee_id": refs[mid], "technical_observed_at": None}
            if match["status"] == "FINISHED":
                if instant(match["kickoff_time"]) >= instant(match["source_observed_at"]):
                    raise ValueError("FUTURE_FINAL")
                row.update(technical(provider, mid, refs[mid]), technical_observed_at=clock().isoformat())
                if old:
                    for key in (*TECH, "referee", "referee_id"):
                        if row[key] is None:
                            row[key] = old[key]
                        elif key in TECH and old[key] is not None:
                            row[key] = [a if a is not None else b for a, b in zip(row[key], old[key])]
            rows.append(row)
        if prior:
            raise ValueError("MISSING_PREVIOUS_FINAL")
        finished = [r for r in rows if r["status"] == "FINISHED"]
        coverage = {k: sum(complete(r[k]) for r in finished) for k in ("score", *TECH)}
        coverage["referee"] = sum(bool(r["referee"]) for r in finished)
        counts = Counter(r["league_id"] for r in rows)
        days.append(dict(day=day, matches=len(rows), status=Counter(r["provider_status"] for r in rows),
                         leagues={k: counts[k] for k in LEAGUES
                                  if not any(b["league_id"] == k for b in bulletin["blocked_leagues"])},
                         blocked=bulletin["blocked_leagues"], coverage=coverage,
                         predictions=sum(p["payload"]["day"] == day for p in predictions),
                         provisional=provisional(rows, predictions)))
        files[f"daily/{day}.json"] = canonical(dict(day=day, matches=rows, publishable=False,
                                                    attribution="Bzzoiro", blocked=bulletin["blocked_leagues"]))
        files[f"daily/{day}.parquet"] = parquet(rows)
    for name, body in files.items():
        persist(root / name, body)
    report = dict(timezone="Europe/Istanbul", days=days, scheduler=False, publishable=False,
                  api_calls=provider.quota_status()["daily_request_count"],
                  local=dict(pin=PIN, partitions=len(local), rows=len(history),
                             bytes=sum(e["size_bytes"] for e in local)),
                  performance=[performance(store, now=clock(), days=n) for n in (7, 30, 90)])
    checked = check_remote(remote, local, archive_root)
    report["remote"] = dict(partitions=checked, rows=sum(e["row_count"] for e in checked),
                            bytes=sum(e["size_bytes"] for e in checked),
                            quarantined=sum(e["quarantined_rows"] for e in checked))
    report["plan"] = upload_plan(remote, files)
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    for arg in ("env", "archive-root", "store-root"):
        parser.add_argument("--"+arg, type=Path, required=True)
    parser.add_argument("--first-bucket", action="store_true",
                        help="Select first R2_BUCKET declaration in a multi-profile .env")
    parser.add_argument("--isolated", action="store_true", required=True)
    args = parser.parse_args()
    config = dotenv_values(args.env)
    if args.first_bucket:
        lines = args.env.read_text(encoding="utf-8-sig").splitlines()
        config["R2_BUCKET"] = next(values["R2_BUCKET"] for line in lines
                                   if line.strip().startswith("R2_BUCKET")
                                   and "R2_BUCKET" in (values := dotenv_values(stream=StringIO(line))))
    for key in ("R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_ENDPOINT"):
        os.environ[key] = config[key]
    limits = {}

    def observe(response):
        for key in ("ratelimit", "ratelimit-policy"):
            if key in response.headers:
                limits[key] = response.headers[key]

    with httpx.Client(event_hooks={"response": [observe]}, timeout=20) as client:
        provider = BzzoiroProvider(api_key=config["BZZOIRO_API_KEY"], cache_enabled=False,
                                  base_url="https://sports.bzzoiro.com/api/v2/",
                                  client=client, daily_request_limit=150)
        report = run(provider, R2ObjectStore(), args.archive_root, args.store_root)
    report.update(quota=limits, completed_at=clock().astimezone(IST).isoformat())
    persist(args.store_root / "report.json", canonical(report))
    print(json.dumps({k: report[k] for k in ("days", "api_calls", "quota", "local")}, ensure_ascii=True))


if __name__ == "__main__":
    main()
