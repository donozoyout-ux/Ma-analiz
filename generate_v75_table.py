#!/usr/bin/env python3
"""Generate league-season table from approved V7.5 Plan 2 manifest."""
import json
import csv
import os

with open(r"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\plan-7a8a7a646c0aadef48c3ed3437a87e6e556707f564ed474a029033dc604be7dd.json", "r", encoding="utf-8") as f:
    plan2 = json.load(f)

# Build lookup: (league, season) -> rows, skipping empty league/seasons
lookup = {}
for entry in plan2:
    league = entry.get("league", "")
    season = entry.get("season", "")
    rows = entry.get("rows", 0)
    # Skip entries with empty league or season
    if not league or not season:
        print(f"  SKIP: empty league='{league}' or season='{season}', rows={rows}")
        continue
    key = (league, season)
    if key not in lookup:
        lookup[key] = {"rows": 0, "seasons": set()}
    lookup[key]["rows"] += rows
    lookup[key]["seasons"].add(season)

# Also aggregate by league
league_data = {}
for (league, season), data in lookup.items():
    if league not in league_data:
        league_data[league] = {"seasons": [], "total_rows": 0}
    league_data[league]["seasons"].append((season, data["rows"]))
    league_data[league]["total_rows"] += data["rows"]

# Sort seasons within each league by season string
for league in league_data:
    league_data[league]["seasons"].sort(key=lambda x: x[0])
    # Calculate season range
    seasons_list = [s[0] for s in league_data[league]["seasons"]]
    league_data[league]["start_season"] = seasons_list[0]
    league_data[league]["end_season"] = seasons_list[-1]
    league_data[league]["season_count"] = len(seasons_list)

print(f"Valid entries (with league+season): {len(lookup)} out of {len(plan2)} total")

# Generate JSON output
json_output = {
    "manifest": "plan-7a8a7a646c0aadef48c3ed3437a87e6e556707f564ed474a029033dc604be7dd.json",
    "expected_sha": "9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae",
    "total_entries": len(plan2),
    "total_score_rows": sum(e.get("rows", 0) for e in plan2 if e.get("league") and e.get("season")),
    "total_core_rows": 6339,
    "total_combined": sum(e.get("rows", 0) for e in plan2 if e.get("league") and e.get("season")) + 6339,
    "leagues": {},
    "seasons": {}
}

# Populate leagues - sort by league name
league_names = sorted(league_data.keys())
for league in league_names:
    data = league_data[league]
    json_output["leagues"][league] = {
        "start_season": data["start_season"],
        "end_season": data["end_season"],
        "season_count": data["season_count"],
        "total_rows": data["total_rows"]
    }

print(f"Leagues: {len(json_output['leagues'])}")

# Populate seasons (aggregated across leagues)
season_agg = {}
for (league, season), data in lookup.items():
    if season not in season_agg:
        season_agg[season] = {"leagues": [], "total_rows": 0}
    season_agg[season]["leagues"].append(league)
    season_agg[season]["total_rows"] += data["rows"]

# Sort seasons by start year
sorted_seasons = sorted(season_agg.keys(), key=lambda x: int(x.split("-")[0]) if "-" in x else 0)
for season in sorted_seasons:
    data = season_agg[season]
    # Sort leagues
    leagues_sorted = sorted(data["leagues"])
    json_output["seasons"][season] = {
        "league_count": len(leagues_sorted),
        "leagues": leagues_sorted,
        "total_rows": data["total_rows"]
    }

with open("v75_approved_manifest_summary.json", "w", encoding="utf-8") as f:
    json.dump(json_output, f, indent=2, ensure_ascii=False)

print("Generated v75_approved_manifest_summary.json")

# Generate CSV league-season table
csv_rows = []
for league in league_names:
    data = league_data[league]
    for season, row_count in data["seasons"]:
        csv_rows.append({
            "league": league,
            "season": season,
            "rows": row_count,
            "start_season": data["start_season"],
            "end_season": data["end_season"],
            "season_count": data["season_count"]
        })

with open("v75_approved_league_season.csv", "w", encoding="utf-8", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=["league", "season", "rows", "start_season", "end_season", "season_count"])
    writer.writeheader()
    writer.writerows(csv_rows)

print("Generated v75_approved_league_season.csv")

# Also generate the plain text table
with open("v75_approved_league_season.txt", "w", encoding="utf-8") as f:
    f.write("LIG | SEASON | KAYIT SAYISI | BAŞLANGIÇ SEZONU | BİTİŞ SEZONU | SEZON SAYISI\n")
    f.write("-" * 100 + "\n")
    for row in csv_rows:
        f.write(f"{row['league']} | {row['season']} | {row['rows']} | {row['start_season']} | {row['end_season']} | {row['season_count']}\n")

print("Generated v75_approved_league_season.txt")

# Print summary
print("\n=== SUMMARY ===")
print(f"Approved manifest: plan-7a8a7a646c0aadef48c3ed3437a87e6e556707f564ed474a029033dc604be7dd.json")
print(f"Expected SHA: 9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae")
print(f"Plan total entries: {len(plan2)}")
print(f"Plan valid entries (with league+season): {len(lookup)}")
print(f"Plan 2 total score rows: {sum(e.get('rows', 0) for e in plan2 if e.get('league') and e.get('season'))}")
print(f"Core archive rows: 6,339")
print(f"Combined total: {sum(e.get('rows', 0) for e in plan2 if e.get('league') and e.get('season')) + 6339}")
print(f"Leagues: {len(json_output['leagues'])}")
print(f"Seasons: {len(json_output['seasons'])}")
print(f"League-season pairs: {len(lookup)}")

for league in league_names:
    d = league_data[league]
    print(f"  {league}: {d['season_count']} sezon, {d['start_season']} - {d['end_season']}, {d['total_rows']} kayıt")

for season in sorted_seasons:
    d = json_output["seasons"][season]
    print(f"  {season}: {d['league_count']} lig, {d['total_rows']} kayıt")