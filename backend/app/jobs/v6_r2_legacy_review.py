"""V6 read-only legacy archive review; no production writes.
Run from backend, alongside v6_r2_package_fix.py.
"""
import io
import json
import re
from collections import Counter
from datetime import date
from pathlib import PurePosixPath
from app.jobs.v511_inventory import norm, observation, pair
from app.jobs import v512_history as prev, v514_history as txt

SCOPE = re.compile(r'/season=(\d{4}-\d{4})/league=([a-z0-9.]+)/')
HEX = re.compile(r'[0-9a-f]{64}')
UEFA_PENALTIES = re.compile(
    r"(.+?)\s+v\s+(.+?)\s+(\d+)-(\d+) pen\.\s+(\d+)-(\d+) a\.e\.t\.\s+"
    r"\((\d+)-(\d+),\s*(\d+)-(\d+)\)"
)


def scope(key):
    m = SCOPE.search(key)
    if not m:
        raise ValueError('SCOPE_MISSING')
    return m[2], m[1]


def verify_ref(store, ref, sizes, parent, *, parquet=False):
    key, digest, length = ref['key'], ref['sha256'], ref['size']
    if not isinstance(key, str) or not key.startswith(parent + '/') or scope(key) != scope(parent + '/'):
        raise ValueError('REFERENCE_SCOPE')
    if not isinstance(digest, str) or not HEX.fullmatch(digest):
        raise ValueError('REFERENCE_SHA_FORMAT')
    if type(length) is not int or not 0 < length <= 8_000_000 or sizes.get(key) != length:
        raise ValueError('REFERENCE_SIZE')
    data = store.get_object_bounded(key, length)
    if len(data) != length or prev.sha(data) != digest:
        raise ValueError('REFERENCE_SHA_MISMATCH')
    if parquet:
        import pyarrow.parquet as pq
        if not key.endswith('.parquet') or type(ref['row_count']) is not int:
            raise ValueError('PARQUET_REFERENCE_SCHEMA')
        if pq.ParquetFile(io.BytesIO(data)).metadata.num_rows != ref['row_count']:
            raise ValueError('PARQUET_ROW_COUNT')
    return data


def raw_observations(obj, lg, se):
    if not isinstance(obj, dict) or not isinstance(obj.get('name'), str) or not isinstance(obj.get('matches'), list):
        raise ValueError('RAW_SCHEMA')
    year = int(se[:4]); results = []; undated = 0
    for item in obj['matches']:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip() for k in ('team1','team2')):
            raise ValueError('RAW_TEAM_SCHEMA')
        if not item.get('date'):
            undated += 1; continue
        day = date.fromisoformat(item['date'])
        if not date(year,7,1) <= day < date(year+1,7,1):
            raise ValueError('RAW_DATE_SCOPE')
        score = item.get('score')
        ft = score.get('ft') if isinstance(score,dict) else score
        if ft in (None, [], {}): ft = None
        elif pair(ft) is None: raise ValueError('RAW_SCORE_SCHEMA')
        row = {'league':lg,'season':se,'date':day.isoformat(),'home_team':item['team1'],'away_team':item['team2'],'provider':'openfootball','reported_score':ft}
        k,v,i = observation(row,lg,se,'matches')
        results.append((k,v,i,row))
    # Unknown dates cannot establish net-new identity. Hold the raw document.
    if undated: raise ValueError('RAW_UNDATED_FIXTURES:'+str(undated))
    return results


def scan_other(store, objects, linked):
    receipts, issues = [], []
    for key, length, *_ in objects:
        if key.endswith((".json", ".parquet")):
            continue
        if key in linked:
            receipts.append(linked[key])
        elif key.endswith("/") and length == 0 and store.get_object_bounded(key, 1) == b"":
            receipts.append({"key": key, "bytes": 0, "sha256": prev.sha(b""), "kind": "EMPTY_FOLDER_MARKER"})
        else:
            issues.append({"key": key, "reason": "UNSUPPORTED_OBJECT_FORMAT"})
    return {"receipts": receipts, "issues": issues}


