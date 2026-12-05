"""Manual, explicit-approval-only Bundesliga prematch R2 pilot.

This module is not imported by the production API, cron, or GitHub workflow.
The default entry point creates only an InMemoryObjectStore plan. A separate
operator must supply both an independently scoped writer and exact-key grants.
"""
from datetime import date, datetime
from types import SimpleNamespace
from urllib.parse import urlsplit
from collections import Counter

from app.analysis import prematch_evidence as evidence
from app.analysis.r2_match_analysis import ISTANBUL
from app.api.r2_daily_bulletin import _season
from app.jobs.prematch_dry_run import run as run_dry
from app.jobs.european_league_r2 import BUCKET
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

LEAGUE = "de.bl1"
MAX_PILOT = 3
MAX_READS = 300


def writer_with_temporary_credentials(*, day, endpoint, access_key_id,
                                      secret_access_key, session_token,
                                      verified_prefix):
    """Create an isolated S3 writer using externally issued scoped credentials.

    This does not mint/verify Cloudflare permissions. The operator must verify
    the Cloudflare-issued session is restricted to this exact date prefix.
    Never pass the long-lived production R2 token here.
    """
    expected = evidence.scope_prefix(evidence.EVIDENCE, LEAGUE,
                                     _season(day), day.isoformat())
    url = urlsplit(endpoint)
    if (type(day) is not date or verified_prefix != expected
            or url.scheme != "https" or not url.hostname
            or not url.hostname.endswith(".r2.cloudflarestorage.com")
            or not all(isinstance(value, str) and value.strip() for value in
                       (access_key_id, secret_access_key, session_token))):
        raise PermissionError("PILOT_TEMP_CREDENTIALS_UNVERIFIED")
    # A session token is mandatory; the regular permanent production token is
    # intentionally not accepted for a pilot write.
    cfg = SimpleNamespace(r2_configured=True, r2_bucket=BUCKET,
                          r2_endpoint=endpoint, r2_region="auto",
                          r2_access_key_id=access_key_id,
                          r2_secret_access_key=secret_access_key)
    writer = R2ObjectStore(settings=cfg, session_token=session_token)
    writer._pilot_session_scoped = True
    writer._pilot_scope_prefix = expected
    return writer


def plan(day, read_store, *, clock=None, max_matches=3, fixture_loader=None):
    """Build 1–3 exact-object proposals from genuine point-in-time fixtures.

    A plan does not grant permission to persist any object.
    """
    clock = clock or (lambda: datetime.now(ISTANBUL))
    now = clock()
    if (type(day) is not date or not 1 <= max_matches <= MAX_PILOT
            or day != now.astimezone(ISTANBUL).date()):
        raise ValueError("PILOT_SCOPE_INVALID")
    scratch = InMemoryObjectStore()
    options = {"league": LEAGUE, "output": scratch, "max_matches": max_matches,
               "max_reads": MAX_READS, "max_groq_calls": 0, "clock": clock}
    if fixture_loader is not None:
        options["fixture_loader"] = fixture_loader
    result = run_dry(day, read_store, **options)
    proposals = []
    matched = set()
    prefix = evidence.scope_prefix(evidence.EVIDENCE, LEAGUE, _season(day), day.isoformat())
    for info in scratch.list_objects_bounded(prefix, MAX_PILOT):
        captured, receipt = evidence.read_snapshot(scratch, info.key, clock())
        fixture = captured["inputs"]["fixture"]
        if (fixture["league_id"] != LEAGUE or fixture["date"] != day.isoformat()
                or fixture["id"] in matched
                or evidence.stamp(fixture["kickoff_time"]) <= clock()):
            raise ValueError("PILOT_EVIDENCE_SCOPE_INVALID")
        matched.add(fixture["id"])
        proposals.append({
            "match_id": fixture["id"], "day": day.isoformat(),
            "league": LEAGUE, "kickoff": fixture["kickoff_time"],
            "key": receipt["key"], "sha256": receipt["sha256"],
            "exact_object_approval": evidence.fingerprint(
                {"key": receipt["key"], "sha256": receipt["sha256"]}),
        })
    if len(proposals) > MAX_PILOT or len(proposals) > max_matches:
        raise ValueError("PILOT_TOO_MANY_OBJECTS")
    return {"mode": "PLAN_ONLY", "day": day.isoformat(), "league": LEAGUE,
            "max_matches": max_matches, "objects": proposals,
            "blocked_leagues": result["blocked_leagues"],
            "skipped": result["skipped"], "source_failures": result["sources"],
            "r2_read_operations": result["metrics"]["r2_operations"],
            "groq_calls": 0, "persisted": 0}, scratch


