"""Offline score-only history. No HTTP, production credentials, or training path."""
from collections import Counter, defaultdict
import csv
from datetime import date
from functools import lru_cache
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import unicodedata

import pyarrow as pa
import pyarrow.parquet as pq

from app.jobs import v512_history as js, v514_history as txt

V518 = '449b1df790b49f916dacc218f2405bb3c14807b518dbb9221c779fda310a6ab4'
BASE = 'ad762774bbd59c3b68d02d5df11089cd1c419f2c9fba2eaa463ecdf8b28418dc'
EN = '6e4993ec11ef5f5951ad0d6406f2c98eafa57c34'
OF = '3b8066e9c5825a84536185b8f11482cee3c7cb97'
REF = '872c5c354161ace8408f3091b758c6af4cccca94'
PINS = {
    OF: 'f3307090d7e33504556a9f8292d1d44f72eab83b676a8ce0bad1c1f1cff3f094',
    REF: '222c86f98fe91241b29a1c15726f54957c8412c318cdf820ad6db6a8470760ce',
    EN: 'e67458a7066796a587a421e119d5dda2062b7d65fe8fa80a6e56a3f1d53d0a2c',
}
COUNTRIES = dict(england='en', germany='de', belgium='be', france='fr', spain='es', italy='it',
                 scotland='sco', turkey='tr', portugal='pt', greece='gr', holland='nl')
TECH = ('home_corners', 'away_corners', 'first_half_home_corners', 'first_half_away_corners',
        'home_yellow_cards', 'away_yellow_cards', 'home_red_cards', 'away_red_cards', 'referee')


def require(ok):
    if not ok:
        raise ValueError("HISTORY_INTEGRITY")


def digest(data):
    return sha256(data).hexdigest()


def checked(path, pin):
    require(re.fullmatch('[a-f0-9]{64}', pin))
    data = path.read_bytes()
    require(digest(data) == pin)
    return data


def pinned_rows(path, entry):
    data = checked(path, entry['sha256'])
    require(len(data) == entry['bytes'])
    rows = pq.ParquetFile(io.BytesIO(data)).read().to_pylist()
    require(len(rows) == entry['rows'])
    return rows


def audit(local, base):
    manifest = json.loads(checked(local / 'v518/manifests' / (V518+'.json'), V518))
    plan = json.loads(checked(base / 'plan.json', BASE))
    existing = set()
    scopes = set()
    technical = 0
    for entry in plan[:-1]:
        for r in pinned_rows(base / 'isolated' / entry['key'], entry):
            require(r['provider_match_id'] not in existing and r['status'] == 'FINISHED')
            require(all(type(r[k]) is int and r[k] >= 0 for k in ('home_score','away_score')))
            existing.add(r['provider_match_id'])
            scopes.add((r['league'], int(r['season'][:4])))
            technical += all(r.get(k) is not None for k in TECH)
    c = Counter()
    for part in manifest['partitions']:
        p = part['parquet']
        rows = pinned_rows(local/'v518/partitions'/(p['sha256']+'.parquet'), p)
        for r in rows:
            require((r['league'], r['season']) == (part['league'],part['season']))
            c['legacy'] += 1
            c['legacy_independent'] += r['independent_final_verified'] is True
            c['legacy_regulation'] += r['regulation_verified'] is True
            c['held_base_scope'] += (r['league'],int(r['season'][:4])) in scopes
    require(c['legacy'] == 63231 and len(existing) == 6339)
    c.update(base=len(existing), technical=technical, partitions=len(manifest['partitions']))
    return scopes,c


def blob(path, sha):
    data = path.read_bytes()
    require(js.git_blob(data) == sha)
    return data


def cached(root, pin):
    tree = json.loads((root/(pin+'.json')).read_bytes())
    require(tree['sha'] == pin and not tree['truncated'])
    files = []
    for entry in tree['tree']:
        path = entry['path']
        f = root/path.replace('/', '_')
        if f.is_file():
            files.append((path,f,entry['sha']))
    require(digest(encode([(path,sha) for path,_,sha in files])) == PINS[pin])
    yield from files


def scope(code, year):
    return js.LEAGUE_MAP.get(code,code), int(year)


def references(root):
    table = defaultdict(list)
    for path,f,sha in cached(root,REF):
        country = f.stem.split('_')[-1]
        if country not in COUNTRIES:
            continue
        blob(f,sha)
        with f.open(encoding='utf-8-sig',newline='') as stream:
            for n,r in enumerate(csv.DictReader(stream),2):
                if not ('1992' <= r['Season'] <= '2024') or not r['hgoal'].isdigit() or not r['vgoal'].isdigit():
                    continue
                pair = int(r['hgoal']), int(r['vgoal'])
                if r['FT'] != '%d-%d' % pair:
                    continue
                table[scope(COUNTRIES[country]+'.'+r['tier'],r['Season'])].append(
                    (r['Date'],r['home'],r['visitor'],*pair,sha,n))
    return table


def sources(local, root):
    files = [(path,local/'v512/openfootball/raw'/(sha+'.json'),sha) for path,sha in js.CATALOG.items()]
    files.extend(cached(root,OF))
    seen = set()
    for path,f,sha in files:
        data = blob(f,sha)
        group = scope(path.split('/')[1][:-5],path[:4])
        require(group not in seen)
        seen.add(group)
        rows = []
        for n,r in enumerate(json.loads(data)['matches']):
            score = r.get('score')
            if isinstance(score,dict):
                if set(score)-{'ht','ft'}:
                    continue
                score = score.get('ft')
            if js.pair(score) and r.get('date'):
                rows.append((r['date'],r['team1'],r['team2'],*score,sha,n))
        yield group,rows
    entries = [(e,local/'v514/raw'/(e['blob']+'.txt')) for e in txt.CATALOG]
    for path,f,sha in cached(root,EN):
        season, name = path.split('/')
        entries.append((dict(repo='england', revision=EN, league=scope('en.'+name[0],season[:4])[0],
                             season=season, qualifier=False, path=path, blob=sha),f))
    for e,f in entries:
        data = blob(f,e['blob'])
        group = e['league'],int(e['season'][:4])
        if group in seen or e['repo'] not in {'england','europe','belgium'}:
            continue
        if group == ('be.1',2021):  # cached season header conflict
            continue
        rows = txt.parse(e,data)[0]
        seen.add(group)
        yield group,[(r['date'],r['home_team'],r['away_team'],*r['reported_score'],e['blob'],r['source_line']) for r in rows]


