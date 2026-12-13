"""Local outbox and isolated readback. No remote writer in this job."""
from datetime import date
from hashlib import sha256

from app.analysis.complete import resolve
from app.jobs.v6610_daily import checkpoint, restore, clock, exclusive
from app.storage.r2_daily import IST, instant
from app.storage.v671 import key, package, validate


def stage(root, usage):
    from app.api.local_archive import _r2_archive
    with exclusive(root):
        state = restore(root)
        # restore() and tick() share the same verified process cache.
        # Account for the seed only when this is the first read on an idle tick.
        if not usage["list"]:
            for field in ("get", "list", "bytes"):
                usage[field] += state["usage"][field]
        today = clock().astimezone(IST).date()
        analyses = state.setdefault("analyses", {})
        history = None
        pins = {}
        folder = root/"outbox"
        for day, rows in sorted(state["days"].items()):
            if not -1 <= (today - date.fromisoformat(day)).days <= 7:
                continue
            for row in rows:
                mid = row["id"]
                pred = state["predictions"].get(mid)
                if not pred or mid in analyses:
                    continue
                if (instant(pred["payload"]["kickoff"]) <= clock()
                        and not (root/"analyses"/(mid+"-"+pred["sha256"]+".json")).exists()):
                    continue
                if history is None:
                    history = _r2_archive(usage=usage)
                result = resolve(row, pred, history[0].values(), history[2],
                                 capture=True, directory=root/"analyses")
                if result:
                    analyses[mid] = result
            raw = package(state, day)
            pin = sha256(raw).hexdigest()
            validate(raw, day, pin)
            path = folder/key(day, pin)
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                tmp = path.with_suffix(".partial")
                tmp.write_bytes(raw)
                tmp.replace(path)
            if path.read_bytes() != raw:
                raise ValueError("OUTBOX_CONFLICT")
            pins[day] = pin
        checkpoint(root/"state.json", state)
        checkpoint(root/"pins.json", pins)
        return dict(pins=pins, analyses=len(analyses), settlements=len(state["settlements"]))
