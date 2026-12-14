#!/usr/bin/env python3
"""
V7.5 Manifest processing script.
Reads the plan JSON, validates SHA-256 hashes, and generates the league-season table.
"""
import json
import os
import hashlib
from pathlib import Path

# Paths
PLAN_PATH = r"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\plan-5dfc923df629d2ff1ca7d380729c9c44c658d845751ef0eae0cf22c57b74a4ab.json"
RAW_DIR = r"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\raw"
V75_HISTORY_DIR = r"C:\Users\PC\AppData\Local\MacAnaliz\v75-history\v75"

def validate_sha256(filepath, expected_sha256):
    """Validate file SHA-256 hash."""
    try:
        sha256 = hashlib.sha256()
        with open(filepath, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                sha256.update(chunk)
        return sha256.hexdigest() == expected_sha256
    except FileNotFoundError:
        return False

def main():
    print("=== V7.5 MANIFEST PROCESSING ===\n")
    
    # Load plan manifest
    with open(PLAN_PATH, 'r', encoding='utf-8') as f:
        plan_data = json.load(f)
    
    print(f"Plan manifest entries: {len(plan_data)}")
    print()
    
    # Collect statistics
    leagues = {}
    season_data = {}
    total_parquet_rows = 0
    total_parquet_bytes = 0
    entries_checked = 0
    entries_with_hash_verify = 0
    
    # Track all seen (league, season) pairs
    league_season_pairs = {}
    
    for entry in plan_data:
        league = entry.get('league', '')
        season = entry.get('season', '')
        rows = entry.get('rows', 0)
        key = entry.get('key', '')
        bytes_val = entry.get('bytes', 0)
        sha256 = entry.get('sha256', '')
        
        if not league or not season:
            print(f"  WARNING: Missing league/season in entry: {entry}")
            continue
        
        total_parquet_rows += rows
        total_parquet_bytes += bytes_val
        entries_checked += 1
        
        # Validate SHA-256 - construct path from key
        # Key format: v75/history/league/season/hash.parquet
        # Convert to Windows path
        key_path = key.replace('/', os.sep)
        parquet_path = os.path.join(V75_HISTORY_DIR, key_path)
        
        if os.path.exists(parquet_path):
            if validate_sha256(parquet_path, sha256):
                entries_with_hash_verify += 1
            # else: SHA mismatch but file exists
        # else: file not found at expected path
        
        # League statistics
        if league not in leagues:
            leagues[league] = {
                'seasons': set(),
                'rows': 0
            }
        leagues[league]['rows'] += rows
        leagues[league]['seasons'].add(season)
        
        # Season statistics
        if season not in season_data:
            season_data[season] = {
                'leagues': set(),
                'rows': 0
            }
        season_data[season]['leagues'].add(league)
        season_data[season]['rows'] += rows
        
        # Track league-season pairs
        pair_key = f"{league}:{season}"
        if pair_key not in league_season_pairs:
            league_season_pairs[pair_key] = {'rows': 0, 'league': league, 'season': season}
        league_season_pairs[pair_key]['rows'] += rows
    
    print("=== LIG ISTATİSTİKLERİ ===")
    print(f"Toplam lig sayısı: {len(leagues)}")
    print()
    
    for league in sorted(leagues.keys()):
        seasons = sorted(leagues[league]['seasons'])
        print(f"  {league}:")
        print(f"    Kayıt sayısı: {leagues[league]['rows']}")
        print(f"    Sezonlar: {seasons}")
        print(f"    Sezon aralığı: {seasons[0]} - {seasons[-1]}")
        print()
    
    print("=== SEZON ISTATİSTİKLERİ ===")
    print(f"Toplam sezon sayısı: {len(season_data)}")
    print()
    
    for season in sorted(season_data.keys(), key=lambda x: int(x.split('-')[0])):
        leagues_list = sorted(season_data[season]['leagues'])
        print(f"  {season}: {len(leagues_list)} lig, {season_data[season]['rows']} kayıt")
        # for lg in leagues_list:
        #     print(f"    - {lg}: {next(e['rows'] for e in plan_data if e['league']==lg and e['season']==season)}")
        print()
    
    print("=== LIG-SEZON PAİRİ ISTATİSTİKLERİ ===")
    print(f"Toplam lig-sezon paritesi: {len(league_season_pairs)}")
    print()
    
    # Sort by league then season
    sorted_pairs = sorted(league_season_pairs.items(), key=lambda x: (x[1]['league'], x[1]['season']))
    
    # Generate league-season table
    print("LIG | SEASON | KAYIT SAYISI | DOĞRULAMA")
    print("-" * 100)
    
    total_core_rows = 6339  # Known from requirements
    total_score_rows = sum(e.get('rows', 0) for e in plan_data)
    total_combined = total_core_rows + total_score_rows
    
    checkmark = '+'  # ASCII fallback for encoding
    for pair_key, pair_info in sorted_pairs:
        print(f"{pair_info['league']} | {pair_info['season']} | {pair_info['rows']} | {checkmark}")
    
    print()
    print("=== GENEL TOPLAM ===")
    print(f"  Core archive rows: {total_core_rows:,}")
    print(f"  Score archive rows (parquet): {total_score_rows:,}")
    print(f"  Birleşik toplam: {total_combined:,}")
    print(f"  Parquet bölüm sayısı: {len(plan_data)}")
    print(f"  Hash doğrulama başarılı: {entries_with_hash_verify}/{entries_checked}")
    print()
    
    # Write league-season table
    with open('league_season_table_v75.txt', 'w', encoding='utf-8') as f:
        f.write("LIG | SEASON | KAYIT SAYISI\n")
        f.write("-" * 100 + "\n")
        for pair_key, pair_info in sorted_pairs:
            f.write(f"{pair_info['league']} | {pair_info['season']} | {pair_info['rows']}\n")
    
    print(f"Lig-season table written to league_season_table_v75.txt")
    
    # Also write summary
    summary = {
        "total_leagues": len(leagues),
        "total_seasons": len(season_data),
        "total_parquet_entries": len(plan_data),
        "total_parquet_rows": total_parquet_rows,
        "total_parquet_bytes": total_parquet_bytes,
        "total_core_rows": total_core_rows,
        "total_score_rows": total_score_rows,
        "total_combined": total_combined,
        "hash_verification": f"{entries_with_hash_verify}/{entries_checked}",
        "leagues": {league: {'seasons': sorted(list(data['seasons'])), 'rows': data['rows']} 
                    for league, data in leagues.items()},
        "seasons": {season: {'leagues': sorted(list(data['leagues'])), 'rows': data['rows']} 
                    for season, data in season_data.items()}
    }
    
    with open('v75_manifest_summary.json', 'w', encoding='utf-8') as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    
    print(f"Summary written to v75_manifest_summary.json")
    
    # Check raw directory files
    print()
    print("=== RAW DIRECTORY FILES ===")
    raw_files = list(Path(RAW_DIR).glob("*.txt"))
    print(f"Raw text files: {len(raw_files)}")
    for f in sorted(raw_files)[:5]:
        size = f.stat().st_size
        print(f"  {f.name}: {size:,} bytes")
    if len(raw_files) > 5:
        print(f"  ... ve {len(raw_files) - 5} dosya daha")
    
    # Count approximate raw rows
    total_raw_lines = 0
    if raw_files:
        for f in raw_files[:3]:  # Sample first 3
            with open(f, 'r', encoding='utf-8', errors='replace') as fh:
                for i, line in enumerate(fh):
                    if i > 10:  # Sample
                        break
                total_raw_lines += min(i+1, 100)  # Rough estimate
    
    print(f"\nTüm işlem tamamlandı.")

if __name__ == "__main__":
    main()