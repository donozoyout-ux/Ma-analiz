"""Optional, externally pinned, read-only daily bundles beyond the frozen seed."""
from contextlib import closing
from datetime import date
from hashlib import sha256
import json
import re
from uuid import NAMESPACE_URL, uuid5

from app.archive.bzzoiro_reader import BZZOIRO_LEAGUE_IDS
from app.jobs.european_league_r2 import source_block
from app.jobs.v667_transfer import BUCKET
from app.storage.v6610 import HISTORY_SHA
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_daily import canonical, instant, prepare
from app.storage.r2_prediction_ledger import capture


def extend(client, base, pins):
    if not isinstance(pins, dict):
        raise ValueError("PACKAGE_PINS")
    if not pins:
        return base
    # Failed validation must not partially extend the caller's trusted seed.
    base = dict(base, days=dict(base["days"]), predictions=dict(base["predictions"]), usage=dict(base["usage"]))
    seen = {r["id"] for rows in base["days"].values() for r in rows}
    start = max(base["days"])
    for stamp, pin in sorted(pins.items()):
        day = date.fromisoformat(stamp)
        if stamp != day.isoformat() or stamp <= start or not re.fullmatch("[a-f0-9]{64}", pin):
            raise ValueError("PACKAGE_SCOPE")
        obj = client.get_object(Bucket=BUCKET, Key=f"v6611/daily/{stamp}/{pin}.json")
        with closing(obj["Body"]) as stream:
            length = obj["ContentLength"]
            if not 0 < length <= 2_000_000:
                raise ValueError("PACKAGE_SIZE")
            raw = stream.read(length+1)
        if len(raw) != length or sha256(raw).hexdigest() != pin:
            raise ValueError("PACKAGE_HASH")
        doc = json.loads(raw)
        bulletin = doc["bulletin"]
        if (doc["schema"] != 1 or doc["publishable"] is not False or bulletin["failures"]
                or prepare(day, bulletin, instant(bulletin["observed_at"])) != bulletin):
            raise ValueError("PACKAGE_BULLETIN")
        rows = {r["id"]: r for r in bulletin["matches"]}
        for mid, r in rows.items():
            native = r["source_match_id"]
            league = r["league_id"]
            if league in BZZOIRO_LEAGUE_IDS:
                if source_block(league, r["season"]):
                    raise ValueError("PACKAGE_LICENSE")
            elif league not in ("uefa.cl", "uefa.el", "uefa.ecl"):
                raise ValueError("PACKAGE_LEAGUE")
            if (mid in seen or r["source"] != "bzzoiro" or not native.isdecimal()
                    or mid != str(uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{native}"))
                    or not r["kickoff_time"] or r["home_provider_team_id"] == r["away_provider_team_id"]
                    or any(type(r[s+"_provider_team_id"]) is not int or r[s+"_provider_team_id"] <= 0
                           for s in ("home", "away"))):
                raise ValueError("PACKAGE_IDENTITY")
        scratch = InMemoryObjectStore()
        for saved in doc["predictions"]:
            p = saved["payload"]
            mid, f = p["match_id"], p["forecast"]
            created = instant(p["created_at"])
            if (mid not in rows or mid in base["predictions"] or f["publishable"] is not False
                    or f["archive_sha256"] != HISTORY_SHA or instant(bulletin["observed_at"]) > created
                    or f["bulletin_sha256"] != sha256(canonical(bulletin)).hexdigest()
                    or [t["id"] for t in f["teams"]] !=
                       [str(rows[mid][s+"_provider_team_id"]) for s in ("home", "away")]
                    or capture(scratch, rows[mid], f, now=created)[1] != saved):
                raise ValueError("PACKAGE_PREDICTION")
            base["predictions"][mid] = saved
        seen.update(rows)
        base["days"][stamp] = bulletin["matches"]
        base["usage"]["get"] += 1
        base["usage"]["bytes"] += length
    base["package_pins"] = pins
    return base
