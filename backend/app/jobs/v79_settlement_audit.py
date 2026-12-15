"""Read-only audit of frozen predictions; no provider, scheduler or publication."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
import os

from app.analysis.v6610_learning import evaluate
from app.storage import v6610
from app.storage.v68 import Reader
from app.storage.r2_daily import instant


def audit(state, now):
    report = evaluate(state, now, 90)
    rows = {r["id"]:r for group in state["days"].values() for r in group}
    by_league = defaultdict(Counter)
    reasons = Counter()
    counts = Counter()
    for mid, markets in report["records"].items():
        p = state["predictions"][mid]["payload"]
        row = rows.get(mid)
        for item in markets.values():
            status = item["status"]
            counts[status] += 1
            by_league[p["league"]][status] += 1
            if status == "pending":
                if row is None:
                    reason = "FIXTURE_MISSING"
                elif instant(p["kickoff"]) > now:
                    reason = "KICKOFF_PENDING"
                elif row["status"] != "FINISHED":
                    reason = "FINAL_SOURCE_OBSERVATION_PENDING"
                elif item["actual"] is None:
                    reason = "MARKET_DATA_MISSING"
                elif p["league"] not in ("de.bl1", "en.pl"):
                    reason = "SECOND_SOURCE_ADAPTER_REQUIRED"
                else:
                    reason = "SECOND_SOURCE_EVIDENCE_PENDING"
                reasons[reason] += 1
    total = counts["correct"]+counts["incorrect"]
    return dict(as_of=now.isoformat(), frozen_predictions=report["predictions"],
        market_records=sum(counts.values()), statuses=dict(counts),
        verified_accuracy=counts["correct"]/total if total else None,
        pending_reasons=dict(reasons), leagues={k:dict(v) for k,v in sorted(by_league.items())},
        r2_writes=0, database_writes=0, provider_requests=0, training=False)


class ReadOnlyClient:
    """Expose only the two operations required by the signed reader."""
    def __init__(self, client):
        self.client = client
    def get_object(self, **kwargs):
        return self.client.get_object(**kwargs)
    def list_objects_v2(self, **kwargs):
        return self.client.list_objects_v2(**kwargs)


def read_state():
    os.environ["MA_ANALIZ_R2_READ_ONLY"]="1"
    public=os.environ.get("MA_ANALIZ_INDEX_PUBLIC_KEY")
    if not public:
        raise SystemExit("MA_ANALIZ_INDEX_PUBLIC_KEY_REQUIRED")
    base=v6610._cold_start()
    reader=Reader(base,public)
    with closing(v6610.open_client()) as client:
        state=reader.poll(ReadOnlyClient(client))
    return state, reader.version


def main():
    state, version = read_state()
    result=audit(state,datetime.now(timezone.utc))
    result["signed_index_version"]=version
    result["scope"]="SIGNED_RELEASE" if version else "PINNED_BASE_ONLY"
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