def uefa_txt(store, obj, sizes, parent, lg, se):
    import pyarrow.parquet as pq

    raw, matches = obj["raw"], obj["matches"]
    entry = next((e for e in txt.CATALOG if txt.url(e) == obj.get("source_url")
                  and e["revision"] == obj.get("revision")
                  and e["league"] == lg and e["season"] == se[:5] + se[-2:]), None)
    if (entry is None or obj.get("provider") != "openfootball" or obj.get("sql_imported") is not False
            or raw["key"] != f"{parent}/raw/{raw['sha256']}.txt"
            or matches["key"] != f"{parent}/matches/{matches['sha256']}.parquet"):
        raise ValueError("UEFA_REFERENCE_SCOPE")
    data = verify_ref(store, raw, sizes, parent)
    rows, rejected, future = txt.parse(entry, data)
    parquet = verify_ref(store, matches, sizes, parent, parquet=True)
    parsed = pq.ParquetFile(io.BytesIO(parquet)).read().to_pylist()
    if future or obj["fixtures"] != len(parsed) or obj["regulation_scores"] != len(parsed):
        raise ValueError("UEFA_REFERENCE_COUNT")

    def fixture(row):
        return (row["date"], *(norm(txt.COUNTRY.sub("", row[side + "_team"])) for side in ("home", "away")))

    scores, verified = {}, {}
    for row in parsed:
        if (row.get("source_url") != txt.url(entry) or row.get("licence") != "CC0-1.0"
                or row.get("verification") != "SOURCE_REPORTED"
                or pair(row.get("regulation")) is None):
            raise ValueError("UEFA_PARQUET_ROW")
        observation(row, lg, se, "matches")
        scores[fixture(row)] = pair(row["regulation"])
        verified[fixture(row)] = row
    if len(scores) != len(parsed) or any(scores.get(fixture(row)) != pair(row["reported_score"]) for row in rows):
        raise ValueError("UEFA_TXT_PARQUET_CONFLICT")
    if len(parsed) != len(rows) + len(rejected) or any(r["reason"] != "SPECIAL_RESULT_REVIEW" for r in rejected):
        raise ValueError("UEFA_TXT_UNACCOUNTED_ROWS")
    accounted = {fixture(row) for row in rows}
    for rejected_row in rejected:
        match = UEFA_PENALTIES.fullmatch(rejected_row["text"])
        if not match:
            raise ValueError("UEFA_SPECIAL_RESULT_SCHEMA")
        home, away, *numbers = match.groups()
        pairs = [tuple(map(int, numbers[i:i + 2])) for i in range(0, len(numbers), 2)]
        names = tuple(norm(txt.COUNTRY.sub("", name)) for name in (home, away))
        remaining = [key for key in verified if key not in accounted and key[1:] == names]
        if len(remaining) != 1:
            raise ValueError("UEFA_SPECIAL_RESULT_IDENTITY")
        key = remaining[0]
        row = verified[key]
        if [pair(row.get(field)) for field in ("penalties", "extra_time", "half_time", "regulation")] != pairs:
            raise ValueError("UEFA_SPECIAL_RESULT_CONFLICT")
        accounted.add(key)
    observations = []
    for row in parsed:
        alias_row = {**row, **{side + "_team": txt.COUNTRY.sub("", row[side + "_team"])
                              for side in ("home", "away")}}
        k, v, identity = observation(alias_row, lg, se, "matches")
        observations.append((k, v, identity, alias_row))
    return observations, {"key": raw["key"], "bytes": raw["size"], "sha256": raw["sha256"],
                          "kind": "UEFA_TXT", "parsed_matches": len(rows), "special_results": len(rejected),
                          "parquet": matches}


