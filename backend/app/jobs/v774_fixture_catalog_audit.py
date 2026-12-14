"""Read-only catalogue/fixture audit. No archive or worker mutation.

Run from backend with the existing BZZOIRO_API_KEY configuration:
  python -m app.jobs.v774_fixture_catalog_audit
"""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
import re
import unicodedata
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import httpx

from app.archive.bzzoiro_reader import BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS
from app.archive.versioned_archive import CUPS
from app.jobs.european_league_r2 import source_block
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderFailure

IST = ZoneInfo("Europe/Istanbul")
BASE = "https://sports.bzzoiro.com/api/v2/"
PUBLIC = "https://ma-analiz-2.onrender.com/api/v1/fixtures/daily"
PINNED = {**BZZOIRO_LEAGUE_IDS, **{k:v[0] for k,v in CUPS.items()}}
# Local research only, from the V7.7.4 catalogue report; never a production allowlist.
RESEARCH_IDS = {"en.2":"12","en.3":"86","en.4":"87","nl.1":"10","pt.1":"2","sco.1":"13","de.2":"94","gr.1":"24"}
# Exact catalogue names only. No fuzzy matches or inferred provider IDs.
TARGETS = {
    "en.pl": (("England", "United Kingdom"), ("Premier League",)),
    "en.2": (("England", "United Kingdom"), ("Championship", "EFL Championship")),
    "en.3": (("England", "United Kingdom"), ("League One", "EFL League One")),
    "en.4": (("England", "United Kingdom"), ("League Two", "EFL League Two")),
    "de.bl1": (("Germany",), ("Bundesliga",)),
    "de.2": (("Germany",), ("2. Bundesliga", "Bundesliga 2", "2 Bundesliga")),
    "es.1": (("Spain",), ("La Liga", "LaLiga", "Primera Division")),
    "it.1": (("Italy",), ("Serie A",)),
    "fr.1": (("France",), ("Ligue 1",)),
    "be.1": (("Belgium",), ("Pro League", "First Division A", "Jupiler Pro League")),
    "tr.1": (("Turkey", "Türkiye", "Turkiye"), ("Super Lig", "Süper Lig", "Trendyol Süper Lig")),
    "nl.1": (("Netherlands",), ("Eredivisie",)),
    "pt.1": (("Portugal",), ("Primeira Liga", "Liga Portugal", "Liga Portugal Betclic")),
    "gr.1": (("Greece",), ("Super League", "Super League 1", "Super League Greece", "Stoiximan Super League")),
    "sco.1": (("Scotland", "United Kingdom"), ("Premiership", "Scottish Premiership")),
    "uefa.cl": (("Europe", "International", "World", "UEFA"), ("UEFA Champions League", "Champions League")),
    "uefa.el": (("Europe", "International", "World", "UEFA"), ("UEFA Europa League", "Europa League")),
    "uefa.ecl": (("Europe", "International", "World", "UEFA"), ("UEFA Conference League", "UEFA Europa Conference League", "Conference League", "Europa Conference League")),
}


def norm(value):
    if isinstance(value, dict):
        value = value.get("name", "")
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", str(value or "").casefold())
                            if not unicodedata.combining(c)).split())


def resolve(key, catalogue):
    countries, names = TARGETS[key]
    candidates = [r for r in catalogue if norm(r.get("country")) in {norm(c) for c in countries}
                  and norm(r.get("name")) in {norm(n) for n in names}]
    if len(candidates) != 1:
        return None, "CATALOGUE_IDENTITY_UNCONFIRMED"
    row = candidates[0]
    native = str(row.get("id", ""))
    if not native.isdecimal() or int(native) <= 0 or (key in PINNED and PINNED[key] != native):
        return None, "PINNED_LEAGUE_CONFLICT"
    return native, "CATALOGUE_MATCH"


def catalogue(provider):
    rows = []
    offset = 0
    while True:
        page = provider._get("leagues/", params={"limit": 200, "offset": offset}, use_cache=False)
        batch = page["results"]
        if not isinstance(batch, list) or len(batch)>200 or not all(isinstance(r, dict) for r in batch):
            raise ValueError("CATALOGUE_SCHEMA")
        rows.extend(batch)
        if len(rows)>1000 or len({str(r["id"]) for r in rows}) != len(rows):
            raise ValueError("CATALOGUE_DUPLICATE_OR_LIMIT")
        if not page.get("next"):
            if type(page.get("count")) is not int or page["count"] != len(rows):
                raise ValueError("CATALOGUE_INCOMPLETE")
            return rows
        if not batch:
            raise ValueError("CATALOGUE_EMPTY_PAGE")
        offset += len(batch)


def season_for(provider, key, native, day):
    year = day.year - int(day.month < 7)
    season = f"{year}-{year+1}"
    expected = BZZOIRO_SEASON_IDS.get((key,season))
    if key in CUPS and season == "2026-2027":
        expected = CUPS[key][1]
    options = provider.list_seasons(native)
    matches = []
    for row in options:
        try:
            start = date.fromisoformat(str(row.get("start_date"))[:10])
            end = date.fromisoformat(str(row.get("end_date"))[:10])
        except ValueError:
            continue
        if start <= day <= end:
            matches.append(str(row["id"]))
    if len(matches) != 1 or not matches[0].isdecimal() or (expected and expected != matches[0]):
        return None
    return matches[0]


