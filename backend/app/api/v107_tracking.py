"""Read-only public summary. Never return Telegram legs, credentials or storage keys."""
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo
import gzip
import io
import json
import re

from app.storage.v6610 import BUCKET, open_client

IST = ZoneInfo("Europe/Istanbul")
PREFIX = 'v107/reports/'
LOCK = Lock()
_cache = None
_expires = 0


def counts(row):
    result = {name:row[name] for name in ('correct','incorrect','pending')}
    if not all(type(n) is int and 0 <= n <= 100000 for n in result.values()):
        raise ValueError('count')
    return result


def project(doc, now):
    stamp = datetime.fromisoformat(doc['at'])
    if doc['schema'] != 1 or stamp > now:
        raise ValueError('snapshot')
    periods = {}
    for days in ('1','7','30','90'):
        s = doc['summary'][days]
        periods[days] = dict(overall=counts(s['overall']),coupons=counts(s['coupons']),
                             leagues={k:counts(v) for k,v in s['leagues'].items() if re.fullmatch(r'[a-z0-9.]{1,20}',k)})
    decisions = {}
    history = {}
    labels = {'1X2':['Ev sahibi kazanır','Beraberlik','Deplasman kazanır'],
              'OVER_2_5':['2,5 gol alt','2,5 gol üst'],'BTTS':['Karşılıklı gol yok','Karşılıklı gol var']}
    for uid,r in doc['rows'].items():
        day = r['day']
        league = r['league']
        if (r['id'] != uid or not re.fullmatch(r'[a-z0-9.]{1,20}', league)
                or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or day > str(now.date())):
            continue
        won = r.get('result', {}).get('won')
        field = 'correct' if won is True else 'incorrect' if won is False else 'pending'
        empty = dict(correct=0, incorrect=0, pending=0)
        group = history.setdefault(day, dict(overall=empty.copy(), leagues={}))
        group['overall'][field] += 1
        group['leagues'].setdefault(league, empty)[field] += 1
        if day != str(now.date()):
            continue
        kickoff = datetime.fromisoformat(r['kickoff'])
        locked = datetime.fromisoformat(r['locked'])
        if not locked <= stamp < kickoff or kickoff <= now:
            continue
        c = r['primary']
        options = labels.get(c['market'],[])
        if (type(c['index']) is int and 0 <= c['index'] < len(options)
                and type(c['percent']) is int and 0 <= c['percent'] <= 100):
            decisions[uid] = dict(home=r['home'],away=r['away'],league=r['league'],kickoff=r['kickoff'],
                                 label=options[c['index']],percent=c['percent'])
    return dict(at=stamp.isoformat(),periods=periods,decisions=decisions,history=history)


def load(client, now):
    items = client.list_objects_v2(Bucket=BUCKET,Prefix=PREFIX,MaxKeys=1).get('Contents',[])
    if not items:
        return {'status':'EMPTY'}
    key = items[0]['Key']
    if not re.fullmatch(r'v107/reports/[0-9]{13}\.json\.gz',key):
        raise ValueError('scope')
    return project(read_document(client, key), now)


def read_document(client, key):
    obj = client.get_object(Bucket=BUCKET,Key=key)
    with closing(obj['Body']) as body:
        raw = body.read(8_000_001)
    if len(raw)>8_000_000 or sha256(raw).hexdigest()!=obj['Metadata']['sha256']:
        raise ValueError('integrity')
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        decoded = stream.read(16_000_001)
    if len(decoded)>16_000_000:
        raise ValueError('size')
    return json.loads(decoded)


def current():
    global _cache, _expires
    with LOCK:
        if monotonic() >= _expires:
            try:
                with closing(open_client()) as client:
                    _cache = load(client,datetime.now(IST))
                _expires = monotonic()+180
            except Exception:
                _cache = {'status':'UNAVAILABLE'}
                _expires = monotonic()+30
        return _cache
