"""One explicitly invoked tick. No daemon, R2 mutation, SQL, or startup hooks."""
from argparse import ArgumentParser
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path

from filelock import FileLock
import httpx

from app.analysis.v6610_learning import evaluate
from app.core.config import get_settings
from app.jobs.v666_daily import collect, technical, complete, TECH, predict, clock, parquet
from app.jobs.v66_provider_pilot import team_pair
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.openligadb import OpenLigaDBProvider
from app.storage import v6610
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_daily import IST, canonical, instant
from app.storage.r2_prediction_ledger import digest, write, settle
from hashlib import sha256

TERMINAL = {"FINISHED", "CANCELLED", "CANCELED", "POSTPONED", "REPLACED"}


def read_file(path):
    doc = json.loads(path.read_bytes())
    if digest(doc["payload"]) != doc["sha256"]:
        raise ValueError("STATE_INTEGRITY")
    return doc["payload"]


def checkpoint(path, payload):
    # Only local checkpoints are replaced. A failed write leaves the old complete version readable.
    tmp = path.with_suffix(".partial")
    with tmp.open("wb") as f:
        f.write(canonical(dict(payload=payload, sha256=digest(payload))))
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


@contextmanager
def exclusive(root):
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(str(root/"worker.lock"), timeout=0):
        yield


def restore(root=None, *, base_state=None):
    base = v6610.batch() if base_state is None else base_state
    if root is None or not (root/"state.json").exists():
        return deepcopy(base)
    state = read_file(root/"state.json")
    pins = base.get("package_pins", {})
    known = {r["id"]: r for rows in state["days"].values() for r in rows}
    for day, pin in state.get("package_pins", {}).items():
        if pins.get(day) != pin:
            raise ValueError("PACKAGE_PIN_CHANGED")
    for day in pins:
        for row in base["days"][day]:
            mid = row["id"]
            if mid not in known:
                state["days"].setdefault(day, []).append(deepcopy(row))
            elif any(row[k] != known[mid][k] for k in ("league_id", "home_provider_team_id", "away_provider_team_id")):
                raise ValueError("PACKAGE_FIXTURE_CONFLICT")
            if mid in base["predictions"]:
                state["predictions"].setdefault(mid, deepcopy(base["predictions"][mid]))
    if pins:
        state["package_pins"] = pins
    state["usage"] = base["usage"]
    if any(state["predictions"].get(mid) != p for mid, p in base["predictions"].items()):
        raise ValueError("FROZEN_PREDICTION_CONFLICT")
    for mid, saved in state["predictions"].items():
        if saved.get("publishable") is not False or saved["payload"]["forecast"].get("publishable") is not False:
            raise ValueError("PUBLICATION_DISABLED")
        if digest(saved["payload"]) != saved["sha256"]:
            raise ValueError("PREDICTION_INTEGRITY")
    for mid, saved in state["settlements"].items():
        # Re-run the two-source guards after restart instead of trusting a cached score.
        scratch = InMemoryObjectStore()
        write(scratch, "prediction", state["predictions"][mid]["payload"])
        outcome = state.get("outcomes", {}).get(mid)
        if not outcome or settle(scratch, mid, outcome, now=clock())[1] != saved:
            raise ValueError("SETTLEMENT_INTEGRITY")
    return state


def web_state():
    path = os.getenv("MA_ANALIZ_WORKER_STATE")
    return restore(Path(path) if path else None)


class Quota:
    """Reserve durable daily budget *before* HTTP, including failed connections."""
    def __init__(self, root, limit, now=clock):
        self.path = root/"quota.json"
        self.limit = limit
        self.now = now

    def status(self):
        day = self.now().astimezone(timezone.utc).date().isoformat()
        saved = read_file(self.path) if self.path.exists() else {}
        if saved.get("day") == day:
            return saved
        if saved.get("day", "") > day:
            raise ValueError("CLOCK_REGRESSION")
        return dict(day=day, requests=0, by_host={}, blocked=False)

    def reserve(self, request):
        saved = self.status()
        if saved["blocked"] or saved["requests"] >= self.limit:
            raise RuntimeError("PERSISTENT_QUOTA_EXHAUSTED")
        saved["requests"] += 1
        host = request.url.host
        saved["by_host"][host] = saved["by_host"].get(host, 0) + 1
        checkpoint(self.path, saved)

    def observe(self, response):
        if response.status_code == 429:
            saved = self.status()
            saved["blocked"] = True
            checkpoint(self.path, saved)


