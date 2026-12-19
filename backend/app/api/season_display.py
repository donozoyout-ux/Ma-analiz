"""Read-only detail for verified calendar fixtures. Never extend the signed ledger."""
from datetime import datetime
from itertools import islice
from threading import Lock

_MODEL_LOCKS = [Lock() for _ in range(16)]

from app.analysis.v9 import assess, measurements, side_games, oriented, examples
from app.api.cup_fixture_display import IST, SEASON, match_id

LABELS = {"en.2":"Championship", "nl.1":"Eredivisie", "tr.1":"Süper Lig", "be.1":"Pro League"}


def logo(team):
    if type(team) is int and 0 < team <= 2**31 - 1:
        return f"https://sports.bzzoiro.com/img/team/{team}/"


def profile(games, team, name):
    # Reuse verified detail observations without scheduling extra provider reads.
    from app.api.v9_detail import DETAIL
    with DETAIL.lock:
        extras = {g.event: dict(DETAIL.cache[g.event]) for g in games if g.event in DETAIL.cache}
    samples = {}
    for venue in ("all","home","away"):
        for size in (5,10,20):
            sample = list(islice(side_games(games,team,venue),size))
            scores = [oriented(*item) for item in reversed(sample)]
            form = ["W" if a>b else "D" if a==b else "L" for a,b in scores]
            metrics = measurements(sample,extras)
            values = {}
            for key,field,label in (("goals","own","Atılan gol"),("goals","against","Yenilen gol"),
                                    ("half_goals","own","İlk yarı gol"),("second_goals","own","İkinci yarı gol"),
                                    ("corners","own","Korner"),("half_corners","own","İlk yarı korner"),
                                    ("yellow","own","Sarı kart"),("red","own","Kırmızı kart"),
                                    ("cards","total","Tüm kartlar")):
                m = metrics.get(key,{})
                values[label] = dict(average=m.get(field),sample_size=m.get("n",0))
            samples[f"{venue}-{size}"] = dict(form=dict(matches=len(scores),wins=form.count("W"),form=form),
                                               metrics=values)
    return dict(name=name,samples=samples,logo_url=logo(team))


def lookup(mid, day):
    from app.api.home_calendar import SAVED
    today = datetime.now(IST).date()
    for league in ("nl.1","en.2","tr.1"):
        saved = SAVED.get(league)
        if saved and saved[0] == today:
            for item in saved[2] or []:
                if item.get("id")==mid and item["day"]==day and item.get("_context"):
                    return league,item
    return None


def detail(mid, league, item, query, insights, enrich=True):
    games, ids, native, season, event = item["_context"]
    teams = [item["home"], item["away"]]
    from app.api.v9_detail import DETAIL
    from app.api.saved_analysis import saved, sufficient, combine
    row = None
    if (enrich and query.get("size","10") == "10" and query.get("venue","all") == "all"
            and query.get("competition","all") == "all"):
        row = saved(mid, item["day"], league, teams, item.get("kickoff"), item.get("status"))
        if row and row["report"]["base"] != len(games):
            row = None
        if row and sufficient(row["report"]):
            if insights:
                return row["report"]
            if row.get("profiles") and [p.get("name") for p in row["profiles"]] == teams:
                return dict(id=mid, source="Bzzoiro", technical="IDLE", teams=row["profiles"])
    if not insights:
        state = "IDLE"
        if enrich and league in ("en.2", "nl.1", "tr.1") and item["day"] == str(datetime.now(IST).date()):
            # Only today's requested calendar profiles. Same queue, quota and identity checks.
            recent = [list(islice(side_games(games, t, "all"), 6)) for t in ids]
            _, state = DETAIL.view(recent)
        profiles = [profile(games,t,n) for t,n in zip(ids,teams)]
        if row and row.get("profiles") and [p.get("name") for p in row["profiles"]] == teams:
            for new, old in zip(profiles, row["profiles"]):
                for window, sample in new["samples"].items():
                    prior = old["samples"].get(window, {})
                    if prior.get("form") != sample["form"]:
                        continue
                    for key, metric in prior["metrics"].items():
                        if key in sample["metrics"] and metric["sample_size"] > sample["metrics"][key]["sample_size"]:
                            sample["metrics"][key] = metric
        return dict(id=mid, source="Bzzoiro", technical=state, teams=profiles)
    size, venue = int(query.get("size",10)), query.get("venue","all")
    samples = [list(islice(side_games(games,t,venue),size)) for t in ids]
    cutoff = str(datetime.now(IST).date())
    if row:
        extras, technical = DETAIL.view(samples)
        return combine(row["report"], [measurements(s, extras) for s in samples], technical)
    # Each calendar item belongs to one verified schedule snapshot, replaced on refresh.
    # Cache only the score model. Measurements must see new observations on every poll.
    key = (mid, league, cutoff, tuple(ids), size, venue)
    with _MODEL_LOCKS[hash(mid) % len(_MODEL_LOCKS)]:
        models = item.setdefault("_models", {})
        if key not in models:
            pool = list(examples([(g.day,g.home,g.away,*g.score,g.home_id,g.away_id) for g in games],league))
            models[key] = assess(mid,league,cutoff,samples,pool[::-1])
        model = dict(models[key])
    if enrich:
        extras, technical = DETAIL.view(samples)
        metrics = [measurements(s, extras) for s in samples]
    else:
        from app.api.coupon_models import cached_metrics
        metrics, technical = cached_metrics(samples), "IDLE"
    model.update(id=mid,teams=teams,day=item["day"],cutoff=cutoff,base=len(games),extra=0,
                 state="READY",technical=technical,metrics=metrics,
                 latest=games[0].day if games else None,season_model=item.get("preview"),
                 meetings=[dict(day=g.day,league=league,home=g.home,away=g.away,score=g.score)
                           for g in games if {g.home_id,g.away_id}==set(ids)][:10])
    return model


def additional(day, existing):
    from app.api.home_calendar import calendar, SAVED
    calendar()
    added = []
    known = {r["id"] for r in existing}
    for league in ("tr.1","nl.1","en.2"):
        cached = SAVED.get(league)
        if not cached or cached[0]!=datetime.now(IST).date():
            continue
        for item in cached[2] or []:
            if item["day"]!=day or not item.get("_context") or item["id"] in known:
                continue
            games, ids, native, season, event = item["_context"]
            known.add(item["id"])
            added.append(dict(id=item["id"],date=day,league_id=league,league_name=LABELS[league],
                home_team=item["home"],away_team=item["away"],kickoff_time=item["kickoff"],
                status=item["status"],score=item.get("score"),source="bzzoiro",source_match_id=event,
                home_provider_team_id=ids[0],away_provider_team_id=ids[1],provider_season_id=season,
                season=SEASON,display_only=True,calendar_model=item.get("preview"),calendar_fixture=True,
                recent_form=item["form"]))
    return added


def odds_key(row):
    from app.storage.r2_daily import instant
    found = lookup(row["id"],row["date"])
    if not found:
        return None
    league,item = found
    _,ids,native,season,event = item["_context"]
    if (league!=row["league_id"] or item["kickoff"]!=row["kickoff_time"] or
            item["home"]!=row["home_team"] or item["away"]!=row["away_team"] or match_id(event)!=row["id"]):
        return None
    return int(event),instant(item["kickoff"]),*ids,native,season
