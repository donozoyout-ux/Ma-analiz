"""Read-only aggregate coverage for the separately approved V7.5 history package.

No score rows, raw source evidence, training integration or writer is exposed.
"""
import json
import re
from functools import lru_cache
from hashlib import sha256
from os import getenv
from threading import Lock

from botocore.config import Config
from app.core.config import get_settings
from app.jobs.v667_transfer import BUCKET
from app.storage.r2 import R2ObjectStore

PIN = "9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae"
#: Historical base package: 6,339 verified matches (frozen 2026-12-13).
BASE_PIN = "fa8bed7ce653704d27a7f459d58debf2ccd61042269575ccb58a39ec9acdfe82"
#: V10.8 delta-append package: +73 verified 2026-27 matches through 2026-12-19
#: (audited by scripts/v108_coverage_audit.py, published append-only by
#: scripts/v108_archive_append.py; every prior object is untouched).
BASE_PIN_V108 = "eb803e16bb2e4d95cfb4a1fd8c6f78487017b70944ec7e8082a89998cd624905"
#: V10.8 expansion package (issue #201 approvals 2026-12-20): +1,495 verified
#: 2026-27 matches — tr.1 140 under the approved Bzzoiro licence exception and
#: the 8 expansion leagues (en.2, en.3, en.4, de.2, nl.1, pt.1, sco.1, gr.1).
#: Post-append audit (reports/V10.8_COVERAGE_AUDIT_2026-12-20-post-append):
#: ALL 18 scoped leagues COMPLETE, zero missing matches.
BASE_PIN_V108_EXT = "01aed2b7de86ec975998dde781db2f039006b1a99fafe407592a82da3dab01f5"
#: V10.8 evening top-up (2026-12-20): +27 verified matches finished after the
#: expansion audit (Saturday fixtures). One fixture remained pending provider
#: score posting at collection time and is picked up by the next audit pass;
#: missing data is never coerced (post-top-up audit + VERIFY PASS on record).
BASE_PIN_V108_TOPUP = "38fe9a13141da981cadf4aaa32b3c7339538803f3795f4ca47594533a28ccba5"
#: V10.8 night pass (2026-12-20, 22:2x IST): +4 verified late-Saturday
#: fixtures (en.pl 1, it.1 1, de.bl1 1, gr.1 1). en.pl 209680 remained
#: without a posted provider score through two retries and is intentionally
#: left for the next pass - never coerced, never fabricated.
BASE_PIN_V108_NIGHT = "f3fd7250187f6dccb5ab8183e8d92db630065106d92fceb09b0656485091f53f"
#: V10.8 day pass (2026-12-21, 20:5x IST): +11 verified fixtures finished
#: after the night pass (Sun late + Mon slots). en.pl 209680 still had no
#: posted provider score after three attempts and stays excluded - never
#: coerced, never fabricated; the next pass retries it.
BASE_PIN_V108_DAY = "ad38d742fc3a898a280a3f472f65e35d0fe2bab48cbefc7d442abffd46ead242"
#: V10.9 historical card/corner backfill (account-holder request 2026-12-26/27,
#: issue #201 follow-up): +2,300 verified 2024-25 matches carrying corners/cards
#: across the five expansion leagues (en.2, en.3, en.4, de.2, nl.1). Append-only
#: on top of BASE_PIN_V108_DAY; every prior object untouched (VERIFY PASS on
#: record). For these leagues/seasons the base copy supersedes the frozen v75
#: score_only one - see the supersede logic in decode().
BASE_PIN_V109_HIST = "2e4ea0dbd26f237cda9f9b82a2f6126bf008f98004a507629a8ab229344aace9"
#: V10.9 historical backfill, batch 2 (2026-12-27): +2,300 verified 2025-26
#: matches carrying corners/cards across the same five expansion leagues (en.2,
#: en.3, en.4, de.2, nl.1). Append-only on top of BASE_PIN_V109_HIST; every prior
#: object untouched (VERIFY PASS on record). These 2025-26 seasons were absent
#: from the frozen v75 score_only document, so this is a pure base addition (no
#: supersede); the supersede logic still governs any base/v75 overlap.
BASE_PIN_V109_HIST2 = "6bc361aaf946efdf390c1460ed8277397b06777539dc76cc93e413e069e2ae9d"
#: V10.9 historical backfill, batch 3 (2026-12-28): +1,556 verified 2024-25 and
#: 2025-26 matches carrying corners/cards across pt.1, sco.1 and gr.1. Append-only
#: on top of BASE_PIN_V109_HIST2; every prior object untouched (VERIFY PASS on
#: record). The 2024-25 seasons supersede the frozen v75 score_only copies (628
#: rows); the 2025-26 seasons were absent from v75, so a pure base addition.
BASE_PIN_V109_HIST3 = "449703d9e5a02e814306e2b44db2557ad6a356da481fa9ad088bddff56727dbd"
#: V10.9 historical backfill, batch 4 (2026-12-28): +782 verified 2023-24 matches
#: carrying corners/cards across pt.1, sco.1 and gr.1. Append-only on top of
#: BASE_PIN_V109_HIST3; every prior object untouched (VERIFY PASS on record). The
#: 2023-24 seasons supersede 668 frozen-v75 score_only rows; two gr.1 matches lack
#: provider stats (404) and stay null, never coerced.
BASE_PIN_V109_HIST4 = "1921e501bc78e745a89930397647e671e189b98a7e4b4670bba66a8178b6ec81"
#: V110 historical backfill, batch 1 (2027-01-01): +962 verified 2025-26 matches
#: carrying corners/cards across the three second-tier expansion leagues (fr.2,
#: es.2, sco.2). Append-only on top of BASE_PIN_V109_HIST4; every prior object
#: untouched (VERIFY PASS on record). These 2025-26 seasons were absent from the
#: frozen v75 score_only document, so this is a pure base addition; one fr.2
#: match lacks provider stats and stays null, never coerced.
BASE_PIN_V110_B1 = "89985c193331167a88a98933c131f8389c99ef4439f290a6dd5af13f0971e94b"
#: V110 historical backfill, batch 2 (2027-01-01): +996 verified 2025-26 matches
#: carrying corners/cards across it.2, pt.2 and a quota-partial tr.2 (298 of 385;
#: the remainder follows with --skip-existing once this pin is live). Append-only
#: on top of BASE_PIN_V110_B1; every prior object untouched (VERIFY PASS on
#: record). Pure base addition (absent from the frozen v75 document); zero null
#: technical rows in this batch. nl.2 past seasons stay unbackfillable: the
#: provider lists the seasons but holds zero events for them (reports/
#: V110_nl2_historical_gap.json).
BASE_PIN_V110_B2 = "b5a1d410daec42da9767eaafd10eec9bdfc2e03f940eaa626e6a86c8805c5802"
#: V110 historical backfill, batch 3 (2027-01-01): +1,093 verified matches
#: carrying corners/cards - tr.2 2025-26 completed to a full season (385 rows:
#: the 298 batch-2 rows plus the 87-match remainder collected with
#: --skip-existing), tr.2 2024-25 (384), pt.2 2024-25 (308), sco.2 2024-25
#: (186) complete, fr.2 2024-25 quota-partial (128 of 308; the remainder
#: follows). Append-only on top of BASE_PIN_V110_B2; every prior object
#: untouched (VERIFY PASS on record). Pure base addition; zero null technical
#: rows in this batch.
BASE_PIN_V110_B3 = "af02ac47c78f0db231a95702166f837adeccb1788285c584eea77fea328e9b29"
#: V110 historical backfill, batch 4 (2027-01-02): +746 verified 2024-25 matches
#: carrying corners/cards - fr.2 2024-25 completed to a FULL season (308 rows:
#: the 128 batch-3 rows plus the 180-match remainder, the latter served from the
#: provider response cache after the 2027-01-01 quota abort), it.2 2024-25 (389,
#: one match lacks provider stats and stays null, never coerced) complete, and
#: es.2 2024-25 quota-partial (177 of 468; the remainder follows). Append-only
#: on top of BASE_PIN_V110_B3; every prior object untouched (VERIFY PASS on
#: record). Pure base addition (absent from the frozen v75 document).
BASE_PIN_V110_B4 = "0087fc0a993e8282470b3d8a3122eaf17c4c9612db7ae202f29016cf4cb6c7b6"
#: V110 historical backfill, batch 5 (2027-01-02): two append-only steps because
#: the es.2 2024 delta carries null-typed corner columns (the provider returns
#: corner_kicks=null for that season - verified against the raw evidence, a data
#: gap not a collector fault) while the top-division delta carries int64 corners;
#: pyarrow cannot union the two schemas, so they append as separate packages.
#: Step 1 (es.2 2024 remainder, +198) completed that season to 375 rows; step 2
#: (this pin) adds the 2025-26 European top divisions: at.1 195, pl.1 306,
#: ro.1 321, sk.1 194, dk.1 193, fi.1 123 complete and se.1 63/149 quota-partial.
#: cz.1 2025-26 listed zero finished events (provider gap, under investigation);
#: ch.1/no.1/bg.1 follow in batch 6. Append-only on top of BASE_PIN_V110_B4;
#: every prior object untouched (VERIFY PASS on record).
BASE_PIN_V110_B5 = "e2d05341c6577a702b678f0d5fe5972c4e3813c20fc4a58a16d7192511ca8187"
BASE_PLAN = "ad762774bbd59c3b68d02d5df11089cd1c419f2c9fba2eaa463ecdf8b28418dc"
#: Approved base pins -> expected verified row counts. The v75 document itself
#: stays frozen at its historical coverage; only the live base side grows.
BASE_COUNTS = {BASE_PIN: 6339, BASE_PIN_V108: 6412, BASE_PIN_V108_EXT: 7907,
               BASE_PIN_V108_TOPUP: 7934, BASE_PIN_V108_NIGHT: 7938,
               BASE_PIN_V108_DAY: 7949, BASE_PIN_V109_HIST: 10249,
               BASE_PIN_V109_HIST2: 12549, BASE_PIN_V109_HIST3: 14105,
               BASE_PIN_V109_HIST4: 14887,
               BASE_PIN_V110_B1: 15849,
               BASE_PIN_V110_B2: 16845,
               BASE_PIN_V110_B3: 17938,
               BASE_PIN_V110_B4: 18684,
               BASE_PIN_V110_B5: 20277}