def apply_exact_plan(planned, scratch, writer, *, approvals, clock=None,
                     scoped_credentials_verified=False):
    """Explicit, one-shot R2 append-only pilot; never called by a scheduled job.

    approvals must be a human-reviewed exact key -> approval digest mapping.
    The writer must use separately provisioned prefix-scoped R2 credentials.
    No SQL, forecast publication, deletion, or other namespace is touched.
    """
    clock = clock or (lambda: datetime.now(ISTANBUL))
    now = clock()
    items = planned.get("objects", [])
    if (planned.get("mode") != "PLAN_ONLY" or planned.get("league") != LEAGUE
            or planned.get("day") != now.astimezone(ISTANBUL).date().isoformat()
            or not 1 <= len(items) <= MAX_PILOT
            or type(scratch) is not InMemoryObjectStore
            or not isinstance(writer, R2ObjectStore) or writer.bucket != BUCKET
            or scoped_credentials_verified is not True
            or getattr(writer, "_pilot_session_scoped", False) is not True
            or getattr(writer, "_pilot_scope_prefix", None) != evidence.scope_prefix(
                evidence.EVIDENCE, LEAGUE, _season(now.astimezone(ISTANBUL).date()),
                now.astimezone(ISTANBUL).date().isoformat())
            or type(approvals) is not dict
            or set(approvals) != {row["key"] for row in items}):
        raise PermissionError("PILOT_NOT_AUTHORIZED")

    # Validate every object, every grant, and every current kickoff *before*
    # initiating the first network write. On a later failure leave prior
    # immutable objects in place and report a partial write; never roll back.
    prepared = []
    ids = set()
    for item in items:
        key = item["key"]
        record, receipt = evidence.read_snapshot(
            scratch, key, clock(), expected_sha=item["sha256"])
        fixture = record["inputs"]["fixture"]
        expected_approval = evidence.fingerprint(
            {"key": key, "sha256": receipt["sha256"]})
        if (fixture["league_id"] != LEAGUE or fixture["date"] != planned["day"]
                or fixture["id"] != item["match_id"] or fixture["id"] in ids
                or evidence.evidence_key(record) != key
                or not key.startswith(evidence.scope_prefix(
                    evidence.EVIDENCE, LEAGUE, fixture["season"], planned["day"]))
                or evidence.stamp(fixture["kickoff_time"]) <= clock()
                or item["exact_object_approval"] != expected_approval
                or approvals[key] != expected_approval):
            raise PermissionError("PILOT_OBJECT_GRANT_INVALID")
        ids.add(fixture["id"])
        prepared.append((key, record, expected_approval))

    stored = []
    for key, record, digest in prepared:
        if evidence.stamp(record["inputs"]["fixture"]["kickoff_time"]) <= clock():
            raise ValueError("PILOT_PREMATCH_WINDOW_CLOSED")
        # save_snapshot uses a conditional PUT and verifies provider-backed
        # metadata/SHA-256/readback even when the object already exists.
        _, proof, created = evidence.save_snapshot(
            writer, record, clock=clock, approved_write=digest)
        stored.append({"key": proof["key"], "sha256": proof["sha256"],
                       "archived_at": proof["archived_at"],
                       "result": "CREATED" if created else "IDEMPOTENT_REUSED"})
    return {"mode": "APPEND_ONLY_PILOT", "league": LEAGUE,
            "day": planned["day"], "objects": stored,
            "counts": dict(Counter(item["result"] for item in stored)),
            "sql_writes": 0, "groq_calls": 0, "cron": False,
            "retention_delete": False, "prediction_publication": False}
