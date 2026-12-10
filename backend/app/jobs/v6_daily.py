"""Explicit local daily orchestration and evidence-inbox settlement.
The explicit collector reads the source bulletin. Rehearsal uses local adapters.
"""
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
import argparse,json
from app.jobs import v6_preview as preview,v6_prediction_ledger as ledger
from app.jobs.v514_history import checked_json
from app.jobs.dynamic_team_history import write_isolated,ISTANBUL

def settle_inbox(inbox,root=ledger.ROOT):
    counts=Counter();issues=[]
    for path in sorted(Path(inbox).glob("*.json")):
        try:
            obj=checked_json(path)
            fid=obj["fixture_id"]
            pred=Path(root)/"predictions"/(ledger.key_for(fid)+".json")
            if not pred.exists():counts["NO_PREDICTION"]+=1;continue
            status,_=ledger.settle(pred,path,root);counts[status]+=1
        except (ValueError,KeyError,TypeError,OSError) as exc:
            counts["HELD"]+=1;issues.append({"file":path.name,"reason":str(exc)})
    return {"counts":dict(counts),"issues":issues}

def collect_bulletin(day, output, *, loader=None):
    """Capture a complete OpenLigaDB bulletin as an immutable, replayable receipt."""
    if loader is None:
        from app.api.source_bulletin import build_bulletin
        loader = build_bulletin
    bulletin = loader(day)
    if (bulletin.get("day") != day.isoformat() or bulletin.get("source") != "OpenLigaDB"
            or not bulletin.get("available_leagues") or bulletin.get("failures")
            or not isinstance(bulletin.get("matches"), list)):
        raise ValueError("BULLETIN_INCOMPLETE")
    return write_isolated({**bulletin, "promotion": "NO_GO"}, output)


BULLETIN_LIMIT = 200


def prepare_bulletin(bulletin, *, now):
    """Prepare active rows and require matching explicit full-time source evidence."""
    from urllib.parse import urlsplit

    from app.jobs.v511_inventory import norm, pair
    from app.jobs.v517_evidence import aware

    if bulletin.get("failures") or now.utcoffset() is None or len(bulletin["matches"]) > BULLETIN_LIMIT:
        raise ValueError("BULLETIN_INCOMPLETE")
    day = now.astimezone(ISTANBUL).date()
    matches, results = [], []
    held_finals = 0
    confirmations = {}
    for evidence in bulletin.get("final_observations", []):
        source_id = evidence.get("source_match_id")
        if source_id in confirmations or not isinstance(source_id, str):
            raise ValueError("FINAL_EVIDENCE_IDENTITY")
        confirmations[source_id] = evidence
    source_ids = set()
    for row in bulletin["matches"]:
        kickoff = aware(row.get("start_time"))
        if kickoff is None:
            raise ValueError("BULLETIN_KICKOFF")
        local_day = kickoff.astimezone(ISTANBUL).date()
        # Use the daily window for fixtures and allow all replayed completed matches.
        if local_day > day or (local_day != day and row.get("status") != "FINISHED"):
            continue
        source_id = row["provider_match_id"]
        if row.get("source") != "OpenLigaDB" or row.get("id") != f"openligadb:{source_id}" or source_id in source_ids:
            raise ValueError("BULLETIN_SOURCE_ID")
        source_ids.add(source_id)
        year = local_day.year - (local_day.month < 7)
        status = row.get("status")
        score = pair(row.get("score"))
        if status == "FINISHED":
            proof = confirmations.get(source_id, {})
            observed = aware(proof.get("observed_at"))
            source = urlsplit(proof.get("source_url") or "")
            if (score is not None and observed is not None and kickoff < observed <= now
                    and proof.get("provider") == "openligadb" and proof.get("final_confirmed") is True
                    and proof.get("source_status") == "FINISHED" and proof.get("issues") == []
                    and proof.get("licence") == "ODbL-1.0" and proof.get("league") == row["league_id"] == "de.bl1"
                    and norm(proof.get("home_team") or "-") == norm(row["home_team"])
                    and norm(proof.get("away_team") or "-") == norm(row["away_team"])
                    and aware(proof.get("start_time")) == kickoff
                    and pair(proof.get("reported_score")) == score
                    and source.scheme == "https" and source.netloc == "api.openligadb.de"
                    and source.path.startswith("/getmatchdata/")):
                results.append({"provider_match_id": source_id, "status": "FINAL",
                                "home_score": score[0], "away_score": score[1],
                                "result_source": proof["source_url"], "finished_at": None})
            else:
                held_finals += 1
                status = "UNKNOWN"
        matches.append({**row, "status": status, "season": f"{year}-{year + 1}"})
    return day, matches, results, held_finals


def sync_daily_bulletin(session, bulletin, *, now):
    """Persist a reviewed bulletin through the existing active-state repositories."""
    from types import SimpleNamespace

    from app.jobs.ingestion import ingest_results, upsert_matches
    from app.providers.normalize import normalize_matches

    day, matches, results, held_finals = prepare_bulletin(bulletin, now=now)

    class VerifiedResults:
        provider = SimpleNamespace(name="openligadb")

        def call(self, method, requested_day):
            if method != "get_results" or requested_day != day:
                raise ValueError("BULLETIN_RESULT_SCOPE")
            return results

    written, skipped = upsert_matches(session, normalize_matches(matches, provider="openligadb"), now=now,
                                      preserve_finished=True)
    result = ingest_results(session, VerifiedResults(), day, now=now)
    return {"fixtures_written": written, "fixtures_skipped": skipped,
            "results_written": result["records_written"], "finals_held": held_finals}


