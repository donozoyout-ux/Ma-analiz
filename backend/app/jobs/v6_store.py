"""Reconcile stable match identities and evaluate immutable prediction records."""
from collections import Counter
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo
import json

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from app.analysis.local_calibration import Scores
from app.analysis.local_model_selection import MARKETS
from app.archive.team_identity import resolve_verified_team_id
from app.db.v6_daily import aliases, grades, matches, predictions
from app.jobs.v511_inventory import norm, pair
from app.jobs.v6_prediction_ledger import validate_probs
from app.providers.v6_daily import ISTANBUL, STATS, local_day, utc
from app.providers.v6_team_aliases import ALIASES

TECHNICAL_MARKETS = {f"{field.upper()}_OVER_{line}.5": (field, line) for field, line in MARKETS.items()}
MARKET_NAMES = {"1X2", "OVER_2_5", "BTTS", *TECHNICAL_MARKETS}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


def identity(league, team):
    team = ALIASES.get(league, {}).get(team.casefold(), team)
    known = resolve_verified_team_id(league, team)
    return f"bzzoiro:{known}" if known is not None else f"name:{norm(team)}"


def same_source_identity(item, other):
    return (item["league"], item["season"], identity(item["league"], item["home"]),
            identity(item["league"], item["away"])) == (
                other["league"], other["season"], identity(other["league"], other["home"]),
                identity(other["league"], other["away"]),
            )


def find_match(db, item, home, away, kickoff):
    match_id = db.scalar(select(aliases.c.match_id).where(
        aliases.c.source == item["source"], aliases.c.source_id == item["source_id"]))
    if match_id:
        return db.execute(select(matches).where(matches.c.id == match_id).with_for_update()).mappings().one(), None
    candidates = db.execute(select(matches).where(
        matches.c.league == item["league"], matches.c.season == item["season"],
        matches.c.kickoff.between(kickoff - timedelta(minutes=90), kickoff + timedelta(minutes=90)),
        or_(and_(matches.c.home_identity == home, matches.c.away_identity == away),
            and_(matches.c.home_identity == away, matches.c.away_identity == home)),
    ).with_for_update()).mappings().all()
    if len(candidates) != 1:
        if candidates:
            db.execute(update(matches).where(matches.c.id.in_([row["id"] for row in candidates])).values(
                quarantine={"reason": "AMBIGUOUS_MATCH_IDENTITY", "observation": item}))
        return None, "IDENTITY_CONFLICT" if candidates else None
    candidate = candidates[0]
    if ((candidate["home_identity"], candidate["away_identity"]) != (home, away)
            or item["source"] in candidate["sources"]):
        return candidate, "IDENTITY_CONFLICT"
    return candidate, None


def upsert_observations(db, observations, *, now: datetime, verify=True, allow_create=True):
    """Call under the V6 job advisory lock. One transaction covers aliases and matches."""
    counts = Counter()
    for item in observations:
        result = upsert_observation(db, item, now, verify=verify, allow_create=allow_create)
        counts[result] += 1
    return dict(counts)


