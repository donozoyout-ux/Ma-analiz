"""V8 cloud entry point: verified read-only audit; no provider or publication."""
import json
import os
from datetime import datetime, timezone

from app.jobs.v79_settlement_audit import audit, read_state


def preflight():
    if os.getenv("MA_ANALIZ_STORAGE_MODE") != "r2_only":
        raise PermissionError("R2_ONLY_REQUIRED")
    if os.getenv("MA_ANALIZ_R2_READ_ONLY") != "1":
        raise PermissionError("READ_ONLY_REQUIRED")
    if os.getenv("MA_ANALIZ_V6610") != "1":
        raise PermissionError("SIGNED_READER_REQUIRED")
    forbidden = ("DATABASE_URL", "DAILY_ANALYSIS_READ_DATABASE_URL",
                 "MA_ANALIZ_INDEX_PRIVATE_KEY", "WORKER_SIGNING_FILE",
                 "DAILY_ANALYSIS_APPROVED_PLAN_SHA256", "MA_ANALIZ_WORKER_STATE")
    if any(os.getenv(k) for k in forbidden):
        raise PermissionError("UNSAFE_CLOUD_CONFIGURATION")
    if os.getenv("DAILY_ANALYSIS_PUBLISH_ENABLED", "false").lower() != "false":
        raise PermissionError("PUBLICATION_DISABLED")
    state, version = read_state()
    if not version:
        raise ValueError("SIGNED_RELEASE_NOT_CONFIRMED")
    return dict(**audit(state, datetime.now(timezone.utc)),
                signed_index_version=version, mode="CLOUD_READ_ONLY",
                production_r2_put="NOT_RUN", scheduler_active=False)


if __name__ == "__main__":
    print(json.dumps(preflight(), ensure_ascii=False, indent=2))
