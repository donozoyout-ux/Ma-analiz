"""Isolated cloud-worker integration. Explicit mock transport, no production entry point."""
from copy import deepcopy
from datetime import timezone

import httpx

from app.jobs import v6610_daily as worker
from app.storage.v801_journal import Journal, DurableQuota


def ensure_preserved(base, candidate):
    for field in ("predictions","analyses","settlements","outcomes"):
        if any(candidate.get(field,{}).get(k)!=v for k,v in base.get(field,{}).items()):
            raise ValueError("FROZEN_RECORD_CHANGED")
    rows = {r["id"]:r for group in candidate["days"].values() for r in group}
    if len(rows)!=sum(len(group) for group in candidate["days"].values()):
        raise ValueError("DUPLICATE_MATCH")
    for group in base["days"].values():
        for old in group:
            row=rows.get(old["id"])
            if not row or any(row.get(k)!=old.get(k) for k in
                ("league_id","home_provider_team_id","away_provider_team_id","source_match_id")):
                raise ValueError("FIXTURE_IDENTITY_CHANGED")
            if old.get("status")=="FINISHED" and (row.get("status")!="FINISHED" or row.get("score")!=old.get("score")):
                raise ValueError("FINAL_SCORE_CHANGED")


class CloudQuota:
    def __init__(self, store, limit, now=worker.clock):
        self.store,self.limit,self.now=store,limit,now

    def journal(self, day=None):
        return DurableQuota(self.store,day or self.now().astimezone(timezone.utc).date().isoformat(),self.limit)

    def reserve(self, request):
        if (request.method!="GET" or request.url.scheme!="https"
                or request.url.host not in ("sports.bzzoiro.com","api.openligadb.de")
                or request.url.username or request.url.password):
            raise PermissionError("PROVIDER_SCOPE")
        quota=self.journal()
        quota.reserve()
        request.extensions["v80_quota_day"]=quota.day

    def observe(self,response):
        if response.status_code==429:
            self.journal(response.request.extensions["v80_quota_day"]).block()

    def status(self):
        return self.journal().status()


def bootstrap(store, signed_state, local_state, quota_seed, *, day, limit):
    """Explicit handoff of a real journal is required later; here simulated only."""
    ensure_preserved(signed_state,local_state)
    q=DurableQuota(store,day,limit)
    p=dict(day=day,limit=limit,requests=quota_seed["requests"],blocked=quota_seed["blocked"])
    if quota_seed["day"]!=day or type(p["requests"]) is not int or not 0<=p["requests"]<=limit or type(p["blocked"]) is not bool:
        raise ValueError("HANDOFF_QUOTA")
    head=q.journal.head()
    if head is None:
        q.journal.append(None,p)
    elif head["body"]["payload"]!=p:
        raise ValueError("HANDOFF_QUOTA_CONFLICT")
    journal=Journal(store,"state")
    payload=dict(owner="ISOLATED",active_run=None,state=local_state)
    head=journal.head()
    if head is None:
        return journal.append(None,payload)
    if head["body"]["payload"]!=payload:
        raise ValueError("HANDOFF_STATE_CONFLICT")
    return head


def isolated_tick(store, root, signed_state, run_id, limit, transport, history_loader):
    """Run the actual worker tick with fake HTTP and caller-supplied isolated storage.

    No automatic lock recovery: after an interrupted run, a separate verified
    operator handoff will be required. Do not use with real R2 credentials.
    """
    if not isinstance(transport,httpx.MockTransport):
        raise PermissionError("MOCK_TRANSPORT_REQUIRED")
    if not isinstance(run_id,str) or not run_id:
        raise ValueError("RUN_ID")
    journal=Journal(store,"state")
    head=journal.head()
    if not head:
        raise PermissionError("HANDOFF_REQUIRED")
    payload=head["body"]["payload"]
    if payload["owner"]!="ISOLATED" or payload["active_run"] is not None:
        raise PermissionError("WORKER_ALREADY_CLAIMED")
    state=deepcopy(payload["state"])
    ensure_preserved(signed_state,state)
    head=journal.append(head,dict(payload,active_run=run_id))
    root.mkdir(parents=True,exist_ok=True)
    worker.checkpoint(root/"state.json",state)
    quota=CloudQuota(store,limit,now=worker.clock)

    def checkpoint(candidate):
        nonlocal head
        ensure_preserved(state,candidate)
        ensure_preserved(signed_state,candidate)
        head=journal.append(head,dict(owner="ISOLATED",active_run=run_id,state=candidate))
    
    result=worker.tick(root,technical_review=True,base_state=signed_state,
        quota_override=quota,state_checkpoint=checkpoint,transport=transport,
        history_loader=history_loader)
    latest=worker.read_file(root/"state.json")
    ensure_preserved(state,latest)
    journal.append(head,dict(owner="ISOLATED",active_run=None,state=latest))
    return result


def recover_isolated(store, signed_state, *, stopped_run, expected_sha256):
    """Explicit recovery rehearsal only; caller must have stopped the old runner.

    The revision and run ID bind the recovery to the inspected checkpoint.
    Never reset quota or infer termination from a timeout.
    """
    journal=Journal(store,"state")
    head=journal.head()
    if head is None or head["sha256"]!=expected_sha256:
        raise PermissionError("RECOVERY_REVISION_CHANGED")
    payload=head["body"]["payload"]
    if (payload["owner"]!="ISOLATED" or not stopped_run
            or payload["active_run"]!=stopped_run):
        raise PermissionError("RECOVERY_RUN_MISMATCH")
    ensure_preserved(signed_state,payload["state"])
    return journal.append(head,dict(payload,active_run=None))