def rehearse_bulletin(session, store, bulletin, *, now):
    """Run the active-match and archive lifecycle using isolated adapters."""
    from app.storage import lifecycle
    from app.storage.r2 import InMemoryObjectStore

    bind = session.get_bind()
    if (bind.dialect.name != "sqlite" or getattr(bind, "url", None) is None
            or bind.url.database not in (None, "", ":memory:") or type(store) is not InMemoryObjectStore):
        raise ValueError("ISOLATED_ADAPTERS_REQUIRED")
    synced = sync_daily_bulletin(session, bulletin, now=now)
    before, _ = lifecycle.plan(session, store, now=now, limit=BULLETIN_LIMIT)
    archive = lifecycle.archive_early(session, store, now=now, limit=BULLETIN_LIMIT)
    after, _ = lifecycle.plan(session, store, now=now, limit=BULLETIN_LIMIT)
    if archive["scope"]["truncated"]:
        raise ValueError("BULLETIN_ARCHIVE_SCOPE_TRUNCATED")
    return {**synced, "archive_written": archive["records_written"], "archive_held": archive["records_failed"],
            "eligible_before": sum(dataset["eligible"] for dataset in before["datasets"].values()),
            "eligible_after": sum(dataset["eligible"] for dataset in after["datasets"].values()), "deleted": 0}


def run_bulletin_rehearsal(bulletin, *, now):
    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session

    from app.models import ActiveMatch
    from sqlalchemy import event
    from app.storage.r2 import InMemoryObjectStore

    @compiles(JSONB, "sqlite")
    def jsonb_sqlite(element, compiler, **options):
        return "JSON"

    engine = create_engine("sqlite://")
    @event.listens_for(engine, "connect")
    def replay_clock(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")
        stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        connection.create_function("current_timestamp", 0, lambda: stamp)

    try:
        ActiveMatch.metadata.create_all(engine)
        with Session(engine) as session:
            return rehearse_bulletin(session, InMemoryObjectStore(), bulletin, now=now)
    finally:
        engine.dispose()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,default=preview.MANIFEST)
    p.add_argument("--inbox",type=Path,default=ledger.ROOT/"outcomes")
    p.add_argument("--record-predictions",action="store_true")
    p.add_argument("--settle-only",action="store_true")
    sources = p.add_mutually_exclusive_group()
    sources.add_argument("--dry-run-bulletin", type=Path, help="Replay a hash-named OpenLigaDB snapshot in memory")
    sources.add_argument("--collect-dry-run", type=Path, help="Capture todays bulletin in a local directory and rehearse in memory")
    p.add_argument("--final-evidence", type=Path, help="Hash-named explicit final observations for the replay")
    p.add_argument("--as-of", type=datetime.fromisoformat, help="Replay clock with explicit time zone")
    a=p.parse_args()
    if a.final_evidence and not a.dry_run_bulletin:
        p.error("Final evidence is only accepted in isolated snapshot replay")
    if a.collect_dry_run:
        if a.as_of is not None or a.record_predictions or a.settle_only:
            p.error("Collection rehearsal runs by itself on the current Istanbul day")
        receipt = collect_bulletin(datetime.now(ISTANBUL).date(), a.collect_dry_run)
        snapshot = checked_json(receipt["path"])
        result = run_bulletin_rehearsal(snapshot, now=datetime.now(timezone.utc))
        print(json.dumps({"status": "DRY_RUN", "bulletin": receipt, **result}))
        return
    if a.dry_run_bulletin:
        if a.as_of is None or a.as_of.utcoffset() is None or a.record_predictions or a.settle_only:
            p.error("Bulletin rehearsal requires an aware --as-of and runs by itself")
        snapshot = checked_json(a.dry_run_bulletin)
        if a.final_evidence:
            proof = checked_json(a.final_evidence)
            if proof["bulletin_sha256"] != a.dry_run_bulletin.stem:
                p.error("Final evidence belongs to a different bulletin")
            snapshot = {**snapshot, "final_observations": proof["observations"]}
        print(json.dumps({"status": "DRY_RUN", **run_bulletin_rehearsal(snapshot, now=a.as_of)}))
        return
    before=ledger.report()
    result=settle_inbox(a.inbox)
    report={"day":datetime.now(ISTANBUL).date().isoformat(),"before":before,"settlement":result,"promotion":"NO_GO"}
    if not a.settle_only:
        summary,fixtures=preview.build(a.manifest)
        counts=Counter()
        if a.record_predictions:
            for fixture in fixtures:
                status,_=ledger.capture(fixture,summary["archive_sha256"],summary["model_receipt"]);counts[status]+=1
        report.update(archive_sha256=summary["archive_sha256"],europe=summary["europe"],ranking=summary["ranking"],capture=dict(counts))
    report["after"]=ledger.report()
    receipt=write_isolated(report,preview.ROOT/"daily-reports")
    print(json.dumps({"settlement":result,"ledger":report["after"],"capture":report.get("capture",{}),"europe":report.get("europe"),"receipt":receipt,"production":"NO_GO"},ensure_ascii=False))
if __name__=="__main__":main()