def upsert_observation(db, item, now, *, verify, allow_create):
    kickoff = utc(item["kickoff"])
    league, source = item["league"], item["source"]
    home, away = (identity(league, item[side]) for side in ("home", "away"))
    if home == away or kickoff is None:
        return "IDENTITY_CONFLICT"
    row, problem = find_match(db, item, home, away, kickoff)
    if row and ((row["league"], row["home_identity"], row["away_identity"]) != (league, home, away)
                or row["season"] != item["season"]):
        problem = "IDENTITY_CONFLICT"
    if problem:
        if row:
            db.execute(update(matches).where(matches.c.id == row["id"]).values(
                quarantine={"reason": problem, "observation": item}, last_seen=now))
        return problem

    if row is None and not allow_create:
        return "FIXTURE_NOT_REGISTERED"

    source_state = {**row["sources"]} if row else {}
    previous = source_state.get(source)
    previous_seen = utc(previous.get("seen_at")) if previous else None
    if previous_seen and previous_seen > now:
        return "IGNORED_STALE_OBSERVATION"
    if previous and previous["status"] == "REPORTED_FINAL":
        if item["status"] != "REPORTED_FINAL" or item["score"] is None:
            return "IGNORED_FINAL_REGRESSION"
        if previous["score"] is not None and previous["score"] != item["score"]:
            if not verify:
                return "IGNORED_FINAL_CANDIDATE"
            db.execute(update(matches).where(matches.c.id == row["id"]).values(
                quarantine={"reason": "SOURCE_CHANGED_FINAL_SCORE", "observation": item}, last_seen=now))
            return "SCORE_CONFLICT"
    source_state[source] = {**item, "seen_at": now.isoformat()}
    primary = source_state.get("bzzoiro") or item
    final_observations = [v for v in source_state.values()
                          if v["status"] == "REPORTED_FINAL" and utc(v["kickoff"]) < now]
    finals = [v for v in final_observations if v["score"] is not None]
    state = "PENDING_FINAL" if final_observations else primary["status"]
    if state == "REPORTED_FINAL":
        state = "PENDING_FINAL"
    final = row["final"] if row else None
    verified_at = row["verified_at"] if row else None
    quarantine = row["quarantine"] if row else None
    scores = {tuple(v["score"]) for v in finals}
    half = {tuple(v["half_time"]) for v in finals if v["half_time"] is not None}
    if verify and len(scores) > 1:
        quarantine = {"reason": "CROSS_SOURCE_SCORE_CONFLICT", "observations": finals}
    elif verify and len(half) > 1:
        quarantine = {"reason": "CROSS_SOURCE_HALF_TIME_CONFLICT", "observations": finals}
    elif verify and len(finals) == 2 and not quarantine and not final:
        a, b = finals
        if (same_source_identity(a, b) and local_day(a) == local_day(b)
                and abs(utc(a["kickoff"]) - utc(b["kickoff"])) <= timedelta(minutes=15)):
            final = {"score": a["score"], "half_time": list(next(iter(half))) if len(half) == 1 else None,
                     "evidence": sorted(finals, key=lambda v: v["source"])}
            verified_at = now
        else:
            quarantine = {"reason": "FINAL_IDENTITY_OR_KICKOFF_CONFLICT", "observations": finals}

    values = dict(last_seen=max(now, row["last_seen"]) if row else now, sources=source_state, verified_at=verified_at, final=final,
                  quarantine=quarantine, status="VERIFIED_FINAL" if final else state)
    if row:
        match_id = row["id"]
        if not row["final"]:
            values.update(kickoff=utc(primary["kickoff"]), home=primary["home"], away=primary["away"])
        db.execute(update(matches).where(matches.c.id == match_id).values(**values))
    else:
        match_id = digest([source, item["source_id"]])
        db.execute(insert(matches).values(
            **values, id=match_id, league=league, season=item["season"], kickoff=kickoff,
            home=item["home"], away=item["away"], home_identity=home, away_identity=away,
            first_seen=now, statistics=dict.fromkeys(STATS),
        ))
    if not previous:
        db.execute(insert(aliases).values(source=source, source_id=item["source_id"], match_id=match_id))
    return "QUARANTINED" if quarantine else "VERIFIED_FINAL" if final else "UPSERTED"


SOURCE_ZONES = {
    "es.1": "Europe/Madrid", "it.1": "Europe/Rome", "fr.1": "Europe/Paris",
    "be.1": "Europe/Brussels", "pt.1": "Europe/Lisbon", "sco.1": "Europe/London",
}