LOCK = Lock()
LIMIT = 512_000


def is_approved_base_pin(pin):
    return pin in BASE_COUNTS


def live_base_pin():
    """The approved pin production is configured for; historical default."""
    pin = getenv("MA_ANALIZ_V72_MANIFEST_SHA")
    return pin if pin in BASE_COUNTS else BASE_PIN


def require(ok):
    if not ok:
        raise ValueError("HISTORY_COVERAGE_INTEGRITY")


def decode(raw, pin, base, expected_base):
    require(len(raw) <= LIMIT and sha256(raw).hexdigest() == pin)
    require(type(expected_base) is int and expected_base > 0)
    m = json.loads(raw)
    require(m["schema"] == "v75/history/1" and m["base_plan"] == BASE_PLAN)
    require(m["publishable"] is False and m["training"] is False)
    parts = m["parts"]
    require(isinstance(parts, list) and len(parts) == 177)
    scopes = set()
    count = 0
    superseded = 0
    league_seasons = []
    for p in parts:
        league, season, checksum = p["league"], p["season"], p["sha256"]
        require(re.fullmatch(r"[a-z0-9.]+", league) and ".." not in league)
        require(re.fullmatch(r"[0-9]{4}-[0-9]{4}", season))
        require(re.fullmatch(r"[a-f0-9]{64}", checksum))
        require(p["key"] == f"v75/history/{league}/{season}/{checksum}.parquet")
        require(type(p["rows"]) is int and 0 < p["rows"] <= 1200)
        require(type(p["bytes"]) is int and 0 < p["bytes"] <= 2_000_000)
        pair = league, season
        # V10.9: the live base archive may now intentionally cover a (league,
        # season) that the frozen v75 document holds as score_only - the
        # historical card/corner backfill. The base copy carries the technical
        # stats and supersedes the score_only one, so the pair no longer has to
        # be absent from base; it must still be unique within v75 itself. A
        # superseded pair is counted once (as base) and never double-listed.
        require(pair not in scopes)
        scopes.add(pair)
        count += p["rows"]
        if pair in base:
            superseded += p["rows"]
            continue
        league_seasons.append(dict(league=league, season=season, matches=p['rows'], source='score_only'))
    c = m["coverage"]
    # The live base archive must match the count approved for its pin; the
    # frozen v75 document keeps its historical coverage figures.
    require(sum(base.values()) == expected_base)
    require(c["base"] == 6339 and c["score_only"] == 67240 and c["combined"] == 73579)
    require(count == c["score_only"])
    require(c["technical"] == 5291)
    for (league, season), rows in base.items():
        require(re.fullmatch(r'[a-z0-9.]+', league) and '..' not in league)
        require(re.fullmatch(r'[0-9]{4}-[0-9]{4}', season))
        require(type(rows) is int and rows > 0)
        league_seasons.append(dict(league=league, season=season, matches=rows, source='base'))
    league_seasons.sort(key=lambda row: (row['league'], row['season']))
    # Score-only matches the live base archive has not superseded; total stays
    # the unique-match count (base + non-superseded score_only), so a backfilled
    # (league, season) is never double-counted.
    additional = count - superseded
    return dict(status="MANIFEST_VERIFIED", base_matches=expected_base, additional_score_matches=additional,
                total_matches=expected_base+additional, full_technical_matches=c['technical'],
                training=False, publishable=False, league_seasons=league_seasons)


@lru_cache(maxsize=2)
def cached(pin, base_pin, expected_base):
    from app.api.routes import _archive
    base = _archive(base_pin)
    scopes = {(p["league"], p["season"]): p["rows"] for p in base.parts}
    store = R2ObjectStore(settings=get_settings(), client_config=Config(
        connect_timeout=3, read_timeout=5, retries={"total_max_attempts":1}))
    try:
        require(store.bucket == BUCKET)
        return decode(store.get_object_bounded("v75/history/"+pin+".json", LIMIT), pin, scopes, expected_base)
    finally:
        store.client.close()


def coverage():
    base_pin = getenv("MA_ANALIZ_V72_MANIFEST_SHA")
    if getenv("MA_ANALIZ_V75_HISTORY_PIN") != PIN or base_pin not in BASE_COUNTS:
        return dict(status="NOT_CONFIGURED")
    try:
        with LOCK:
            return dict(cached(PIN, base_pin, BASE_COUNTS[base_pin]))
    except Exception:
        return dict(status="ARCHIVE_UNAVAILABLE")