def review_days(state, today, *, technical_review=False):
    """Re-query the original provider date, including delayed secondary results."""
    result = []
    for day, rows in state["days"].items():
        if not 0 <= (today-date.fromisoformat(day)).days <= 7:
            continue
        for row in rows:
            mid = row["id"]
            if ((technical_review and row["status"] == "FINISHED" and (not row.get("referee") or
                    not all(complete(row.get(k)) for k in (*TECH, "half_time"))))
                    or row["status"] in {"POSTPONED", "UNCONFIRMED"}
                    or (row["status"] == "FINISHED" and mid in state["predictions"]
                        and mid not in state["settlements"])
                    or (day < str(today) and row["status"] not in TERMINAL)):
                result.append(day)
                break
    return result


def due(now, days, completed, rechecks=()):
    local = now.astimezone(IST)
    day = local.date()
    minute = local.hour*60 + local.minute
    jobs = [f"{day}/{name}" for at, name in ((5, "bulletin"), (480, "fixtures"), (1435, "performance"))
            if minute >= at]
    slot = f"{day}/{minute//15}"
    for offset in (-1, 0, 1):
        for row in days.get(str(day+timedelta(days=offset)), []):
            elapsed = (now - instant(row["kickoff_time"])).total_seconds()/60
            if row["status"] not in TERMINAL:
                if -65 <= elapsed < 0:
                    jobs.append(slot+"/prematch")
                if elapsed >= 95:
                    jobs.append(slot+"/results")
            elif row["status"] == "FINISHED" and (not row.get("referee") or
                                                    not all(complete(row.get(k)) for k in TECH)):
                jobs.append(f"{day}/{local.hour}/technical")
    if rechecks and local.hour % 3 == 0 and local.minute >= 10:
        jobs.append(f"{day}/{local.hour//3}/review")
    return sorted(set(jobs)-set(completed))


# OpenLigaDB season 5996. Scoped pairs, never shared with UEFA or other seasons.
PL_TEAMS = {549:6,5967:16,8796:200,1075:4,370:1,8792:19,4244:12,364:13,2617:18,2942:2,
            8790:5,541:20,8794:7,8793:15,8795:203,438:3,2489:14,2556:17,8791:204,452:9}


def verified_pair(other):
    if other["league_id"]=="de.bl1":
        return team_pair(other)
    if (other["league_id"]!="en.pl" or other.get("provider")!="openligadb"
            or other["season"]!="2026-2027"):
        raise ValueError("UNSUPPORTED_COMPETITION")
    from app.archive.team_identity import resolve_verified_team_id
    names={"FC Arsenal":"Arsenal","FC Liverpool":"Liverpool FC","Brentford F.C.":"Brentford"}
    pair=[]
    for side in ("home","away"):
        name=other[side+"_team"]
        native=PL_TEAMS.get(other.get(side+"_source_id"))
        if not native or native!=resolve_verified_team_id("en.pl",names.get(name,name)):
            raise ValueError("TEAM_ID_CONFLICT")
        pair.append(native)
    if pair[0]==pair[1]:
        raise ValueError("DUPLICATE_TEAM")
    return tuple(pair)


def corroborate(store, row, others, now):
    """Domestic regulation only. Technical markets require their own second observation."""
    if row["league_id"] not in ("de.bl1","en.pl") or row["status"] != "FINISHED" or not complete(row["score"]):
        return None
    candidates = []
    for other in others:
        if (other["league_id"] != row["league_id"] or other["season"] != row["season"]
                or other["status"] != "FINISHED" or other["start_time"] != instant(row["kickoff_time"])):
            continue
        try:
            if tuple(map(str, verified_pair(other))) == tuple(str(row[s+"_provider_team_id"]) for s in ("home", "away")):
                candidates.append(other)
        except ValueError:
            continue
    if len(candidates) != 1 or list(candidates[0].get("score") or []) != row["score"]:
        return None
    other = candidates[0]
    receipts = [
        dict(source="Bzzoiro", observed_at=row["source_observed_at"], score=row["score"], sha256=digest(row)),
        dict(source="OpenLigaDB", observed_at=now.isoformat(), score=list(other["score"]),
             sha256=digest(dict(id=other["provider_match_id"], score=other["score"],
                                kickoff=other["start_time"].isoformat(), teams=verified_pair(other))))]
    outcome = dict(match_id=row["id"], league=row["league_id"], home_team=row["home_team"],
                   away_team=row["away_team"], day=row["date"], status="FINAL", regulation_verified=True,
                   observed_at=now.isoformat(), score=row["score"], source_receipts=receipts)
    return settle(store, row["id"], outcome, now=now)[1], outcome


