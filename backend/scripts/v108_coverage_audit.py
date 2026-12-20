"""V10.8 READ-ONLY coverage audit: 2026-2027 season through an IST cutoff (--cutoff).

Compares the licensed Bzzoiro finished-match list against the verified R2
v72 archive for every scoped league. Dry run by design:

- R2: GET only. Never PUT/DELETE. Objects are validated by the production
  Archive reader (SHA-256, fingerprint, licence, FINISHED status, index).
- Bzzoiro: authenticated GETs through the guarded provider client with a
  hard request ceiling; 429/auth failures abort fail-closed (partial report).
- tr.1 2026-2027 is in scope under the account-holder-approved Bzzoiro licence
  exception (issue #201, 2026-12-20); the OpenFootball TR gate stays blocked.
- Missing data is reported as missing; it is never written as zero.

Usage (from backend/):  python scripts/v108_coverage_audit.py [--save]
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

IST = ZoneInfo("Europe/Istanbul")
CUTOFF = datetime(2026, 12, 19, 23, 59, 59, tzinfo=IST)
CUTOFF_UTC = CUTOFF.astimezone(timezone.utc)
DATE_FROM = "2026-06-15"
DATE_TO = "2026-12-19"
TAG = "2026-12-19"
BUCKET = "sdfgdsgdg"
V72_BASE_PIN = "fa8bed7ce653704d27a7f459d58debf2ccd61042269575ccb58a39ec9acdfe82"
V75_PIN = "9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae"
FINAL = {"FINISHED", "FINAL", "FT"}
LICENCE = "Bzzoiro API Data Usage and License v4.0"
MAX_REQUESTS = 80
MAX_PAGES_PER_LEAGUE = 10
SEASON = "2026-2027"

#: league -> (bzzoiro league id, bzzoiro season id, display name)
#: V10.8 expansion (issue #201 approval): tr.1 2026-27 under the Bzzoiro
#: licence v4.0 exception + the eight archive-expansion leagues discovered in
#: reports/V10.8_season_discovery.json (cross-verified with home_calendar.EXTRA).
SCOPE = {
    "en.pl": ("1", "1058", "Premier League"),
    "es.1": ("3", "1307", "La Liga"),
    "it.1": ("4", "1375", "Serie A"),
    "de.bl1": ("5", "1091", "Bundesliga"),
    "fr.1": ("6", "1311", "Ligue 1"),
    "be.1": ("14", "1327", "Belçika Pro League"),
    "uefa.cl": ("7", "1112", "UEFA Şampiyonlar Ligi"),
    "uefa.el": ("8", "1269", "UEFA Avrupa Ligi"),
    "uefa.ecl": ("83", "1606", "UEFA Konferans Ligi"),
    "tr.1": ("11", "1539", "Türkiye Süper Lig"),
    "en.2": ("12", "1111", "Championship"),
    "en.3": ("86", "1655", "League One"),
    "en.4": ("87", "1674", "League Two"),
    "de.2": ("94", "1967", "2. Bundesliga"),
    "nl.1": ("10", "1268", "Eredivisie"),
    "pt.1": ("2", "1310", "Primeira Liga"),
    "sco.1": ("13", "1355", "İskoçya Premiership"),
    "gr.1": ("24", "1569", "Yunanistan Super Lig"),
}
BLOCKED: dict = {}
OTHER_CATALOGUED = []

requests_used = 0


class AuditAborted(RuntimeError):
    pass


def r2_client():
    import boto3
    from botocore.config import Config
    from app.core.config import get_settings
    cfg = get_settings()
    url = urlsplit(cfg.r2_endpoint or "")
    if (url.scheme != "https"
            or not re.fullmatch(r"[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com", url.netloc)
            or not cfg.r2_access_key_id or not cfg.r2_secret_access_key):
        raise AuditAborted("R2_CONFIG_INVALID")
    return boto3.client("s3", region_name="auto", endpoint_url=cfg.r2_endpoint,
                        aws_access_key_id=cfg.r2_access_key_id,
                        aws_secret_access_key=cfg.r2_secret_access_key,
                        config=Config(connect_timeout=10, read_timeout=60,
                                      retries={"total_max_attempts": 2},
                                      s3={"addressing_style": "path"}))


def read_r2(client, key):
    obj = client.get_object(Bucket=BUCKET, Key=key)
    with obj["Body"] as stream:
        return stream.read()


def audit_archive(client):
    """Return {league: {match_id: row-summary}} from verified v72 2026-27 parts."""
    from app.archive.versioned_archive import Archive
    archive = Archive(lambda key: read_r2(client, key), V72_BASE_PIN)
    out, part_meta = {}, []
    for i, part in enumerate(archive.parts):
        if part["season"] != SEASON:
            continue
        rows = archive.partition(i)
        per_league = out.setdefault(part["league"], {})
        for row in rows:
            per_league[str(row["provider_match_id"])] = {
                "kickoff_utc": row["kickoff_utc"].isoformat() if hasattr(row["kickoff_utc"], "isoformat") else str(row["kickoff_utc"]),
                "score_ok": type(row.get("home_score")) is int and type(row.get("away_score")) is int,
                "corners_ok": row.get("home_corners") is not None and row.get("away_corners") is not None,
                "cards_ok": all(row.get(k) is not None for k in
                                ("home_yellow_cards", "away_yellow_cards", "home_red_cards", "away_red_cards")),
                "first_half_ok": row.get("first_half_home_score") is not None and row.get("first_half_away_score") is not None,
            }
        part_meta.append({"league": part["league"], "rows": part["rows"],
                          "updated": part.get("updated"), "sha256": part["sha256"][:12]})
    return out, part_meta, sum(p["rows"] for p in archive.parts)


def audit_v75_2026_27(client):
    """List any v75 score-only parts for 2026-27 (expected: none)."""
    from hashlib import sha256
    raw = read_r2(client, f"v75/history/{V75_PIN}.json")
    if sha256(raw).hexdigest() != V75_PIN:
        raise AuditAborted("V75_MANIFEST_HASH")
    doc = json.loads(raw)
    return [f"{p['league']}/{p['season']}" for p in doc["parts"] if p["season"] == SEASON]


def _events_page(provider, league_id, season_id, offset):
    global requests_used
    if requests_used >= MAX_REQUESTS:
        raise AuditAborted("REQUEST_CEILING")
    requests_used += 1
    from app.providers.base import ProviderFailure
    try:
        return provider.list_events(league_id=league_id, season_id=season_id,
                                    date_from=datetime.fromisoformat(DATE_FROM).date(),
                                    date_to=datetime.fromisoformat(DATE_TO).date(),
                                    limit=200, offset=offset)
    except ProviderFailure as exc:
        raise AuditAborted(f"PROVIDER:{exc.code}") from exc


def audit_provider():
    """Return {league: {...finished-by-cutoff...}} plus per-league fetch status."""
    from app.providers.bzzoiro import BzzoiroProvider
    provider = BzzoiroProvider(cache_dir=BACKEND / ".cache" / "bzzoiro_v108_audit")
    out = {}
    try:
        for league, (lid, sid, _name) in SCOPE.items():
            events, offset, pages, status = [], 0, 0, "OK"
            try:
                while pages < MAX_PAGES_PER_LEAGUE:
                    page = _events_page(provider, lid, sid, offset)
                    rows = page["results"]
                    events.extend(rows)
                    pages += 1
                    if not page.get("next") or not rows:
                        break
                    offset += len(rows)
                else:
                    status = "PAGE_CEILING"
            except AuditAborted as exc:
                status = str(exc)
            finished, replaced, ambiguous, score_ok = [], 0, 0, 0
            for event in events:
                if str(event.get("status", "")).upper() not in FINAL:
                    continue
                if event.get("replaced_by"):
                    replaced += 1
                stamp = str(event.get("event_date", ""))
                try:
                    kick = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                except ValueError:
                    ambiguous += 1
                    continue
                if kick.tzinfo is None:
                    ambiguous += 1  # never guess a timezone
                    continue
                if kick > CUTOFF_UTC:
                    continue
                finished.append(str(event["id"]))
                if type(event.get("home_score")) is int and type(event.get("away_score")) is int:
                    score_ok += 1
            out[league] = {"status": status, "events_seen": len(events),
                           "finished_by_cutoff": sorted(finished),
                           "replaced_flagged": replaced, "ambiguous_time": ambiguous,
                           "provider_score_ok": score_ok}
    finally:
        provider.close()
    return out


def local_freshness():
    base = BACKEND / "data" / "bzzoiro_bulk"
    checkpoints = sorted(base.glob("checkpoints/*_2026-2027.json"))
    latest = max((p.stat().st_mtime for p in checkpoints), default=None)
    return {"checkpoint_files": len(checkpoints),
            "latest_checkpoint": datetime.fromtimestamp(latest, timezone.utc).isoformat() if latest else None,
            "local_2026_27_leagues": sorted(p.parent.name.split("=")[1]
                                            for p in (base / f"archive/season={SEASON}").glob("league=*/data.parquet"))
            if (base / f"archive/season={SEASON}").exists() else []}


def build_report():
    client = r2_client()
    try:
        archived, part_meta, archive_rows = audit_archive(client)
        v75_2026_27 = audit_v75_2026_27(client)
    finally:
        client.close()
    played = audit_provider()
    leagues = []
    for league, (_lid, _sid, name) in SCOPE.items():
        fetch = played.get(league, {"status": "NOT_FETCHED"})
        idx = archived.get(league, {})
        finished = set(fetch.get("finished_by_cutoff", []))
        archived_ids = set(idx)
        missing = sorted(finished - archived_ids)
        after_cutoff = sorted(k for k, v in idx.items()
                              if v["kickoff_utc"] > CUTOFF_UTC.isoformat())
        leagues.append({
            "league": league, "name": name, "season": SEASON,
            "provider": "bzzoiro", "licence": LICENCE,
            "fetch_status": fetch.get("status"),
            "played_finished_by_cutoff": len(finished),
            "provider_score_ok": fetch.get("provider_score_ok"),
            "replaced_flagged": fetch.get("replaced_flagged"),
            "ambiguous_time": fetch.get("ambiguous_time"),
            "archived_in_r2": len(archived_ids),
            "archived_score_ok": sum(v["score_ok"] for v in idx.values()),
            "archived_corners_ok": sum(v["corners_ok"] for v in idx.values()),
            "archived_cards_ok": sum(v["cards_ok"] for v in idx.values()),
            "archived_first_half_ok": sum(v["first_half_ok"] for v in idx.values()),
            "archived_after_cutoff": len(after_cutoff),
            "missing_from_archive": len(missing),
            "missing_ids": missing[:500],
            "status": ("BLOCKED" if league in BLOCKED else
                       "COMPLETE" if fetch.get("status") == "OK" and not missing else
                       "GAP" if fetch.get("status") == "OK" else "PARTIAL"),
        })
    blocked = [{"league": k, "name": v[0], "status": v[1], "evidence": v[2]} for k, v in BLOCKED.items()]
    return {
        "schema": "v108-coverage-audit-1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cutoff_ist": CUTOFF.isoformat(),
        "dry_run": True,
        "writes_performed": 0,
        "bzzoiro_requests_used": requests_used,
        "archive_total_rows": archive_rows,
        "archive_2026_27_parts": part_meta,
        "v75_2026_27_parts": v75_2026_27,
        "local_bulk_freshness": local_freshness(),
        "leagues": leagues,
        "blocked_leagues": blocked,
        "other_catalogued_leagues": [
            {"league": l, "status": "NOT_IN_2026_27_ARCHIVE_SCOPE",
             "note": "2026-27 Bzzoiro season mapping is not configured; display-layer only"}
            for l in OTHER_CATALOGUED],
    }


def render_markdown(report):
    cutoff = datetime.fromisoformat(report["cutoff_ist"]).astimezone(IST)
    lines = [
        f"# V10.8 Kapsam Denetimi — 2026-2027 sezonu ({cutoff:%d.%m.%Y %H:%M} IST dahil)",
        "",
        f"- Üretim: `{report['generated_at']}` · **dry-run** (yazma işlemi: {report['writes_performed']})",
        f"- Bzzoiro istekleri: {report['bzzoiro_requests_used']} / {MAX_REQUESTS} (kota korumalı)",
        f"- v72 arşiv toplam satır: {report['archive_total_rows']}",
        f"- v75 2026-27 parça: {report['v75_2026_27_parts'] or 'yok (beklendiği gibi)'}",
        f"- Yerel bulk tazelik: en son checkpoint `{report['local_bulk_freshness']['latest_checkpoint']}` "
        f"({len(report['local_bulk_freshness']['local_2026_27_leagues'])} liglik yerel 2026-27 verisi — referential)",
        "",
        "| Lig | Oynanan (biten) | Arşivdeki | Eksik | Skor doğr. | Korner doğr. | Kart doğr. | 1. yarı doğr. | Durum |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in report["leagues"]:
        lines.append(
            f"| {row['name']} ({row['league']}) | {row['played_finished_by_cutoff']} | {row['archived_in_r2']} "
            f"| {row['missing_from_archive']} | {row['archived_score_ok']} | {row['archived_corners_ok']} "
            f"| {row['archived_cards_ok']} | {row['archived_first_half_ok']} | {row['status']} |")
    if report["blocked_leagues"]:
        lines += ["", "## Lisans engeli", ""]
        for row in report["blocked_leagues"]:
            lines.append(f"- **{row['name']} ({row['league']})**: `{row['status']}` — kanıt: `{row['evidence']}`. "
                         "Veri çekilmedi, üretilmedi; engelli kapsam rapor edildi.")
    if report["other_catalogued_leagues"]:
        lines += ["", "## Diğer kataloglu ligler", ""]
        for row in report["other_catalogued_leagues"]:
            lines.append(f"- {row['league']}: {row['status']} — {row['note']}")
    gaps = [r for r in report["leagues"] if r["missing_from_archive"]]
    lines += ["", "## Eksik maç ayrıntısı", ""]
    if not gaps:
        lines.append("Eksik maç yok — tüm bitmiş maçlar doğrulanmış arşivde.")
    for row in gaps:
        lines.append(f"- **{row['name']}**: {row['missing_from_archive']} eksik "
                     f"(örnek ID'ler: {', '.join(row['missing_ids'][:20])}{'…' if len(row['missing_ids']) > 20 else ''})")
    partial = [r for r in report["leagues"] if r["fetch_status"] not in ("OK", None)]
    if partial:
        lines += ["", "## Kısmi getiren ligler (fail-closed)", ""]
        for row in partial:
            lines.append(f"- {row['league']}: {row['fetch_status']}")
    lines += ["", "---", "Kaynak: Bzzoiro (lisanslı, token'lı API) + doğrulanmış R2 v72 arşivi (SHA-256/fingerprint kontrollü okuma). "
              "Eksik veri gerçek sıfır olarak kaydedilmez; bu denetim yalnızca okuma yapar."]
    return "\n".join(lines)


def main():
    global CUTOFF, CUTOFF_UTC, DATE_TO, V72_BASE_PIN, TAG
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true", help="write reports/V10.8_COVERAGE_AUDIT_<tag>.{json,md}")
    parser.add_argument("--cutoff", default=None,
                        help="timezone-aware ISO cutoff, e.g. 2026-12-20T23:59:59+03:00 (default 2026-12-19 IST)")
    parser.add_argument("--date-to", default=None, help="provider date_to (default: cutoff's IST date)")
    parser.add_argument("--base-pin", default=V72_BASE_PIN, help="R2 v72 manifest pin to audit against")
    parser.add_argument("--tag", default=None, help="report tag (default: cutoff's IST date)")
    args = parser.parse_args()
    if args.cutoff:
        CUTOFF = datetime.fromisoformat(args.cutoff)
        if CUTOFF.tzinfo is None or CUTOFF.utcoffset() is None:
            raise SystemExit("CUTOFF_TIMEZONE_REQUIRED")
        CUTOFF_UTC = CUTOFF.astimezone(timezone.utc)
        DATE_TO = args.date_to or CUTOFF.astimezone(IST).date().isoformat()
    elif args.date_to:
        DATE_TO = args.date_to
    V72_BASE_PIN = args.base_pin
    TAG = args.tag or CUTOFF.astimezone(IST).date().isoformat()
    report = build_report()
    markdown = render_markdown(report)
    print(markdown)
    if args.save:
        out = BACKEND.parent / "reports"
        out.mkdir(exist_ok=True)
        (out / f"V10.8_COVERAGE_AUDIT_{TAG}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / f"V10.8_COVERAGE_AUDIT_{TAG}.md").write_text(markdown, encoding="utf-8")
        print(f"\nSAVED: {out / f'V10.8_COVERAGE_AUDIT_{TAG}.json'}")


if __name__ == "__main__":
    main()
