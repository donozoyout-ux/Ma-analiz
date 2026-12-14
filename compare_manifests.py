#!/usr/bin/env python3
import json
import hashlib
import os

with open(r"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\plan-5dfc923df629d2ff1ca7d380729c9c44c658d845751ef0eae0cf22c57b74a4ab.json", "r", encoding="utf-8") as f:
    plan1 = json.load(f)

with open(r"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\plan-7a8a7a646c0aadef48c3ed3437a87e6e556707f564ed474a029033dc604be7dd.json", "r", encoding="utf-8") as f:
    plan2 = json.load(f)

expected_sha = "9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae"

for idx, (plan, label) in enumerate(zip([plan1, plan2], ["Plan 1", "Plan 2"]), start=1):
    print(f"=== {label} ===")
    total_rows = sum(e.get("rows", 0) for e in plan)
    print(f"Entries: {len(plan)}, Total rows: {total_rows}")

    valid = 0
    missing = 0
    mismatches = 0

    for entry in plan:
        key = entry.get("key", "")
        sha_manifest = entry.get("sha256", "")
        rows = entry.get("rows", 0)
        league = entry.get("league", "")
        season = entry.get("season", "")

        if key.startswith("v75/"):
            paths = [
                rf"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\{key}",
                rf"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\v75\{key}",
            ]
        else:
            paths = [rf"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\{key}"]

        actual_sha = None
        file_exists = False
        for pp in paths:
            if os.path.exists(pp):
                file_exists = True
                try:
                    with open(pp, "rb") as f:
                        actual_sha = hashlib.sha256(f.read()).hexdigest()
                except Exception:
                    pass
            if actual_sha:
                break

        is_match = actual_sha == sha_manifest if actual_sha else False

        if is_match:
            valid += 1
        if not file_exists:
            missing += 1
        if actual_sha and not is_match:
            mismatches += 1

    print(f"SHA-256 valid: {valid}/{len(plan)}")
    print(f"Files found: {len(plan) - missing}/{len(plan)}")
    print(f"SHA mismatches (file exists): {mismatches}")
    print()

# Build lookup dictionaries: (league, season) -> rows
p1_lookup = {}
for e in plan1:
    key = (e.get("league"), e.get("season"))
    p1_lookup[key] = e.get("rows", 0)

p2_lookup = {}
for e in plan2:
    key = (e.get("league"), e.get("season"))
    p2_lookup[key] = e.get("rows", 0)

# Compare common keys
p1_keys = set(p1_lookup.keys())
p2_keys = set(p2_lookup.keys())

only_in_1 = p1_keys - p2_keys
only_in_2 = p2_keys - p1_keys
common = p1_keys & p2_keys

print("=== PLAN COMPARISON ===")
print(f"Only in Plan 1: {len(only_in_1)} league-season pairs")
print(f"Only in Plan 2: {len(only_in_2)} league-season pairs")
print(f"Common: {len(common)} league-season pairs")

print("\nRow count differences (common entries):")
diff_rows = []
for key in sorted(common, key=lambda x: (x[0] or 'Z', x[1] or 'Z')):
    r1 = p1_lookup[key]
    r2 = p2_lookup[key]
    if r1 != r2:
        diff = r1 - r2
        diff_rows.append((key, r1, r2, diff))
        print(f"  {key[0]} {key[1]}: Plan1={r1}, Plan2={r2}, diff={diff}")

if not diff_rows:
    print("  No differences in row counts for common entries")

total1 = sum(p1_lookup.values())
total2 = sum(p2_lookup.values())
print(f"\nTotal rows - Plan 1: {total1}, Plan 2: {total2}, Difference: {total1 - total2}")

# Check expected SHA
print(f'\nExpected SHA: {expected_sha}')
for idx, pl in enumerate([plan1, plan2], start=1):
    found = [e for e in pl if e.get("sha256") == expected_sha]
    if found:
        print(f"Plan {idx}: {len(found)} exact match")
        for e in found:
            print(f"  league={e.get('league')}, season={e.get('season')}, rows={e.get('rows')}")
    else:
        print(f"Plan {idx}: no exact match")
        pref = expected_sha[:8]
        similar = [e for e in pl if e.get("sha256", "").startswith(pref)]
        if similar:
            print(f"  {len(similar)} entries with SHA prefix {pref}:")
            for e in similar[:3]:
                print(f"    {e.get('league')}/{e.get('season')}: {e.get('sha256')[:16]}...")

# Summary of discrepancy
print("\n=== DISCREPANCY ANALYSIS ===")
print(f"Plan 1 (local): {total1} rows from 178 entries")
print(f"Plan 2 (approved): {total2} rows from 178 entries")
print(f"Difference: {total1 - total2} rows ({((total1 - total2)/total2)*100:.1f}%)")
print()
print("Expected from requirements: 67,240 score + 6,339 core = 73,579 total")
print(f"Plan 2 matches expected score: {total2 == 67240}")
print(f"Plan 1 vs expected: {total1} vs 73579, diff={total1-73579}")