def snapshot(root, day, rows):
    """Content-addressed local evidence only. Never replace an existing snapshot."""
    folder = root / "snapshots" / date.fromisoformat(day).isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    for suffix, data in (("json", canonical(dict(day=day, matches=rows, publishable=False))),
                         ("parquet", parquet(rows))):
        key = sha256(data).hexdigest()
        path = folder / (key+"."+suffix)
        if not path.exists():
            tmp = folder / (suffix+".partial")
            with tmp.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            tmp.replace(path)
        if sha256(path.read_bytes()).hexdigest() != key:
            raise ValueError("SNAPSHOT_CORRUPTED")


def refresh(state, provider, second, now, history_loader, save, archive_day=None, rechecks=()):
    today = now.astimezone(IST).date()
    yesterday = state["days"].get(str(today-timedelta(days=1)), [])
    previous = str(today-timedelta(days=1)) in rechecks or any(r["status"] not in TERMINAL or (r["status"] == "FINISHED" and
                   (not all(complete(r.get(k)) for k in TECH) or
                    (r["id"] in state["predictions"] and r["id"] not in state["settlements"])))
                   for r in yesterday)
    bulletins, refs = collect(provider, today, close_previous=previous)
    for stamp in sorted(rechecks):
        if date.fromisoformat(stamp) < today-timedelta(days=1):
            older, ids = collect(provider, date.fromisoformat(stamp))
            bulletins.append(older[0])
            refs.update(ids)
    incoming = {}
    known = {r["id"]: r for rows in state["days"].values() for r in rows}
    for bulletin in bulletins:
        for row in bulletin["matches"]:
            mid = row["id"]
            old = known.get(mid)
            if mid in incoming or (old and any(old[k] != row[k] for k in
                                  ("league_id", "home_provider_team_id", "away_provider_team_id"))):
                raise ValueError("FIXTURE_CONFLICT")
            if old and old["status"] == "FINISHED" and old["date"] != row["date"]:
                raise ValueError("FINAL_CONFLICT")
            incoming[mid] = row["date"]
    for day, records in state["days"].items():
        state["days"][day] = [r for r in records if incoming.get(r["id"], day) == day]
    store = InMemoryObjectStore()
    for saved in state["predictions"].values():
        write(store, "prediction", saved["payload"])
    history = None
    for b in bulletins:
        for r in b["matches"]:
            saved = state["predictions"].get(r["id"])
            if saved:
                p = saved["payload"]
                if (p["league"] != r["league_id"]
                        or any(p[s+"_team"] != r[s+"_team"] for s in ("home", "away"))):
                    raise ValueError("PREDICTION_FIXTURE_CHANGED")
                if instant(p["kickoff"]) != instant(r["kickoff_time"]) or r["status"] == "POSTPONED":
                    state.setdefault("schedule_changes", {})[r["id"]] = dict(
                        original=p["kickoff"], current=r["kickoff_time"], status=r["status"])
            if (r["id"] in state["predictions"] or r["status"] not in {"NOT_STARTED", "SCHEDULED"}
                    or instant(r["kickoff_time"]) <= clock()):
                continue
            if history is None:
                history = history_loader()
            created = predict(store, b, history[0].values(), archive_sha=history[2], only_id=r["id"])
            if created:
                state["predictions"][r["id"]] = created[0]
                state.setdefault("evidence", {})[digest(b)] = b
                save()
    windows={}
    for b in bulletins:
        day = b["day"]
        prior = {r["id"]: r for r in state["days"].get(day, [])}
        current = []
        for match in b["matches"]:
            mid = match["id"]
            old = prior.pop(mid, None)
            if old and old["status"] == "FINISHED":
                if old["score"] != match["score"] or match["status"] != "FINISHED":
                    raise ValueError("FINAL_CONFLICT")
                reported = refs.get(("half_time",match["source_match_id"]))
                if old.get("half_time") and reported not in (None,old["half_time"]):
                    raise ValueError("HALF_TIME_CONFLICT")
                if all(complete(old.get(k)) for k in (*TECH, "half_time")) and old.get("referee"):
                    current.append(old)
                    continue
            native = match["source_match_id"]
            row = dict(match, referee_id=refs[native])
            if match["status"] == "FINISHED":
                if instant(match["kickoff_time"]) >= instant(match["source_observed_at"]):
                    raise ValueError("INVALID_FINAL_TIME")
                row.update(technical(provider, native, refs[native]), technical_observed_at=clock().isoformat())
                row["half_time"] = refs.get(("half_time",native))
                if old:
                    for key in (*TECH, "half_time", "referee", "referee_id"):
                        if row[key] is None:
                            row[key] = old.get(key)
                        elif key in TECH and old.get(key):
                            row[key] = [a if a is not None else b for a, b in zip(row[key], old[key])]
            current.append(row)
        for old in prior.values():
            # A missing fixture may have been moved outside this query window.
            if old["status"] not in TERMINAL:
                old = dict(old, status="UNCONFIRMED", score=None)
            current.append(old)
        if archive_day:
            archive_day(day, current)
        state["days"][day] = current
        save()
        waiting = [r for r in current if r["league_id"] in ("de.bl1","en.pl") and r["season"]=="2026-2027" and r["status"] == "FINISHED"
                   and r["id"] in state["predictions"] and r["id"] not in state["settlements"]
                   and instant(r["kickoff_time"]) == instant(state["predictions"][r["id"]]["payload"]["kickoff"])]
        for league, shortcut in (("de.bl1","bl1"),("en.pl","pl")):
            selected = [r for r in waiting if r["league_id"] == league]
            if not selected:
                continue
            stamp = date.fromisoformat(day)
            from app.providers.base import ProviderFailure
            if shortcut not in windows:
                prior_check=state.get("score_checks",{}).get(shortcut)
                if prior_check and now-instant(prior_check)<timedelta(hours=3):
                    continue
                begin=max(date(2026,7,1),today-timedelta(days=7))
                end=min(date(2027,6,30),today+timedelta(days=1))
                if not begin<=stamp<=end:
                    continue
                state.setdefault("score_checks",{})[shortcut]=now.isoformat()
                try:
                    windows[shortcut]=second.get_competition_window(shortcut,begin,end)
                except ProviderFailure:
                    windows[shortcut]=[]
            others=windows[shortcut]
            for r in selected:
                result = corroborate(store, r, others, clock())
                if result:
                    state["settlements"][r["id"]], state.setdefault("outcomes", {})[r["id"]] = result
                    save()


