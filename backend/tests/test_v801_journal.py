from io import BytesIO

import pytest

from app.storage.v801_journal import Journal, DurableQuota, PREFIX
from app.storage.v68 import BUCKET


class Remote:
    """One simulated durable bucket shared across independent runners."""
    def __init__(self):
        self.objects={}
        self.before_put=None

    def list_objects_v2(self, *, Bucket, Prefix, MaxKeys):
        assert Bucket==BUCKET and Prefix.startswith(PREFIX)
        keys=sorted(k for k in self.objects if k.startswith(Prefix))
        return dict(Contents=[dict(Key=k) for k in keys[:MaxKeys]],IsTruncated=len(keys)>MaxKeys)

    def get_object(self, *, Bucket, Key):
        assert Bucket==BUCKET and Key.startswith(PREFIX)
        raw=self.objects[Key]
        return dict(Body=BytesIO(raw),ContentLength=len(raw))

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch):
        assert Bucket==BUCKET and Key.startswith(PREFIX) and IfNoneMatch=="*"
        if self.before_put:
            callback=self.before_put
            self.before_put=None
            callback()
        if Key in self.objects:
            raise FileExistsError(Key)
        self.objects[Key]=Body


def test_worker_restart_preserves_state():
    remote=Remote()
    first=Journal(remote,"state")
    saved=first.append(None,dict(predictions={"frozen":{"sha256":"existing"}},completed=["day/bulletin"]))
    second=Journal(remote,"state")
    assert second.head()==saved
    next_doc=second.append(saved,dict(saved["body"]["payload"],completed=["day/bulletin","day/results"]))
    assert next_doc["body"]["revision"]==2
    assert first.head()==next_doc
    assert len(remote.objects)==2
    with pytest.raises(RuntimeError,match="STALE_WRITER"):
        first.append(saved,{})


def test_concurrent_reservations_fail_closed():
    remote=Remote()
    first=DurableQuota(remote,"2026-12-15",2)
    other=DurableQuota(remote,"2026-12-15",2)
    remote.before_put=other.reserve
    with pytest.raises(RuntimeError,match="CONCURRENT_WRITER"):
        first.reserve()
    assert first.status()["requests"]==1
    first.reserve()
    with pytest.raises(RuntimeError,match="QUOTA_EXHAUSTED"):
        other.reserve()
    assert len(remote.objects)==2


def test_429_and_crash_reservation_survive_restart():
    remote=Remote()
    q=DurableQuota(remote,"2026-12-15",5)
    q.reserve()
    # Crash before HTTP: reservation is never refunded.
    restarted=DurableQuota(remote,"2026-12-15",5)
    assert restarted.status()["requests"]==1
    restarted.block()
    with pytest.raises(RuntimeError,match="QUOTA_EXHAUSTED"):
        DurableQuota(remote,"2026-12-15",5).reserve()
    assert DurableQuota(remote,"2026-12-16",5).status()["requests"]==0
    with pytest.raises(ValueError,match="QUOTA_STATE"):
        DurableQuota(remote,"2026-12-15",6).status()


def test_integrity_gap_and_scope():
    remote=Remote()
    j=Journal(remote,"state")
    first=j.append(None,{"day":"first"})
    second=j.append(first,{"day":"second"})
    j.append(second,{"day":"third"})
    remote.objects.pop(j.key(2))
    with pytest.raises(ValueError,match="JOURNAL_GAP"):
        j.head()
    with pytest.raises(ValueError):
        Journal(remote,"../archive")
    remote.objects[j.key(3)]=b'{}'
    with pytest.raises((KeyError,ValueError)):
        j.head()


def test_returned_revision_is_not_aliased_to_mutable_state():
    remote=Remote()
    journal=Journal(remote,"state")
    state={"completed":[]}
    first=journal.append(None,state)
    state["completed"].append("new-job")
    assert first["body"]["payload"]["completed"]==[]
    assert journal.append(first,state)["body"]["payload"]["completed"]==["new-job"]
