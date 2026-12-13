"""One-event, manually authorized, local-only free consensus odds probe."""
import argparse
from datetime import datetime, timezone
from getpass import getpass
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

BASE = "https://sports.bzzoiro.com/api/v2/events/"
FIELDS = ("home_win", "draw", "away_win", "over_15_goals", "under_15_goals",
          "over_25_goals", "under_25_goals", "over_35_goals", "under_35_goals",
          "btts_yes", "btts_no")
MIN_REMAINING = 1500
MAX_BYTES = 2_000_000
LEAGUES = {1, 3, 4, 5, 6, 7, 8, 14, 83}  # TR excluded pending source scope review


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def instant(value):
    require(isinstance(value, str), "TIMESTAMP_MISSING")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(dt.tzinfo is not None, "TIMESTAMP_ZONE")
    return dt.astimezone(timezone.utc)


def quota(headers):
    # Deliberately accept only the documented single football policy form.
    # Unknown, paid/unlimited or ambiguous forms fail closed.
    policy = re.fullmatch(r'"football"\s*;\s*q=(\d+)\s*;\s*w=(\d+)', headers.get("RateLimit-Policy", ""))
    remaining = re.fullmatch(r'"football"\s*;\s*r=(\d+)\s*;\s*t=(\d+)', headers.get("RateLimit", ""))
    require(policy and remaining, "FREE_QUOTA_UNVERIFIED")
    q, w = map(int, policy.groups())
    r, t = map(int, remaining.groups())
    require(q == 7500 and w == 86400 and 0 <= r <= q and 0 < t <= w, "QUOTA_POLICY")
    require(r >= MIN_REMAINING, "QUOTA_RESERVE")
    return r


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(event_id, suffix, token):
    require(type(event_id) is int and event_id > 0 and suffix in ("", "odds/"), "REQUEST_SCOPE")
    url = BASE + str(event_id) + "/" + suffix
    req = Request(url, headers={"Authorization": "Token " + token, "Accept": "application/json",
                               "User-Agent": "MacAnaliz-local-consensus-pilot/1"}, method="GET")
    with build_opener(NoRedirect()).open(req, timeout=15) as res:
        require(res.status == 200, "HTTP_STATUS")
        remaining = quota(res.headers)
        require(res.headers.get_content_type() == "application/json", "CONTENT_TYPE")
        raw = res.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES, "BODY_LIMIT")
    return json.loads(raw), remaining, sha256(raw).hexdigest()


def match_identity(event, expected, now):
    for name in ("id", "league_id", "home_team_id", "away_team_id"):
        require(type(event.get(name)) is int and event[name] == expected[name], "FIXTURE_IDENTITY")
    kickoff = instant(event.get("event_date"))
    require(kickoff == instant(expected["event_date"]), "KICKOFF_MISMATCH")
    require(event.get("status", "").lower() in ("upcoming", "notstarted", "scheduled", "not_started")
            and not event.get("replaced_by") and kickoff > now, "NOT_UPCOMING")
    return kickoff


def normalize(payload, event_id, kickoff, observed):
    require(type(payload.get("event_id")) is int and payload["event_id"] == event_id, "ODDS_IDENTITY")
    updated = instant(payload.get("last_update_at"))
    require(updated <= observed < kickoff and updated < kickoff, "ODDS_TIME")
    raw = payload.get("odds")
    require(isinstance(raw, dict), "ODDS_SHAPE")
    odds = {}
    for field in FIELDS:
        v = raw.get(field)
        require(v is None or (type(v) in (int, float) and math.isfinite(v) and v > 1), "INVALID_DECIMAL_ODDS")
        odds[field] = v
    require(any(v is not None for v in odds.values()), "NO_QUOTED_MARKETS")
    return {"event_id": event_id, "source": "bzzoiro", "kind": "consensus_observation",
            "observed_at": observed.isoformat(), "provider_last_polled_at": updated.isoformat(),
            "kickoff": kickoff.isoformat(), "odds": odds, "opening": None, "closing": None,
            "publishable": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--event-id", type=int, required=True)
    p.add_argument("--league-id", type=int, required=True)
    p.add_argument("--home-id", type=int, required=True)
    p.add_argument("--away-id", type=int, required=True)
    p.add_argument("--kickoff", required=True, help="Exact UTC or offset-aware timestamp from verified local bulletin")
    p.add_argument("--execute", action="store_true")
    a = p.parse_args()
    try:
        expected = dict(id=a.event_id, league_id=a.league_id, home_team_id=a.home_id,
                        away_team_id=a.away_id, event_date=a.kickoff)
        require(a.league_id in LEAGUES and min(a.event_id, a.home_id, a.away_id) > 0
                and a.home_id != a.away_id and instant(a.kickoff) > datetime.now(timezone.utc), "PILOT_SCOPE")
        if not a.execute:
            print("DRY_RUN | 0 requests | 0 production writes")
            return 0
        require(input("Verify existing free account has at least 1502 remaining, IDs from local bulletin; type LOCAL ODDS PILOT: ").strip()
                == "LOCAL ODDS PILOT", "NOT_APPROVED")
        token = getpass("Existing free Bzzoiro API token: ").strip()
        require(bool(token) and not any(c.isspace() for c in token), "TOKEN_FORMAT")
        # Reserve the single attempt before networking. Never delete/reset on error.
        root = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MacAnaliz" / "v74-odds-pilot"
        root.mkdir(parents=True, exist_ok=True)
        utc_day = datetime.now(timezone.utc).date().isoformat()
        with (root / (utc_day + ".attempt")).open("x", encoding="utf-8") as out:
            out.write("Reserved: at most two GETs, no retry.\n")
        event, q1, event_hash = fetch(a.event_id, "", token)
        kickoff = match_identity(event, expected, datetime.now(timezone.utc))
        time.sleep(1)
        require(datetime.now(timezone.utc) < kickoff, "KICKOFF_REACHED")
        payload, q2, odds_hash = fetch(a.event_id, "odds/", token)
        observed = datetime.now(timezone.utc)
        row = normalize(payload, a.event_id, kickoff, observed)
        row.update(event_sha256=event_hash, odds_sha256=odds_hash, quota_after_identity=q1, quota_after_odds=q2)
        with (root / (utc_day + ".json")).open("x", encoding="utf-8") as out:
            json.dump(row, out, ensure_ascii=False, indent=2, allow_nan=False)
        print("LOCAL PASS | quotes:", sum(v is not None for v in row["odds"].values()),
              "| remaining:", q2, "| no opening/closing claim | production writes: 0")
        return 0
    except HTTPError as e:
        print("STOP HTTP", e.code, "| no retry or paid upgrade")
    except (ValueError, TypeError, KeyError, OSError, URLError) as e:
        # Do not print response bodies, URLs with query data, or token-related exceptions.
        print("STOP", str(e) if type(e) is ValueError and re.fullmatch(r"[A-Z_]+", str(e)) else type(e).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
