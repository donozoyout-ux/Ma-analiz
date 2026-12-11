"""V6 offline CC0 reconstruction + explicitly authorized read-only R2 scan.
Run from backend: python -m app.jobs.v6_r2_package_fix --allow-r2-read
Never uploads, deletes, writes SQL, or deploys. All output is local review only.
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from app.jobs import v6_r2_legacy_review as legacy, v6_r2_preflight as pre, v516_readiness as ready
from app.archive import v6_cc0
from app.jobs import v515_archive as stage, v512_history as prev, v514_history as txt
from app.jobs.v511_inventory import inventory, observation, norm, pair
from botocore.exceptions import BotoCoreError, ClientError
from app.jobs.dynamic_team_history import write_isolated
from app.jobs.v6_prediction_ledger import report as ledger_report

ROOT = Path('.local/v6-final')
MANIFEST = ROOT / 'manifests/26fb6ced0378fda08540211905f0ee1183aaff12aebfba51a1bbf46474aceb0d.json'
PRIOR = ROOT / 'r2-preflight/reports/344a82885d4e46cc0332164a155abe184dd8b9a2bed4cffd5680cbb84ed6de96.json'
CC0 = {'openfootball', 'openfootball_txt'}

def nk(row):
    return (row['league'], row['season'], row['date'], norm(row['home_team']), norm(row['away_team']))

def snapshot(store):
    return sorted((o.key, o.size, o.etag, str(o.last_modified)) for o in store.list_objects(''))

def scan_json(store, objects, parquet_hashes):
    counts, issues, receipts, observations = Counter(), [], [], []
    total = 0
    for key, length, _, _ in objects:
        if not key.endswith('.json'):
            continue
        counts['listed'] += 1
        try:
            if length > 8_000_000 or total + length > 128_000_000:
                raise ValueError('JSON_BUDGET')
            raw = store.get_object_bounded(key, max(1, length))
            total += len(raw)
            if len(raw) != length:
                raise ValueError('JSON_SIZE_CHANGED')
            digest = prev.sha(raw)
            receipts.append({'key': key, 'sha256': digest, 'bytes': length})
            suffix = re.search(r'/([0-9a-f]{64})\.json$', key)
            if suffix and suffix[1] != digest:
                raise ValueError('JSON_KEY_HASH')
            obj = json.loads(raw)
            counts['decoded'] += 1
            # Traverse even metadata envelopes; a linked manifest alone is not a match.
            linked = False
            if isinstance(obj, dict) and isinstance(obj.get('parquet_key'), str):
                linked = parquet_hashes.get(obj['parquet_key']) == obj.get('sha256') and obj.get('sha256') is not None
            stack = [obj]
            found = 0
            unknown = False
            nodes = 0
            while stack:
                node = stack.pop(); nodes += 1
                if nodes > 200000:
                    raise ValueError('JSON_NODE_LIMIT')
                if isinstance(node, list):
                    stack.extend(node); continue
                if not isinstance(node, dict):
                    continue
                if 'home_team' in node or 'away_team' in node:
                    lg = node.get('canonical_league') or node.get('league') or node.get('league_id')
                    se = node.get('canonical_season') or node.get('season')
                    if not isinstance(lg, str) or not isinstance(se, str) or not re.fullmatch(r'[a-z0-9.]+', lg) or lg.isdigit() or not re.fullmatch(r'\d{4}(?:-\d{4})?', se):
                        unknown = True
                    else:
                        try:
                            row = dict(node)
                            if row.get('canonical_league'):
                                row['league'] = lg; row.pop('league_id', None)
                            if row.get('canonical_season'):
                                row['season'] = se
                            k, v, i = observation(row, lg, se, 'bzzoiro' if row.get('provider') == 'bzzoiro' else 'matches')
                            observations.append((k, v, i, row)); found += 1
                        except (ValueError, TypeError, KeyError, OverflowError):
                            unknown = True
                stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
            counts['match_rows'] += found
            if unknown or not (linked or found):
                raise ValueError('JSON_SCHEMA_OR_REFERENCE_REVIEW')
            counts['recognized'] += 1
        except (ValueError, TypeError, KeyError, OverflowError, UnicodeError, OSError, BotoCoreError, ClientError) as exc:
            counts['held'] += 1
            issues.append({'key': key, 'reason': str(exc)})
    return {'counts': dict(counts), 'issues': issues, 'receipts': receipts, 'bytes': total}, observations

LICENSE_SHA = "36ffd9dc085d529a7e60e1276d73ae5a030b020313e6c5408593a6ae2af39673"
PINNED_LICENSES = {
    ("football.json", prev.REVISION),
    ("belgium", "1166d3c9c5725aec01e1bbeaa20f6467e39ddbb8"),
    ("champions-league", "abfaeddc2ee3d14f99ecc163c9ddb46cb4d67cef"),
    ("england", "c889666310d4b0197d5e74a3a2d0946b78473fbc"),
    ("europe", "63df627f3c87ce71708f016522ea236cf74332c3"),
}


def license_proof(repo, revision):
    if (repo, revision) not in PINNED_LICENSES:
        raise ValueError("SOURCE_LICENSE_REVISION_UNVERIFIED")
    return {"licence": "CC0-1.0", "licence_sha256": LICENSE_SHA,
            "licence_url": f"https://raw.githubusercontent.com/openfootball/{repo}/{revision}/LICENSE.md"}


def source_index():
    index = defaultdict(list)
    skipped = []
    for path, blob in sorted(prev.CATALOG.items()):
        raw = (Path('.local/v512/openfootball/raw') / (blob + '.json')).read_bytes()
        parsed = prev.parse_source(path, raw, prev.CUTOFF)
        proof = {'source': 'openfootball', 'git_blob': blob, 'sha256': prev.sha(raw),
                 **license_proof('football.json', prev.REVISION)}
        for row in parsed['rows']:
            index[nk(row)].append((tuple(row['reported_score']), {**proof, 'url': row['source_url'], 'match_index': row['source_match_index']}))
    for entry in txt.CATALOG:
        raw = (Path('.local/v514/raw') / (entry['blob'] + '.txt')).read_bytes()
        if prev.git_blob(raw) != entry['blob']:
            raise ValueError('TXT_BLOB_CHANGED')
        try:
            rows, _, _ = txt.parse(entry, raw)
        except (ValueError, UnicodeError) as exc:
            skipped.append({'path': entry['path'], 'reason': str(exc)}); continue
        proof = {'source': 'openfootball_txt', 'git_blob': entry['blob'], 'sha256': prev.sha(raw),
                 **license_proof(entry['repo'], entry['revision'])}
        for row in rows:
            index[nk(row)].append((tuple(row['reported_score']), {**proof, 'url': row['source_url'], 'line': row['source_line']}))
    return index, skipped

def select(rows, observations, prior_keys, index):
    exact, names, hints, dates, ids_dates = set(), set(), set(), set(), set()
    local = defaultdict(set)
    for k, _, _, row in observations:
        exact.update((k, (*k[:3], k[4], k[3])))
        ids_dates.update(((*k[:2], *k[3:]), (*k[:2], k[4], k[3])))
        for h, a in ((row['home_team'], row['away_team']), (row['away_team'], row['home_team'])):
            names.add((*k[:3], norm(h), norm(a)))
            hints.add((*k[:3], stage.hint(h), stage.hint(a)))
            dates.add((*k[:2], stage.hint(h), stage.hint(a)))
    for row in rows:
        k = ready.archive_key(row)
        h, a = sorted((stage.hint(row['home_team']), stage.hint(row['away_team'])))
        local[(*k[:3], h, a)].add(k)
    out, held, counts = [], [], Counter()
    for row in rows:
        k = ready.archive_key(row); name = nk(row)
        h, a = stage.hint(row['home_team']), stage.hint(row['away_team'])
        if k in prior_keys:
            reason = 'PRIOR_DATE_CONFLICT'
        elif not set(row['sources']) or set(row['sources']) - CC0:
            reason = 'NON_CC0_SEPARATE'
        elif len(local[(*k[:3], *sorted((h, a)))]) > 1:
            reason = 'LOCAL_ALIAS_COLLISION'
        elif k in exact or name in names or (*k[:3], h, a) in hints:
            reason = 'R2_OVERLAP_OR_ALIAS'
        elif (*k[:2], h, a) in dates or (*k[:2], *k[3:]) in ids_dates:
            reason = 'POSSIBLE_DATE_DUPLICATE'
        else:
            proofs = index.get(name, [])
            score = pair([row['home_score'], row['away_score']])
            if not proofs or {p[0] for p in proofs} != {score}:
                reason = 'CC0_SOURCE_SCORE_NOT_PROVEN'
            else:
                clean = {f: row[f] for f in ('league','season','date','home_team','away_team','home_score','away_score')}
                clean.update(home_identity=json.dumps(['name',name[3]]), away_identity=json.dumps(['name',name[4]]), sources=sorted({p[1]['source'] for p in proofs}), receipts=sorted({json.dumps(p[1],sort_keys=True) for p in proofs}), independent_final_verified=False, regulation_verified=False, promotion='NO_GO')
                for field in ready.FIELDS[1:]:
                    clean['home_'+field] = clean['away_'+field] = None
                ready.archive_key(clean); out.append(clean)
                counts['CC0_SCORE_PACKAGE_CANDIDATE'] += 1; continue
        counts[reason] += 1; held.append({'key':k,'reason':reason})
    if len({ready.archive_key(r) for r in out}) != len(out):
        raise ValueError('PACKAGE_DUPLICATE')
    return out, held, dict(counts)

def build_package(manifest, plan, output, *, store=None, prior_report=None):
    manifest, output = Path(manifest), Path(output)
    original, rows, _ = pre.audit(manifest, plan)
    prior = set()
    if prior_report is not None:
        old = txt.checked_json(prior_report)
        if old["archive_sha256"] != manifest.stem:
            raise ValueError("PRIOR_SCOPE")
        prior = {(*x["key"][:3], tuple(x["key"][3]), tuple(x["key"][4]))
                 for x in old["comparison"]["issues"] if x["status"] == "POSSIBLE_DATE_DUPLICATE"}

    observations, hashes = [], {}
    scan = js = other = stable = None
    if store is not None:
        store = pre.ReadOnly(store)
        before = snapshot(store)

        def collect(k, v, identity, row, obj, index, sha256):
            observations.append((k, v, identity, row))
            hashes[obj] = sha256

        scan = inventory(store, max_reads=20000, max_bytes=128_000_000, on_observation=collect)
        js, extra = scan_json(store, before, hashes)
        js, extra, other = legacy.resolve_json(store, before, js, extra)
        observations.extend(extra)
        stable = before == snapshot(store)
    index, skipped = source_index()
    candidates, held, counts = select(rows, observations, prior, index)
    if not candidates:
        raise ValueError("EMPTY_PACKAGE: " + str(counts))

    quarantine = write_isolated({"prior_date_keys": sorted(prior, key=str), "held": held,
                                  "promotion": "NO_GO"}, output / "quarantine")
    detail = write_isolated({"parquet": scan, "json": js, "other": other,
                             "source_parse_skips": skipped, "promotion": "NO_GO"}, output / "scans")
    groups = defaultdict(list)
    for row in candidates:
        groups[(row["league"], row["season"])].append(row)
    objects = []
    rehearsal_inputs = {}
    for (lg, se), part in sorted(groups.items()):
        receipt = prev.parquet(part, output / "cc0" / "partitions")
        key = v6_cc0.object_key(lg, se, receipt["sha256"])
        rehearsal_inputs[key] = receipt
        objects.append({"proposed_key": key, "league": lg, "season": se,
                        **{field: receipt[field] for field in ("sha256", "bytes", "rows")}})
    package = {"schema": v6_cc0.SCHEMA, "licence": "CC0-1.0", "promotion": "NO_GO",
               "cc0_rows": len(candidates), "partitions": len(objects),
               "bytes": sum(r["bytes"] for r in objects), "objects": objects}
    package_receipt = write_isolated(package, output / "cc0" / "manifests")
    memory, rehearsal = ready.rehearsal(rehearsal_inputs)
    local = v6_cc0.read_local(package_receipt["path"])
    package_sha = package_receipt["sha256"]
    package_bytes = Path(package_receipt["path"]).read_bytes()
    manifest_key = f"{v6_cc0.PREFIX}manifests/{package_sha}.json"
    memory.put_object_if_absent(manifest_key, package_bytes, content_type="application/json")
    remote = v6_cc0.read_objects(memory, package_sha)
    expected = sorted(candidates, key=ready.archive_key)
    if sorted(local, key=ready.archive_key) != expected or remote != local:
        raise ValueError("PACKAGE_READBACK")

    blockers = {"OPERATOR_APPROVAL_REQUIRED", "PRIVATE_BUCKET_ACCESS_UNVERIFIED",
                "INDEPENDENT_FINAL_VERIFICATION", *original["blockers"]}
    if store is None:
        blockers.add("FRESH_R2_SCAN_REQUIRED")
    else:
        if js["issues"]:
            blockers.add("JSON_SCHEMA_OR_REFERENCE_REVIEW")
        if other["issues"]:
            blockers.add("OTHER_OBJECT_FORMAT_REVIEW")
        if scan["status"] != "LISTED_AND_SCANNED" or not stable:
            blockers.add("R2_SCAN_INCOMPLETE_OR_CHANGED")
    report = {**{k: v for k, v in package.items() if k != "objects"},
              "status": "LOCAL_CC0_PACKAGE_CANDIDATE_ONLY", "archive_sha256": manifest.stem,
              "rows": len(rows), "counts": counts, "prior_date_quarantine": len(prior),
              "json_counts": None if js is None else js["counts"], "stable_inventory": stable,
              "parquet_status": None if scan is None else scan["status"],
              "quarantine": quarantine, "scan": detail, "rehearsal": rehearsal,
              "package_manifest": package_receipt, "ledger": ledger_report(),
              "blockers": sorted(blockers), "r2_writes": 0, "postgresql_writes": 0, "render_operations": 0}
    return {**report, "report": write_isolated(report, output / "reports")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--plan", type=Path, default=pre.PLAN)
    parser.add_argument("--prior-report", type=Path, default=PRIOR)
    parser.add_argument("--output", type=Path, default=ROOT / "r2-package-integrated")
    parser.add_argument("--allow-r2-read", action="store_true")
    args = parser.parse_args(argv)
    store = None
    if args.allow_r2_read:
        from app.storage.r2 import R2ObjectStore
        store = R2ObjectStore()
    try:
        report = build_package(args.manifest, args.plan, args.output, store=store, prior_report=args.prior_report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        if store is not None:
            store.client.close()


if __name__ == "__main__":
    main()