def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',s.casefold()) if c.isalnum())


def signatures(rows):
    dates = defaultdict(set)
    for day,h,a,*_ in rows:
        dates[h].add((day,'home'))
        dates[a].add((day,'away'))
    return dates


def crosscheck(rows, refs):
    """Team aliases are season-local. Never infer identity from goals or odds."""
    refsig = signatures(refs)
    aliases = {}
    for team,sig in signatures(rows).items():
        matches = [other for other,s in refsig.items() if len(s & sig) >= 10
                   and len(s & sig) >= .9*max(len(s),len(sig))]
        if len(matches) == 1:
            a,b = norm(team),norm(matches[0])
            if min(len(a),len(b)) >= 3 and (a in b or b in a):
                aliases[team] = matches[0]
    counts = Counter(aliases.values())
    idx = defaultdict(list)
    for d,h,a,*rest in refs:
        idx[d,h,a].append(rest)
    slots = Counter((d,tuple(sorted([norm(h),norm(a)]))) for d,h,a,*_ in rows)
    for day,h,a,x,y,sha,n in rows:
        rh,ra = aliases.get(h),aliases.get(a)
        if rh == ra or counts[rh] != 1 or counts[ra] != 1 or slots[day,tuple(sorted([norm(h),norm(a)]))] != 1:
            continue
        hits = idx[day,rh,ra]
        if len(hits) != 1 or hits[0][:2] != [x,y]:
            continue
        yield dict(date=date.fromisoformat(day).isoformat(), home_team=h, away_team=a, home_score=x,
                   away_score=y, source_blob=sha, source_offset=n, check_blob=hits[0][2], check_line=hits[0][3])


def immutable(path,data):
    path.parent.mkdir(exist_ok=True,parents=True)
    if path.exists():
        require(path.read_bytes() == data)
    else:
        with path.open('xb') as f:
            f.write(data)


def encode(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':')).encode()


def build(local,base,root):
    scopes,c = audit(local,base)
    refs = references(root/'raw')
    parts = []
    keys = set()
    for (league,year),rows in sources(local,root/'raw'):
        if (league,year) in scopes or (league,year) not in refs:
            continue
        matches = list(crosscheck(rows,refs[league,year]))
        c['checked_candidates'] += len(rows)
        if not matches:
            continue
        season = f'{year}-{year+1}'
        for row in matches:
            k = (league,row['date'],*sorted([norm(row['home_team']),norm(row['away_team'])]))
            require(k not in keys)
            keys.add(k)
            c['pre2020' if year<2020 else 'recent'] += 1
        table = pa.Table.from_pylist(matches)
        output = io.BytesIO()
        pq.write_table(table,output,compression='zstd')
        raw = output.getvalue()
        pin = digest(raw)
        key = f'v75/history/{league}/{season}/{pin}.parquet'
        immutable(root/key,raw)
        parts.append(dict(league=league,season=season,rows=len(matches),key=key,sha256=pin,bytes=len(raw)))
        c['score_only'] += len(matches)
    c['combined'] = c['base']+c['score_only']
    manifest = encode(dict(schema='v75/history/1',parts=parts,coverage=dict(c),base_plan=BASE,legacy=V518,
                           training=False,publishable=False,licenses='OpenFootball public domain; engsoccerdata internal checks'))
    key = 'v75/history/'+digest(manifest)+'.json'
    immutable(root/key,manifest)
    plan = encode(parts+[dict(key=key,bytes=len(manifest),sha256=digest(manifest))])
    immutable(root/('plan-'+digest(plan)+'.json'),plan)
    return c,digest(manifest),digest(plan)


class Reader:
    """Pass a size-bounded get(key, limit). At most two score partitions cached per reader."""
    def __init__(self,get,pin):
        require(re.fullmatch('[a-f0-9]{64}',pin))
        raw = get('v75/history/'+pin+'.json',512_000)
        require(len(raw)<=512_000 and digest(raw)==pin)
        manifest = json.loads(raw)
        require(manifest['schema']=='v75/history/1' and manifest['publishable'] is False)
        self.get = get
        self.parts = {(p['league'],p['season']):p for p in manifest['parts']}
        require(len(self.parts)==len(manifest['parts'])<=512)
        self.read = lru_cache(maxsize=2)(self._read)

    def _read(self,league,season):
        p = self.parts[league,season]
        require('..' not in league and re.fullmatch('[a-z0-9.]+',league) and re.fullmatch('[0-9]{4}-[0-9]{4}',season))
        require(re.fullmatch('[0-9a-f]{64}',p['sha256']) and 0<p['bytes']<=2_000_000 and 0<p['rows']<=1200)
        require(p['key']==f"v75/history/{league}/{season}/{p['sha256']}.parquet")
        data = self.get(p['key'],p['bytes'])
        require(len(data)==p['bytes'] and digest(data)==p['sha256'])
        file = pq.ParquetFile(io.BytesIO(data))
        require(file.metadata.num_rows==p['rows'])
        return file.read(use_threads=False)
