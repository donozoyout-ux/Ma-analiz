"""Read-only production handoff preflight. No writes or provider requests.

Run on the Windows producer with its actual state directory and configured
read-only R2 profile. Do not pass credentials on the command line.
"""
from argparse import ArgumentParser
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from app.jobs import v6610_daily as worker
from app.jobs.v79_settlement_audit import read_state, audit
from app.jobs.v803_cloud_tick import ensure_preserved
from app.storage.r2_daily import canonical


def inspect_handoff(root, signed, version, now, limit):
    if not version:
        raise ValueError("SIGNED_RELEASE_REQUIRED")
    with worker.exclusive(root):
        local=worker.read_file(root/"state.json")
        quota=worker.read_file(root/"quota.json")
        ensure_preserved(signed,local)
        day=now.astimezone(timezone.utc).date().isoformat()
        if quota["day"]!=day:
            raise ValueError("CURRENT_UTC_QUOTA_REQUIRED")
        if (type(quota["requests"]) is not int or not 0<=quota["requests"]<=limit
                or type(quota["blocked"]) is not bool):
            raise ValueError("QUOTA_HANDOFF_INVALID")
        report=audit(signed,now)
        state_bytes=len(canonical(local))
        # Illustrative journal growth, NOT a real account usage measurement.
        return dict(signed_version=version,
                    signed_predictions=len(signed["predictions"]),
                    local_predictions=len(local["predictions"]),
                    signed_market_records=report["market_records"],
                    local_matches=sum(map(len,local["days"].values())),
                    quota_day=day,local_reserved=quota["requests"],blocked=quota["blocked"],
                    quota_limit=limit,state_bytes=state_bytes,
                    illustrative_96_state_revisions_per_day_bytes=state_bytes*96*30,
                    local_task_stopped_verified=False,
                    production_r2_put="NOT_RUN",provider_requests=0,
                    activation_ready=False)


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--limit",type=int,required=True)
    args=parser.parse_args()
    if not 1<=args.limit<=6000:
        raise ValueError("QUOTA_LIMIT")
    if not worker.v6610.enabled() or os.getenv("MA_ANALIZ_R2_READ_ONLY")!="1":
        raise PermissionError("R2_READ_ONLY_REQUIRED")
    if any(os.getenv(k) for k in ("DATABASE_URL","MA_ANALIZ_INDEX_PRIVATE_KEY","WORKER_SIGNING_FILE")):
        raise PermissionError("UNSAFE_PROFILE")
    if not all((args.state/name).is_file() for name in ("state.json","quota.json")):
        raise ValueError("LOCAL_WORKER_STATE_REQUIRED")
    signed,version=read_state()
    print(json.dumps(inspect_handoff(args.state,signed,version,datetime.now(timezone.utc),args.limit),
                     ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