def tick(root, *, refresh_once=False, technical_review=False,
         base_state=None, quota_override=None, state_checkpoint=None,
         transport=None, history_loader=None):
    from app.api.local_archive import _r2_archive
    if not v6610.enabled():
        raise ValueError("R2_ONLY_MODE_REQUIRED")
    with exclusive(root):
        # Check an idle slot without paying for another cold read of the R2 bundle.
        state = read_file(root/"state.json") if (root/"state.json").exists() else None
        cold = state is None
        if cold:
            state = restore(root) if base_state is None else restore(root, base_state=base_state)
        now = clock()
        reviews = review_days(state, now.astimezone(IST).date(), technical_review=technical_review)
        jobs = due(now, state["days"], state.get("completed", []), reviews)
        if refresh_once:
            token = now.astimezone(IST).strftime("%Y-%m-%d/%H%M/manual")
            jobs = [] if token in state.get("completed", []) else [token]
        quota = quota_override if quota_override is not None else Quota(root, get_settings().bzzoiro_daily_request_limit)

        def save():
            if state_checkpoint is not None:
                state_checkpoint(state)
            checkpoint(root/"state.json", state)
        if not jobs:
            idle = dict(get=0, list=0, put=0, delete=0, bytes=0)
            if cold:
                save()
            return dict(status="NOOP", quota=quota.status(), r2=state["usage"] if cold else idle)
        if not cold:
            state = restore(root) if base_state is None else restore(root, base_state=base_state)
        usage = dict(state["usage"])

        if any(not j.endswith("/performance") for j in jobs):
            with httpx.Client(event_hooks={"request": [quota.reserve], "response": [quota.observe]},
                              timeout=18, follow_redirects=False, transport=transport) as client:
                provider = BzzoiroProvider(client=client, cache_enabled=False,
                                           base_url="https://sports.bzzoiro.com/api/v2/")
                second = OpenLigaDBProvider(client=client, max_retries=1)
                refresh(state, provider, second, now, (lambda: _r2_archive(usage=usage)) if history_loader is None else history_loader, save,
                        lambda day, rows: snapshot(root, day, rows),
                        reviews if any(j.endswith("/review") for j in jobs) else ())
        if any(j.endswith("/performance") for j in jobs):
            reports = [evaluate(state, clock(), n) for n in (7, 30, 90)]
            checkpoint(root/(str(now.astimezone(IST).date())+"-performance.json"), reports)
        state["completed"] = sorted(set(state.get("completed", [])) | set(jobs))
        state["last_run"] = clock().isoformat()
        state["last_usage"] = usage
        state["last_quota"] = quota.status()
        save()
        return dict(status="OK", jobs=jobs, quota=quota.status(), r2=usage,
                    predictions=len(state["predictions"]), settlements=len(state["settlements"]))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-once", action="store_true")
    args = parser.parse_args()
    print(json.dumps(tick(Path(os.environ["MA_ANALIZ_WORKER_STATE"]), refresh_once=args.refresh_once)))
