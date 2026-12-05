"""Isolated one-match result rehearsal and read-only R2 approval preflight."""
from __future__ import annotations

import argparse
import base64
from datetime import date, datetime, timedelta
from getpass import getpass
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from uuid import UUID

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import ClientError
from sqlalchemy import and_, create_engine, or_, select
from sqlalchemy.orm import Session

from app.api.r2_daily_bulletin import read_day
from app.core.config import Settings
from app.jobs.bundesliga_pipeline import check_pipeline_safety_gates, run_bundesliga_ingest_pipeline
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.final_source_evidence import fetch_pinned, verify_independent_final
from app.jobs.v46_daily_results import (
    STATS_FIELDS, TECHNICAL_FIELDS, daily_lock, isolated_url, now_utc, ordered_pair, reconcile,
)
from app.jobs.verified_daily_archive import BUCKET, LEAGUE, SEASON, plan_verified_finals, rehearse_verified_archive
from app.models import ActiveMatch, MatchResult
from app.providers.openligadb import LICENCE, OpenLigaDBProvider
from app.providers.result_sources import score, utc
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

DAY = date(2026, 12, 5)
PROVIDER_ID = "83259"
MATCH_ID = UUID("5b31e6a2-90b1-570a-9fc3-69fd57eb49e9")
KICKOFF = datetime.fromisoformat("2026-12-05T20:30:00+03:00")
TEAMS = ("Eintracht Frankfurt", "SV Werder Bremen")
SNAPSHOT_KEY = ("prematch-evidence/v1/season=2026-2027/league=de.bl1/date=2026-12-05/"
                "match=aa44741ed9634a32a00517734458065be72d5eb6884c7aec146503ff0963fc41/"
                "model=venue-poisson-v3.1/source=23b9fb81b8a08b3c76737683de4e4bfcfa6626d1654bb446ce6ee918333b5ec9.json")
SNAPSHOT_SHA = "bc0a1b99927f3c7a1847dd2cd3b385c27c2bd9bd9acb37a33e9c265eedd16437"
RESULT_PREFIX = f"verified-match-results-v1/season={SEASON}/league={LEAGUE}/date={DAY}/"
READ_ACTIONS = {"HeadObject", "GetObject", "ListObjectsV2"}
CLIENT_CONFIG = Config(connect_timeout=2, read_timeout=4, retries={"total_max_attempts": 1}, proxies={})


def only_read(model, **kwargs):
    if model.name not in READ_ACTIONS:
        raise PermissionError("RESULT_PILOT_READ_ONLY")


def checked_object(store, key, checksum, limit):
    info = store.head_object(key)
    if info is None:
        return "ABSENT", None
    body = store.get_object_bounded(key, limit)
    if (info.size != len(body) or sha256(body).hexdigest() != checksum
            or info.metadata.get("sha256") != checksum):
        raise ValueError("OBJECT_CHECKSUM_CONFLICT")
    return "EXISTS_VERIFIED", (body, info)


def snapshot_receipt(reads, now):
    _, found = checked_object(reads, SNAPSHOT_KEY, SNAPSHOT_SHA, 1024 * 1024)
    if found is None:
        raise ValueError("PREMATCH_SNAPSHOT_NOT_FOUND")
    body, info = found
    fixture = json.loads(body)["inputs"]["fixture"]
    if ((fixture["id"], fixture["source_match_id"], fixture["league_id"], fixture["season"], fixture["date"],
         fixture["home_team"], fixture["away_team"], fixture["status"], fixture["score"]) !=
            (str(MATCH_ID), PROVIDER_ID, LEAGUE, SEASON, str(DAY), *TEAMS, "SCHEDULED", None)
            or utc(fixture["kickoff_time"]) != KICKOFF or info.last_modified is None
            or info.last_modified + timedelta(seconds=1) >= min(KICKOFF, now)):
        raise ValueError("PREMATCH_SNAPSHOT_IDENTITY_OR_TIME_MISMATCH")
    return {"key": SNAPSHOT_KEY, "sha256": SNAPSHOT_SHA, "last_modified": info.last_modified.isoformat(),
            "status": "VERIFIED"}


