"""Compare local Phase 2 to verified R2 exports and prepare a private lifecycle plan."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo
import re
import unicodedata

from bzzoiro_bulk_phase2 import BACKEND, METRICS, atomic, load, read_partition, save

from app.jobs.european_league_r2 import BUCKET
from app.models import ActiveMatch, ActiveStatistic, MatchResult
from app.storage import lifecycle
from app.storage.r2 import parquet_bytes, parquet_row_count


LICENCE = "Bzzoiro API Data Usage and License v4.0"
REFERENCE = "https://sports.bzzoiro.com/docs/api-license/"
NAMES = {"corners": "Corner Kicks", "yellow_cards": "Yellow Cards", "red_cards": "Red Cards"}
ZONES = {"en.pl": "Europe/London", "es.1": "Europe/Madrid", "de.bl1": "Europe/Berlin",
         "it.1": "Europe/Rome", "fr.1": "Europe/Paris", "be.1": "Europe/Brussels", "tr.1": "Europe/Istanbul"}
ALIAS_GROUPS = {
    "en.pl": [("Wolverhampton", "Wolverhampton Wanderers")],
    "de.bl1": [("1. FC Heidenheim", "1. FC Heidenheim 1846"), ("Borussia M'gladbach", "Borussia Mönchengladbach"),
               ("FC St. Pauli", "FC St. Pauli 1910"), ("TSG Hoffenheim", "TSG 1899 Hoffenheim")],
    "es.1": [("Atlético Madrid", "Club Atlético de Madrid"), ("Celta Vigo", "RC Celta de Vigo"),
             ("Deportivo de A Coruña", "RC Deportivo La Coruña"), ("Elche", "Elche CF"),
             ("Espanyol", "RCD Espanyol de Barcelona"), ("Getafe", "Getafe CF"), ("Leganés", "CD Leganés"),
             ("Mallorca", "RCD Mallorca"), ("Osasuna", "CA Osasuna"), ("Rayo Vallecano", "Rayo Vallecano de Madrid"),
             ("Real Betis", "Real Betis Balompié"), ("Real Madrid", "Real Madrid CF"),
             ("Real Racing Club", "Real Racing Club de Santander"), ("Real Sociedad", "Real Sociedad de Fútbol"),
             ("Real Valladolid", "Real Valladolid CF"), ("Sevilla", "Sevilla FC"),
             ("Valencia", "Valencia CF"), ("Villarreal", "Villarreal CF")],
    "be.1": [("FCV Dender", "FCV Dender EH"), ("K. Beerschot V.A.", "K Beerschot VA"),
             ("RC Sporting Charleroi", "Sporting Charleroi")],
    "fr.1": [("Angers", "Angers SCO"), ("LOSC Lille", "Lille OSC"), ("Le Mans", "Le Mans FC"),
             ("Lorient", "FC Lorient"), ("Metz", "FC Metz"), ("Montpellier", "Montpellier HSC"),
             ("Nantes", "FC Nantes"), ("RC Lens", "Lens", "Racing Club de Lens"),
             ("RC Strasbourg", "RC Strasbourg Alsace"), ("Saint-Étienne", "AS Saint-Étienne"),
             ("Stade Rennais", "Rennes", "Stade Rennais FC 1901"), ("Toulouse", "Toulouse FC"),
             ("Troyes", "ES Troyes AC"), ("AS Monaco", "AS Monaco FC"), ("Le Havre", "Le Havre AC"),
             ("Paris Saint-Germain", "Paris Saint-Germain FC"), ("Stade Brestois", "Stade Brestois 29")],
    "it.1": [("Empoli", "Empoli FC"), ("Frosinone", "Frosinone Calcio"), ("Inter", "FC Internazionale Milano"),
             ("Juventus", "Juventus FC"), ("Monza", "AC Monza"), ("Venezia", "Venezia FC"),
             ("Fiorentina", "ACF Fiorentina"), ("Atalanta", "Atalanta BC"), ("Bologna", "Bologna FC 1909"),
             ("Cagliari", "Cagliari Calcio"), ("Como", "Como 1907"), ("Genoa", "Genoa CFC"),
             ("Hellas Verona", "Hellas Verona FC"), ("AC Milan", "Milan"), ("SSC Napoli", "Napoli"),
             ("Parma", "Parma Calcio 1913"), ("Lazio", "SS Lazio"), ("Torino", "Torino FC"),
             ("Lecce", "US Lecce"), ("Sassuolo", "US Sassuolo Calcio"), ("Udinese", "Udinese Calcio")],
    "tr.1": [("Başakşehir FK", "İstanbul Başakşehir"), ("Beşiktaş JK", "Beşiktaş"),
             ("Kasımpaşa", "Kasımpaşa SK")],
}


def stamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def identity(value):
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in decomposed
                         if not unicodedata.combining(c)).replace("ı", "i")))


ALIASES = {league: {identity(alias): identity(group[0]) for group in groups for alias in group}
           for league, groups in ALIAS_GROUPS.items()}


def team_identity(value, league):
    name = identity(value)
    if league == "en.pl":
        name = re.sub(r"^(?:afc|fc) | (?:afc|fc)$", "", name)
    return ALIASES[league].get(name, name)


def main_pair(row, league):
    return tuple(team_identity(row[side], league) for side in ("home_team", "away_team"))


def archive_index(rows, league):
    indexed = defaultdict(list)
    for row in rows:
        indexed[main_pair(row, league)].append(row)
    return indexed


def reconcile(row, league, status, index):
    if status != "READ":
        return status, None
    local = stamp(row["kickoff_utc"]).astimezone(ZoneInfo(ZONES[league])).date().isoformat()
    pair = index.get(main_pair(row, league), [])
    same_day = [candidate for candidate in pair if candidate["date"] == local]
    if not same_day:
        if pair:
            # Date differences only when exact home/away name tokens are known.
            return "FIXTURE_DATE_MISMATCH", pair[0] if len(pair) == 1 else None
        return "UNMATCHED_IDENTITY", None
    if len(same_day) != 1:
        return "AMBIGUOUS_FIXTURE", None
    prior = same_day[0]
    kickoff = prior.get("kickoff_utc")
    if kickoff and stamp(kickoff) != stamp(row["kickoff_utc"]):
        return "KICKOFF_CONFLICT", prior
    final = prior.get("regulation")
    if final is None:
        return "R2_SCORE_MISSING", prior
    if list(final) != [row["home_score"], row["away_score"]]:
        return "SCORE_CONFLICT", prior
    return "EXACT", prior


def uid(kind, value):
    return uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/{kind}/{value}")


def objects_for(row, league, season, prior, verified_at, observed_at):
    """Build the same lifecycle-v1 rows as the existing transient SQL ledger."""
    raw_observation = row.get("statistics_cache_observed_at")
    cached_digest = row.get("statistics_payload_sha256")
    if not raw_observation or not cached_digest or not prior.get("observed_at"):
        return []
    kickoff = stamp(row["kickoff_utc"])
    if row["status"] != "FINISHED" or not kickoff <= stamp(raw_observation) <= verified_at:
        return []
    expires_at = observed_at + timedelta(hours=48)
    provider_id = str(row["provider_match_id"])
    policy = {"approved": True, "provider": "bzzoiro", "datasets": ["matches", "results", "statistics"],
              "licence": LICENCE, "attribution": "Bzzoiro Sports Data", "reference": REFERENCE}
    session = SimpleNamespace(get=lambda model, key: SimpleNamespace(value=policy)
                              if key == "source-reuse-policy:bzzoiro" else None)
    match = ActiveMatch(id=uid("match",provider_id), provider="bzzoiro", provider_match_id=provider_id,
        league_id=league, league_name=row.get("league_name"), season=season, home_team=prior["home_team"],
        away_team=prior["away_team"], start_time=kickoff, status="FINISHED", sport="football",
        last_updated_at=stamp(row["observed_at"]), expires_at=expires_at)
    result = MatchResult(id=uid("result",provider_id), match_id=match.id, provider="bzzoiro",
        provider_result_id=provider_id, home_score=row["home_score"], away_score=row["away_score"], status="FINAL",
        result_source="bzzoiro+existing-r2-score", verified_at=verified_at, updated_at=verified_at)
    stats = []
    for metric, name in NAMES.items():
        home, away = (row.get(field) for field in METRICS[metric])
        if type(home) is not int or type(away) is not int:
            continue
        item = ActiveStatistic(id=uid("statistic",f"{provider_id}:ftstat:{metric}"), match_id=match.id,
            provider="bzzoiro", provider_match_id=provider_id, provider_statistic_id=f"{provider_id}:ftstat:{metric}",
            name=name, unit="count", period="ftstat", home_value=home, away_value=away,
            observed_at=observed_at, verified_at=observed_at, expires_at=expires_at,
            source_url=f"https://sports.bzzoiro.com/api/v2/events/{provider_id}/stats/",
            licence=LICENCE, permission_reference=REFERENCE)
        if lifecycle.technical_valid(item, result, observed_at, match):
            stats.append(item)
    return [lifecycle.make_record(session, match, item, now=observed_at, hours=48)
            for item in (match,result,*stats)] if stats else []


def export(root, *, make_objects):
    output = root / "archive-preflight"
    scopes = []
    manifests = []
    created = reused = 0
    for path in sorted((root / "archive").rglob("data.parquet")):
        league = path.parent.name.removeprefix("league=")
        season = path.parent.parent.name.removeprefix("season=")
        evidence = load(root/"r2-readonly"/f"{league}-{season}.json")
        archive = archive_index(evidence["rows"], league)
        partition = output / league / season
        rows = read_partition(path)
        matches = []
        objects = []
        receipts = partition / "replay-receipts.json"
        replay = load(receipts) if make_objects and receipts.exists() else {}
        for row in rows:
            status, prior = reconcile(row, league, evidence["status"], archive)
            match = {"provider_match_id":str(row["provider_match_id"]),
                "source_kickoff_utc":stamp(row["kickoff_utc"]).isoformat(),
                "source_final":[row["home_score"],row["away_score"]],
                "r2_id":prior.get("id") if prior else None,"r2_date":prior.get("date") if prior else None,
                "status":status,"source_stats_sha256":row.get("statistics_payload_sha256"),
                "first_cache_mtime":row.get("statistics_cache_observed_at")}
            matches.append(match)
            if not (make_objects and status == "EXACT"):
                continue
            if not match["source_stats_sha256"]:
                continue
            receipt_id = sha256(str((match["provider_match_id"], match["source_stats_sha256"],
                                     match["r2_id"], match["source_final"], match["source_kickoff_utc"])).encode()).hexdigest()
            if receipt_id not in replay:
                verified_at = datetime.now(timezone.utc)
                # This is the time this isolated run actually re-read the saved payload.
                # The original cache timestamp and digest remain separate evidence.
                replay[receipt_id] = [verified_at.isoformat(), datetime.now(timezone.utc).isoformat()]
                save(receipts, replay)
            verified_at, observed_at = map(stamp, replay[receipt_id])
            records = objects_for(row, league, season, prior, verified_at, observed_at)
            for record in records:
                payload = parquet_bytes([record.row])
                assert sha256(payload).hexdigest() == record.checksum and parquet_row_count(payload) == 1
                relative = Path("objects")/(record.checksum+".parquet")
                target = partition / relative
                if target.exists():
                    if target.read_bytes() != payload:
                        raise ValueError("EXISTING_LOCAL_CONTENT_CONFLICT")
                    reused += 1
                else:
                    atomic(target,payload)
                    created += 1
                objects.append({"provider_match_id":match["provider_match_id"],
                    "match_id":record.row["id"] if record.dataset=="matches" else record.row["match_id"],
                    "key":record.key,"bytes":len(payload),"sha256":record.checksum,"rows":1,
                    "metadata":{"archive-key":record.key,"row-count":"1","sha256":record.checksum},
                    "file":relative.as_posix()})
        counts = dict(Counter(row["status"] for row in matches))
        save(partition/"matching.json", matches)
        scope = {"league":league,"season":season,"r2_scope":evidence["status"],"statuses":counts,"match_count":len(matches),
                 "objects":len(objects),"unique_keys":len({item["key"] for item in objects})}
        assert scope["objects"] == scope["unique_keys"]
        if make_objects:
            manifest = partition/"object-manifest.json"
            save(manifest, {"stage":"ISOLATED_NO_PRODUCTION_APPROVAL","bucket":BUCKET,"licence":REFERENCE,
                            "coverage":scope,"objects":objects})
            digest = sha256(manifest.read_bytes()).hexdigest()
            atomic(manifest.with_suffix(".sha256"),(digest+"\n").encode())
            manifests.append({"path":manifest.relative_to(output).as_posix(),"sha256":digest,"objects":len(objects)})
        scopes.append(scope)
        print(league,season,counts,"objects",len(objects),flush=True)
    save(output/"scopes.json", scopes)
    if make_objects:
        index = output/"object-manifest-index.json"
        save(index, {"stage":"ISOLATED_NO_PRODUCTION_APPROVAL","production_bucket_candidate":BUCKET,
                     "scope_manifests":manifests,"objects":sum(item["objects"] for item in manifests)})
        atomic(index.with_suffix(".sha256"), (sha256(index.read_bytes()).hexdigest()+"\n").encode())
        print("REHEARSAL NEW",created,"REUSED",reused,flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=BACKEND/"data/bzzoiro_bulk")
    parser.add_argument("--objects",action="store_true",help="Write private local rehearsal objects")
    options=parser.parse_args()
    export(options.root,make_objects=options.objects)