def verify_openfootball(db, evidence, *, now):
    """Corroborate existing Bzzoiro finals using unambiguous ordered calendar-day identities."""
    counts = Counter()
    grouped = {}
    for item in evidence:
        day = date.fromisoformat(item["source_date"])
        league = item["league"]
        key = day, league, item["season"], identity(league, item["home"]), identity(league, item["away"])
        grouped.setdefault(key, []).append(item)

    for (day, league, season, home, away), items in grouped.items():
        if len(items) != 1 or home == away:
            counts["AMBIGUOUS_ALTERNATIVE_FINAL"] += 1
            continue
        start = datetime.combine(day, time.min, ISTANBUL)
        candidates = db.execute(select(matches).where(
            matches.c.league == league, matches.c.season == season,
            matches.c.home_identity == home, matches.c.away_identity == away,
            matches.c.kickoff >= start, matches.c.kickoff < start + timedelta(days=1),
            matches.c.kickoff < now,
        ).with_for_update()).mappings().all()
        if len(candidates) != 1:
            counts["ALTERNATIVE_IDENTITY_UNMATCHED" if not candidates else "AMBIGUOUS_ALTERNATIVE_FINAL"] += 1
            continue
        row = candidates[0]
        primary = row["sources"].get("bzzoiro")
        if (not primary or primary["status"] != "REPORTED_FINAL" or not primary["score"]
                or row["kickoff"].astimezone(ZoneInfo(SOURCE_ZONES[league])).date() != day
                or row["quarantine"]):
            counts["ALTERNATIVE_UNCONFIRMED"] += 1
            continue
        item = items[0]
        half = {tuple(v["half_time"]) for v in (primary, item) if v["half_time"] is not None}
        if primary["score"] != item["score"] or len(half) > 1:
            db.execute(update(matches).where(matches.c.id == row["id"]).values(
                quarantine={"reason": "CROSS_SOURCE_SCORE_CONFLICT", "observations": [primary, item]}))
            counts["SCORE_CONFLICT"] += 1
        elif not row["final"]:
            db.execute(update(matches).where(matches.c.id == row["id"]).values(
                final={"score": primary["score"], "half_time": list(next(iter(half))) if half else None,
                       "evidence": [primary, item]},
                verified_at=now, status="VERIFIED_FINAL"))
            counts["VERIFIED_FINAL"] += 1
        else:
            counts["EXISTS"] += 1
    return dict(counts)


def record_prediction(db, fixture, *, model, data_sha256, cutoff: date, output, sufficiency):
    """The DB enforces real clock time and current fixture status at insertion."""
    if not output or not output.keys() <= MARKET_NAMES:
        raise ValueError("PREDICTION_MARKETS")
    for market, probabilities in output.items():
        validate_probs(market, probabilities)
    statement = insert(predictions).values(
        match_id=fixture["id"], model=model, kickoff=fixture["kickoff"], data_sha256=data_sha256,
        cutoff=cutoff, output=output, sufficiency=sufficiency, publishable=False,
    ).on_conflict_do_nothing().returning(predictions.c.match_id)
    return db.scalar(statement) is not None


def actuals(match):
    home, away = match["final"]["score"]
    values = {"1X2": 0 if home > away else 1 if home == away else 2,
              "OVER_2_5": int(home + away > 2), "BTTS": int(home > 0 and away > 0)}
    for market, (field, threshold) in TECHNICAL_MARKETS.items():
        counts = pair([match["statistics"].get(f"{side}_{field}") for side in ("home", "away")])
        if counts is not None:
            values[market] = int(sum(counts) > threshold)
    return values


def settle(db, match):
    if not match["final"] or match["quarantine"]:
        return 0
    outcomes = actuals(match)
    count = 0
    for record in db.execute(select(predictions).where(predictions.c.match_id == match["id"])).mappings():
        for market in record["output"].keys() & outcomes.keys():
            statement = insert(grades).values(
                match_id=match["id"], model=record["model"], market=market, actual=outcomes[market],
                final_sha256=digest([match["final"], market, outcomes[market]]),
            ).on_conflict_do_nothing().returning(grades.c.market)
            count += db.scalar(statement) is not None
    return count


def performance(db, start, end):
    scores = {}
    query = select(predictions.c.model, predictions.c.publishable, predictions.c.output,
                   grades.c.market, grades.c.actual).join_from(predictions, grades, and_(
        predictions.c.match_id == grades.c.match_id, predictions.c.model == grades.c.model,
    )).where(predictions.c.kickoff >= start, predictions.c.kickoff < end)
    for model, public, output, market, actual in db.execute(query):
        counter = scores.setdefault((model, public), Scores())
        probabilities = output[market]
        counter.add(market, probabilities if market == "1X2" else probabilities[1], actual)
    return [dict(model=model, publishable=public, markets=counter.report())
            for (model, public), counter in sorted(scores.items())]