def run(engine, source, *, settings, provider, output, clock=now_utc, fetch_independent=fetch_pinned):
    """Keep source reads, isolated SQL, and memory output on separate paths."""
    isolated_url(engine.url)
    check_pipeline_safety_gates(settings)
    if getattr(source, "bucket", None) != BUCKET or type(output) is not InMemoryObjectStore or source is output:
        raise PermissionError("INVALID_PILOT_STORE_SCOPE")
    reads = ArchiveReads(source, 40)
    report = {"mode": "PLAN_ONLY", "bucket": BUCKET, "provider_match_id": PROVIDER_ID, "kickoff": KICKOFF.isoformat(),
              "objects": [], "planned_writes": 0, "production_r2_put": "NOT_RUN", "temporary_scope": "NOT_RUN",
              "field_coverage": dict.fromkeys(STATS_FIELDS, "UNAVAILABLE"),
              "prematch_snapshot": {"key": SNAPSHOT_KEY, "sha256": SNAPSHOT_SHA, "status": "UNVERIFIED"}}
    with daily_lock(engine, DAY) as held, Session(engine) as session:
        if not held:
            return {**report, "status": "ALREADY_RUNNING"}
        identity = and_(ActiveMatch.provider == "openligadb", ActiveMatch.provider_match_id == PROVIDER_ID)
        bindings = session.scalars(select(ActiveMatch).where(or_(ActiveMatch.id == MATCH_ID, identity))
                                  .with_for_update()).all()
        if any((match.id, match.provider, match.provider_match_id, match.league_id, match.season)
               != (MATCH_ID, "openligadb", PROVIDER_ID, LEAGUE, SEASON) for match in bindings):
            return {**report, "stable_uuid": "FAIL", "status": "STABLE_UUID_CONFLICT"}
        try:
            report["prematch_snapshot"] = snapshot_receipt(reads, clock())
        except (ClientError, OSError, TypeError, ValueError, KeyError):
            report["prematch_snapshot"]["status"] = "UNVERIFIED"
        report["ingest"] = run_bundesliga_ingest_pipeline(
            DAY, dry_run=False, settings=settings, session=session,
            provider=SimpleNamespace(get_matches=lambda _: _fetch_fixture(provider, report)),
            stage_observations=True, clock=clock, initial_match_ids={PROVIDER_ID: MATCH_ID},
        )
        if report["ingest"]["status"] != "COMPLETED":
            return {**report, "status": report["ingest"]["status"]}
        match, result = session.execute(select(ActiveMatch, MatchResult)
            .outerjoin(MatchResult, MatchResult.match_id == ActiveMatch.id)
            .where(identity)).one()
        if match.id != MATCH_ID:
            return {**report, "stable_uuid": "FAIL", "status": "STABLE_UUID_CONFLICT"}
        report["stable_uuid"] = "PASS"
        report["match_id"] = str(match.id)
        now = clock()
        try:
            candidates = read_day(reads, LEAGUE, SEASON, DAY, with_receipt=True)
        except (ClientError, OSError, TypeError, ValueError, KeyError):
            candidates = []
        peers = [row for row in candidates if ordered_pair(row) ==
                 ordered_pair({"home_team": TEAMS[0], "away_team": TEAMS[1]})]
        peers = [row for row in peers if row.get("home_team_id") and row.get("away_team_id")
                 and row["home_team_id"] != row["away_team_id"]]
        report["independent_fixture"] = "PASS" if len(peers) == 1 else "PENDING"
        if len(peers) == 1:
            peer = peers[0]
            report["independent_observation"] = {"status": peer["status"], "score": peer["regulation"],
                "source_match_id": peer["source_match_id"], "home_team_id": peer["home_team_id"],
                "away_team_id": peer["away_team_id"], "observed_at": peer["archive_receipt"]["observed_at"],
                "licence": peer["archive_receipt"]["licence"], "source_sha256": peer["archive_receipt"]["raw_sha256"]}
        current_score = report["primary_observation"]["score"]
        if (now <= KICKOFF or report["primary_observation"]["status"] != "FINISHED"
                or report["primary_observation"]["source_explicit_finished"] is not True):
            return {**report, "status": "FINAL_PENDING"}
        if (match.status != "FINISHED" or result is None or len(peers) != 1
                or not isinstance(current_score, (tuple, list)) or len(current_score) != 2
                or score(*current_score) is None):
            return {**report, "status": "FINAL_NOT_INDEPENDENTLY_VERIFIED"}
        if list(current_score) != [result.home_score, result.away_score]:
            return {**report, "status": "FINAL_SCORE_CONFLICT"}
        peer_score = peers[0].get("regulation")
        if not isinstance(peer_score, list) or len(peer_score) != 2 or score(*peer_score) is None:
            return {**report, "independent_final_reason": "INDEPENDENT_ARCHIVE_SCORE_MISSING",
                    "status": "FINAL_NOT_INDEPENDENTLY_VERIFIED"}
        if peer_score != list(current_score):
            return {**report, "status": "FINAL_SCORE_CONFLICT"}
        try:
            declaration = verify_independent_final(peers[0], kickoff=KICKOFF, checked_at=clock(),
                                                   primary_score=current_score, fetch=fetch_independent)
        except (httpx.HTTPError, OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
            known = {"INDEPENDENT_SOURCE_OR_TIME_UNVERIFIED", "INDEPENDENT_SOURCE_SHA256_MISMATCH",
                     "INDEPENDENT_MATCH_IDENTITY_UNVERIFIED", "INDEPENDENT_EXPLICIT_FINAL_OR_KICKOFF_MISSING",
                     "INDEPENDENT_FINAL_SCORE_MISSING", "INDEPENDENT_ARCHIVE_SCORE_MISMATCH", "FINAL_SCORE_CONFLICT"}
            reason = str(exc) if isinstance(exc, ValueError) and str(exc) in known else "PINNED_SOURCE_UNAVAILABLE"
            report["independent_final_reason"] = reason
            return {**report, "status": reason if reason == "FINAL_SCORE_CONFLICT" else "FINAL_NOT_INDEPENDENTLY_VERIFIED"}
        existing_proof = result.verification_receipt
        if existing_proof is not None and existing_proof.get("independent_explicit_final") != declaration:
            return {**report, "status": "STORED_FINAL_EVIDENCE_CONFLICT"}
        outcome = reconcile(session, [(match, result)], peers, DAY, clock())[0]["status"]
        if outcome != "FINAL_VERIFIED":
            return {**report, "status": outcome}
        if existing_proof is None:
            result.verification_receipt = {**result.verification_receipt, "independent_explicit_final": declaration,
                                           "primary_explicit_finished": True}
        report["independent_final"] = declaration
        session.commit()
        if report["prematch_snapshot"]["status"] != "VERIFIED":
            return {**report, "status": "PREMATCH_SNAPSHOT_UNVERIFIED"}
        plan = plan_verified_finals(session, DAY, match_id=match.id)
        if plan["status"] != "READY" or plan["verified_results"] != 1:
            return {**report, "status": "SQL_RESULT_PLAN_UNVERIFIED"}
        for metric in json.loads(plan["rows"][0]["technical"]):
            report["field_coverage"][TECHNICAL_FIELDS[metric]] = "AVAILABLE"
        try:
            archive = rehearse_verified_archive(session, DAY, approval_sha256=plan["plan_sha256"],
                                                store=output, match_id=match.id)
        except (ValueError, RuntimeError, OSError):
            return {**report, "final_status": "RESULT_VERIFIED", "status": "ARCHIVE_REHEARSAL_FAILED"}
        if archive["archive_status"] != "VERIFIED_IN_MEMORY" or archive["archive_rows"] != 1:
            return {**report, "status": "ARCHIVE_REHEARSAL_UNVERIFIED"}
        objects = []
        for kind, key, checksum in (
            ("parquet", archive["archive_key"], archive["archive_sha256"]),
            ("manifest", archive["manifest_key"], archive["manifest_sha256"]),
        ):
            body = output.get_object(key)
            try:
                status, _ = checked_object(reads, key, checksum, len(body))
            except (ClientError, OSError, TypeError, ValueError, KeyError):
                status = "UNVERIFIED_OR_CONFLICT"
            objects.append({"kind": kind, "key": key, "sha256": checksum, "size": len(body), "existing": status,
                            "conditional_put": {"If-None-Match": "*", "metadata": {"sha256": checksum}},
                            "readback_required": True, "separate_exact_approval_required": True})
        conflict = any(item["existing"] == "UNVERIFIED_OR_CONFLICT" for item in objects)
        objects[1]["requires_verified_readback_of"] = objects[0]["key"]
        return {**report, "objects": objects, "archive": archive, "final_status": "RESULT_VERIFIED",
                "planned_writes": sum(item["existing"] == "ABSENT" for item in objects) if not conflict else 0,
                "status": "DESTINATION_CONFLICT" if conflict else "AWAITING_EXACT_WRITE_APPROVAL"}


def _fetch_fixture(provider, report):
    row = provider.get_match(PROVIDER_ID)
    if (not row or (row["provider_match_id"], row["league_id"], row["season"], row["match_date"],
                    row["home_team"], row["away_team"], row["home_source_id"], row["away_source_id"], row["licence"])
            != (PROVIDER_ID, LEAGUE, SEASON, DAY, *TEAMS, 91, 134, LICENCE) or row["start_time"] != KICKOFF):
        raise ValueError("PILOT_FIXTURE_IDENTITY_CHANGED")
    report["primary_observation"] = {key: row[key] for key in (
        "status", "score", "home_source_id", "away_source_id", "source_observed_at", "source_sha256",
        "source_explicit_finished", "licence")}
    return [row]


def readonly_scope_probe(report, key, checksum, *, read_store, endpoint, access_id, secret, clock=now_utc,
                         client_factory=boto3.client):
    """Mint a fresh exact-object read session. Return probe results, never credentials."""
    items = [item for item in report.get("objects", []) if (item["key"], item["sha256"]) == (key, checksum)]
    host = re.fullmatch(r"https://([a-f0-9]{32})(?:\.(?:eu|fedramp|us))?\.r2\.cloudflarestorage\.com", endpoint)
    match_path = re.escape(RESULT_PREFIX) + rf"(?:part=match-{MATCH_ID}-sha[a-f0-9]{{64}}\.parquet|manifest-match-{MATCH_ID}\.json)"
    if (report.get("status") != "AWAITING_EXACT_WRITE_APPROVAL" or report.get("bucket") != BUCKET
            or report.get("final_status") != "RESULT_VERIFIED" or len(items) != 1 or not host
            or report.get("match_id") != str(MATCH_ID)
            or not re.fullmatch(match_path, key) or not re.fullmatch(r"[a-f0-9]{64}", checksum)
            or not access_id or not secret or read_store.bucket != BUCKET
            or items[0].get("existing") not in {"ABSENT", "EXISTS_VERIFIED"}):
        raise PermissionError("EXACT_READ_SCOPE_UNVERIFIED")
    snapshot_receipt(ArchiveReads(read_store, 2), clock())
    issued = int(clock().timestamp())
    payload = {"bucket": BUCKET, "actions": ["GetObject", "HeadObject"],
               "paths": {"objectPaths": [key]}, "sub": host[1], "iss": access_id, "aud": endpoint[8:],
               "iat": issued, "exp": issued + 180}

    def encode(body):
        return base64.urlsafe_b64encode(body).rstrip(b"=")

    data = b".".join(encode(json.dumps(value, separators=(",", ":")).encode()) for value in (
        {"alg": "HS256", "typ": "JWT"}, payload))
    jwt = data + b"." + encode(hmac.digest(secret.encode(), data, "sha256"))
    client = client_factory("s3", endpoint_url=endpoint, region_name="auto", aws_access_key_id=access_id,
                            aws_secret_access_key=sha256(jwt).hexdigest(),
                            aws_session_token=base64.b64encode(b"jwt/" + jwt).decode(), config=CLIENT_CONFIG)
    try:
        client.meta.events.register("before-call.s3", only_read)
        _expect_error(lambda: client.head_object(Bucket=BUCKET, Key=SNAPSHOT_KEY), 403, {"403", "AccessDenied", "Forbidden"})
        _expect_error(lambda: client.list_objects_v2(Bucket=BUCKET, MaxKeys=1), 403, {"AccessDenied"})
        if items[0]["existing"] == "ABSENT":
            _expect_error(lambda: client.get_object(Bucket=BUCKET, Key=key), 404, {"NoSuchKey"})
        else:
            value = client.get_object(Bucket=BUCKET, Key=key)
            with value["Body"] as stream:
                body = stream.read(items[0]["size"] + 1)
            if len(body) != items[0]["size"] or sha256(body).hexdigest() != checksum or value["Metadata"].get("sha256") != checksum:
                raise PermissionError("EXACT_READ_SCOPE_UNVERIFIED")
        if clock().timestamp() >= issued + 180:
            raise PermissionError("EXACT_READ_SCOPE_UNVERIFIED")
        return {"status": "PASS", "outside_head": "DENIED", "list": "DENIED", "key": key, "sha256": checksum}
    finally:
        client.close()


def _expect_error(call, status, codes):
    try:
        response = call()
    except ClientError as exc:
        if (exc.response["ResponseMetadata"]["HTTPStatusCode"] == status
                and exc.response["Error"]["Code"] in codes):
            return
    else:
        if "Body" in response:
            response["Body"].close()
    raise PermissionError("EXACT_READ_SCOPE_UNVERIFIED")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--scope-kind", choices=("parquet", "manifest"),
                        help="Recheck one saved proposal with masked local input and a GET/HEAD-only session")
    args = parser.parse_args(argv)
    engine = None
    try:
        cfg = Settings(_env_file=None, bundesliga_ingest_enabled=True, **{
            name: os.getenv(f"DAILY_ANALYSIS_READ_{name.upper()}") or None
            for name in ("r2_endpoint", "r2_bucket", "r2_access_key_id", "r2_secret_access_key")
        })
        source = R2ObjectStore(settings=cfg, client_config=CLIENT_CONFIG)
        source.client.meta.events.register("before-call.s3", only_read)
        output = InMemoryObjectStore()
        try:
            if args.scope_kind:
                report = _saved_scope_probe(args.output_dir, args.scope_kind, source, cfg.r2_endpoint)
            else:
                engine = create_engine(isolated_url(os.getenv("V46_TEST_DATABASE_URL", "")), pool_pre_ping=True)
                with OpenLigaDBProvider(max_retries=1, timeout_seconds=6) as provider:
                    report = run(engine, source, settings=cfg, provider=provider, output=output)
        finally:
            source.client.close()
        if not args.scope_kind:
            args.output_dir.mkdir(parents=True, exist_ok=False)
            for item in report["objects"]:
                (args.output_dir / _filename(item["kind"])).write_bytes(output.get_object(item["key"]))
            (args.output_dir / "plan.json").write_text(json.dumps(report, default=str, indent=2) + "\n", encoding="utf-8")
    except Exception:
        print(json.dumps({"status": "BLOCKED", "production_r2_put": "NOT_RUN"}))
        return 2
    finally:
        if engine is not None:
            engine.dispose()
    print(json.dumps(report, default=str))
    return 0 if report["status"] in {"FINAL_PENDING", "FINAL_NOT_INDEPENDENTLY_VERIFIED",
                                     "AWAITING_EXACT_WRITE_APPROVAL", "PASS"} else 2


def _filename(kind):
    return "result.parquet" if kind == "parquet" else "result.json"


def _saved_scope_probe(directory, kind, source, endpoint):
    plan = json.loads((directory / "plan.json").read_bytes())
    if plan.get("status") != "AWAITING_EXACT_WRITE_APPROVAL":
        raise PermissionError("EXACT_READ_SCOPE_UNVERIFIED")
    item, = [item for item in plan["objects"] if item["kind"] == kind]
    body = (directory / _filename(kind)).read_bytes()
    if len(body) != item["size"] or sha256(body).hexdigest() != item["sha256"] or not sys.stdin.isatty():
        raise PermissionError("EXACT_READ_SCOPE_UNVERIFIED")
    return readonly_scope_probe(plan, item["key"], item["sha256"], read_store=source,
        endpoint=endpoint.rstrip("/"), access_id=getpass("R2 Access Key ID: "),
        secret=getpass("R2 Secret Access Key: "))


if __name__ == "__main__":
    raise SystemExit(main())