def resolve_json(store, objects, report, observations):
    sizes = {k:n for k,n,*_ in objects}
    receipts = {r['key']:r for r in report['receipts']}
    old = {x['key']:x for x in report['issues']}
    resolved = {}; remaining = {}; raw_links = {}; added = []; text_links = {}
    def load(key):
        r=receipts[key]; n=r['bytes']
        if not 0<n<=8_000_000 or sizes.get(key)!=n: raise ValueError('JSON_SIZE')
        data=store.get_object_bounded(key,n)
        if len(data)!=n or prev.sha(data)!=r['sha256']: raise ValueError('JSON_CHANGED')
        return json.loads(data)
    # First verify manifests, then resolve raw references only through verified manifests.
    for key in sorted(old):
        if '/raw/' in key: continue
        if old[key]['reason'] not in {'JSON_SCHEMA_OR_REFERENCE_REVIEW'}:
            remaining[key] = old[key]
            continue
        try:
            obj=load(key); lg,se=scope(key)
            if obj.get('league')!=lg or obj.get('season')!=se: raise ValueError('MANIFEST_SCOPE')
            if key.startswith('bzzoiro/archive/') and key.endswith('/manifest.json'):
                if obj.get('provider')!='bzzoiro': raise ValueError('MANIFEST_PROVIDER')
                parent=key.rsplit('/',1)[0]
                ref={'key':obj['key'],'sha256':obj['sha256'],'size':obj['size_bytes'],'row_count':obj['row_count']}
                if ref['key']!=parent+'/data.parquet': raise ValueError('BZZOIRO_KEY')
                verify_ref(store,ref,sizes,parent,parquet=True)
                resolved[key]='BZZOIRO_REFERENCE_VERIFIED'
            elif key.startswith('season-bulk/openfootball/') and '/manifests/' in key and '/daily/' not in key:
                if obj.get('licence')!='CC0-1.0': raise ValueError('MANIFEST_LICENSE_OR_STATUS')
                parent=key.split('/manifests/',1)[0]
                if lg.startswith('uefa.') and isinstance(obj.get('raw'), dict) and obj['raw']['key'].endswith('.txt'):
                    if PurePosixPath(key).stem != receipts[key]['sha256']:
                        raise ValueError('UEFA_MANIFEST_HASH')
                    matches, receipt = uefa_txt(store, obj, sizes, parent, lg, se)
                    added.extend(matches)
                    text_links[receipt['key']] = receipt
                    resolved[key] = 'UEFA_TXT_AND_PARQUET_VERIFIED'
                    continue
                if obj.get('score_verification') != 'SOURCE_REPORTED':
                    raise ValueError('MANIFEST_LICENSE_OR_STATUS')
                ref=obj['parquet']; raw=obj['raw']
                if not ref['key'].startswith(parent+'/matches/') or not raw['key'].startswith(parent+'/raw/'): raise ValueError('OPENFOOTBALL_REFERENCE_PATH')
                verify_ref(store,ref,sizes,parent,parquet=True)
                if obj['matches']!=ref['row_count']: raise ValueError('MANIFEST_COUNT')
                verify_ref(store,raw,sizes,parent)
                raw_links[raw['key']]=(lg,se)
                resolved[key]='OPENFOOTBALL_REFERENCES_VERIFIED'
            else: raise ValueError('LEGACY_SCHEMA_UNSUPPORTED')
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
            remaining[key]={'key':key,'reason':str(e)}
    for key in sorted(old):
        if '/raw/' not in key: continue
        if old[key]['reason'] != 'JSON_SCHEMA_OR_REFERENCE_REVIEW':
            remaining[key] = old[key]
            continue
        try:
            if key not in raw_links: raise ValueError('RAW_MANIFEST_LINK_UNVERIFIED')
            lg,se=raw_links[key]
            rows=raw_observations(load(key),lg,se)
            added.extend(rows)
            resolved[key]='OPENFOOTBALL_RAW_FIXTURES_PARSED'
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
            remaining[key]={'key':key,'reason':str(e)}
    if set(resolved)|set(remaining)!=set(old): raise ValueError('LEGACY_ACCOUNTING')
    report['issues']=list(remaining.values())
    report['counts']['held']=len(remaining)
    report['counts']['recognized'] = report['counts'].get('recognized', 0) + len(resolved)
    report['counts']['match_rows']+=len(added)
    report['legacy_review']={'resolved':resolved,'remaining':list(remaining.values()),'counts':dict(Counter(resolved.values())),'raw_observations_added':len(added)}
    return report, observations + added, scan_other(store, objects, text_links)