def fixture_rows(provider, native, sid, day):
    end = day + timedelta(days=1)
    page = provider.list_events(league_id=native, season_id=sid, date_from=day-timedelta(days=1),
                                date_to=end, limit=200)
    rows = page["results"]
    if page["next"] or page["count"] != len(rows) or len(rows)>200:
        raise ValueError("FIXTURES_INCOMPLETE")
    out = []
    seen = set()
    for raw in rows:
        mid = str(raw["id"])
        if (str(raw["league_id"])!=native or str(raw["season_id"])!=sid or not mid.isdecimal()
                or mid in seen):
            raise ValueError("FIXTURE_SCOPE_OR_DUPLICATE")
        seen.add(mid)
        kickoff = datetime.fromisoformat(raw["event_date"].replace("Z","+00:00"))
        if kickoff.tzinfo is None:
            raise ValueError("KICKOFF_TIMEZONE")
        local = kickoff.astimezone(IST)
        if not day <= local.date() <= end:
            continue
        teams = [raw.get(s+"_team_id") for s in ("home","away")]
        if any(type(t) is not int or t<=0 for t in teams) or teams[0]==teams[1]:
            raise ValueError("TEAM_IDENTITY")
        out.append(dict(id=str(uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{mid}")),
                        date=local.date().isoformat(), kickoff=local.isoformat(),
                        home=raw["home_team"], away=raw["away_team"], status=raw["status"]))
    return out


def public_bulletin(day):
    try:
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            response = client.get(PUBLIC, params={"day":day.isoformat()})
            response.raise_for_status()
            body = response.json()
        if not isinstance(body["matches"], list):
            raise ValueError("BULLETIN_SCHEMA")
        return body["matches"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def run(day, provider, counter, *, probe_new=False):
    catalog = catalogue(provider)
    public = {d.isoformat():public_bulletin(d) for d in (day,day+timedelta(days=1))}
    report = []
    used = set()
    for key in TARGETS:
        native, state = resolve(key,catalog)
        countries, names = TARGETS[key]
        candidates = [r for r in catalog if norm(r.get("country")) in {norm(c) for c in countries}]
        row = dict(league=key, provider_id=native, status=state, dates=[],
                   country_catalogue=[{k:r.get(k) for k in ("id","name","country")} for r in candidates] if native is None else [],
                   existing_fixture_scope=key in PINNED and key != "tr.1")
        report.append(row)
        if native is None:
            continue
        if native in used:
            row["status"]="DUPLICATE_NATIVE_ID"
            continue
        used.add(native)
        # Discoverable metadata does not establish licence or new production scope.
        year=day.year-int(day.month<7)
        if key in BZZOIRO_LEAGUE_IDS and source_block(key,f"{year}-{year+1}"):
            row["status"]="BLOCKED_SOURCE_LICENSE"
            row["provider_fixture_query_attempted"]=False
            row["blocked_by"]="LOCAL_SOURCE_POLICY"
            continue
        try:
            sid=season_for(provider,key,native,day)
            if not sid:
                row["status"]="SEASON_UNCONFIRMED"
                continue
            row["season_id"]=sid
            if key not in PINNED and not (probe_new and RESEARCH_IDS.get(key)==native):
                row["status"]="CATALOGUE_ONLY_POLICY_REVIEW_REQUIRED"
                continue
            row["provider_fixture_query_attempted"]=True
            events=fixture_rows(provider,native,sid,day)
            row["status"]="OBSERVED_NOT_CALENDAR_CERTIFIED" if key in PINNED else "RESEARCH_ONLY_FIXTURES_OBSERVED"
            for stamp, bulletin in public.items():
                current=[r for r in events if r["date"]==stamp]
                saved=None if bulletin is None else [r for r in bulletin if r.get("league_id")==key]
                ids=set() if saved is None else {r.get("id") for r in saved}
                row["dates"].append(dict(date=stamp,provider_count=len(current),
                    bulletin_count=None if saved is None else len(saved),
                    unmatched_provider_rows=None if saved is None else [r for r in current if r["id"] not in ids]))
        except (ProviderFailure, ValueError, KeyError, TypeError) as exc:
            row["status"]="SOURCE_OR_VALIDATION_FAILED"
            row["error_type"]=type(exc).__name__
    return dict(day=day.isoformat(), catalogue_count=len(catalog),
                catalogue=[{k:r.get(k) for k in ("id","name","country","code")} for r in catalog],
                provider_requests=counter["requests"], leagues=report, r2_writes=0,
                database_writes=0, training=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(IST).date())
    parser.add_argument("--probe-new-leagues", action="store_true", help="Local research GET only for eight catalogue-confirmed new leagues; does not enable production")
    args=parser.parse_args()
    counter={"requests":0}
    def guard(request):
        if (request.method!="GET" or str(request.url.host)!="sports.bzzoiro.com"
                or request.url.scheme!="https" or not request.url.path.startswith("/api/v2/")):
            raise ValueError("PROVIDER_REQUEST_SCOPE")
        if counter["requests"]>=50:
            raise ValueError("AUDIT_BUDGET_EXHAUSTED")
        counter["requests"]+=1
    with httpx.Client(timeout=15, follow_redirects=False, event_hooks={"request":[guard]}) as client:
        provider=BzzoiroProvider(base_url=BASE,client=client,cache_enabled=False,daily_request_limit=50)
        print(json.dumps(run(args.day,provider,counter,probe_new=args.probe_new_leagues),ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
