"""Publication receipts are independent of calculation and tied to verified archive bytes."""
from hashlib import sha256
import json

from sqlalchemy import text

from app.analysis.daily_prediction import ISTANBUL, ordered_time
from app.jobs.daily_prediction_worker import archive_stamp, read_record
from app.storage.r2 import InMemoryObjectStore

LEDGER = "daily_prediction_v3_ledger"
RECORD_COLUMNS = """league, season, match_id, model_version, created_at, kickoff, observation_cutoff,
                    source_evidence, training_ids, probabilities, publication_status, published_at,
                    publication_receipt, evaluation_status"""


def receipt_id(key, checksum):
    return sha256(f"{key}:{checksum}".encode()).hexdigest()


def publication_matches(row, key, checksum, record, now, *, archived_at=None, require_commit=False):
    kickoff, created, cutoff, published = (row[name] for name in (
        "kickoff", "created_at", "observation_cutoff", "published_at"))
    source = row["source_evidence"]
    observed = archive_stamp(record["source"]["observed_at"])
    if not ordered_time(kickoff, created, cutoff, published, now, observed):
        return False
    if require_commit:
        committed = row.get("committed_at")
        if (not ordered_time(committed, archived_at) or not created <= archived_at <= published <= committed
                or not committed < kickoff or committed > now):
            return False
    return (row["publication_status"] == "PUBLISHED" and cutoff <= created <= published < kickoff
            and published <= now and observed <= created and observed < kickoff
            and kickoff.astimezone(ISTANBUL).date().isoformat() == record["day"]
            and kickoff == archive_stamp(record["kickoff"])
            and created == archive_stamp(record["created_at"])
            and cutoff == archive_stamp(record["cutoff"])
            and not record["historical"] and record["forecast"]["status"] == "CALIBRATED"
            and bool(record["forecast"]["probabilities"])
            and row["publication_receipt"] == receipt_id(key, checksum)
            and source == {"prediction_key": key, "sha256": checksum, "input_sha256": record["input_sha256"]}
            and row["probabilities"] == record["forecast"]["probabilities"]
            and row["training_ids"] == record["training_ids"]
            and all(row[field] == record[field] for field in ("league", "season", "match_id", "model_version")))


def publish_isolated(session, store, key, expected_sha256):
    """Exercise the publication contract on a PostgreSQL temporary table and fake R2."""
    if (type(store) is not InMemoryObjectStore
            or not session.scalar(text("SELECT to_regclass('pg_temp.daily_prediction_v3_ledger') IS NOT NULL"))):
        raise PermissionError("TEMPORARY_PUBLICATION_LEDGER_REQUIRED")
    candidate = read_record(store, key, expected_sha256)
    if candidate is None:
        raise ValueError("PREDICTION_SNAPSHOT_NOT_FOUND")
    record, checksum = candidate
    now = session.scalar(text("SELECT clock_timestamp()"))
    identity = {field: record[field] for field in ("league", "season", "match_id", "model_version")}
    existing = session.execute(text(f"""
        SELECT {RECORD_COLUMNS} FROM pg_temp.{LEDGER}
        WHERE league=:league AND season=:season AND match_id=:match_id AND model_version=:model_version
    """), identity).mappings().one_or_none()
    if existing is not None:
        if publication_matches(existing, key, checksum, record, now):
            return dict(existing)
        raise ValueError("PUBLICATION_LEDGER_CONFLICT")
    proposed = {**identity, "created_at": archive_stamp(record["created_at"]),
                "kickoff": archive_stamp(record["kickoff"]), "observation_cutoff": archive_stamp(record["cutoff"]),
                "source_evidence": {"prediction_key": key, "sha256": checksum, "input_sha256": record["input_sha256"]},
                "training_ids": record["training_ids"], "probabilities": record["forecast"]["probabilities"],
                "publication_status": "PUBLISHED", "published_at": now,
                "publication_receipt": receipt_id(key, checksum), "evaluation_status": "PENDING"}
    if not publication_matches(proposed, key, checksum, record, now):
        raise ValueError("PUBLICATION_PREMATCH_PROOF_REQUIRED")
    params = {**proposed, **{field: json.dumps(proposed[field]) for field in (
                            "source_evidence", "training_ids", "probabilities")}}
    return dict(session.execute(text(f"""
        INSERT INTO pg_temp.{LEDGER} ({RECORD_COLUMNS})
        SELECT :league, :season, :match_id, :model_version, :created_at, :kickoff, :observation_cutoff,
               CAST(:source_evidence AS jsonb), CAST(:training_ids AS jsonb), CAST(:probabilities AS jsonb),
               :publication_status, :published_at, :publication_receipt, :evaluation_status
        WHERE clock_timestamp() < :kickoff
        RETURNING {RECORD_COLUMNS}
    """), params).mappings().one())
