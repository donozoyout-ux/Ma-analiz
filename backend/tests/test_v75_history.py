import io
import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from app.archive.v75_history import Reader, crosscheck, digest, encode, immutable


def schedule(h='Athletic',a='United'):
    return [(f'2012-01-{n:02d}',h,a,0,1,'blob',n) for n in range(1,12)]


def test_score_and_fixture_identity():
    rows = schedule()
    reference = schedule('Athletic FC','United FC')
    assert len(list(crosscheck(rows,reference))) == 11
    assert not list(crosscheck(rows,schedule('Unrelated','United')))
    assert not list(crosscheck(rows,reference[:8]))
    assert not list(crosscheck(rows,schedule('United','Athletic')))
    assert not list(crosscheck(rows,reference + schedule('Other','Opponent')))
    reference[0] = (*reference[0][:3],4,7,'blob',1)
    assert len(list(crosscheck(rows,reference))) == 10
    assert len(list(crosscheck(rows+[rows[1]],reference))) == 9


def test_reader_bound_and_corruption():
    files = {}
    parts = []
    for league in ('a','b','c'):
        buf = io.BytesIO()
        pq.write_table(pa.table({'date':['2012-01-01']}),buf)
        data = buf.getvalue()
        key = f'v75/history/{league}/2011-2012/{digest(data)}.parquet'
        files[key] = data
        parts.append(dict(key=key,league=league,season='2011-2012',rows=1,bytes=len(data),sha256=digest(data)))
    manifest = encode(dict(parts=parts,publishable=False,schema='v75/history/1'))
    pin = digest(manifest)
    files[f'v75/history/{pin}.json'] = manifest
    reader = Reader(lambda k,n:files[k][:n],pin)
    for league in ('a','b','c'):
        assert reader.read(league,'2011-2012').num_rows == 1
    assert reader.read.cache_info().currsize == 2
    files[parts[0]['key']] = b'?' * len(data)
    with pytest.raises(ValueError):
        reader.read('a','2011-2012')
    with pytest.raises(ValueError):
        Reader(lambda k,n:b'{}',pin)


def test_immutable(tmp_path):
    f = tmp_path/'p'
    immutable(f,b'a')
    immutable(f,b'a')
    with pytest.raises(ValueError):
        immutable(f,b'b')
    assert f.read_bytes() == b'a'
