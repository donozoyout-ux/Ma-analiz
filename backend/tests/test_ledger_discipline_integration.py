"""Shared isolated PostgreSQL; no real .env, storage, sources or publication."""
from test_prediction_ledger_postgres import db
from test_prediction_ledger_evidence import candidate
from dataclasses import replace
from datetime import date
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from app.models import HistoricalDisciplineMatch as H, PredictionPublication as P
from app.models.metadata import ArchiveJob
from app.historical.discipline_csv import DisciplineRow
from app.jobs.historical_discipline_import import archive_then_index, write_verified_file
from app.storage.archive import ArchiveReceipt
from app.storage.r2 import InMemoryObjectStore


def synthetic():
    key=sha256(str(uuid4()).encode()).hexdigest()
    row=DisciplineRow(key,"de.bl1","Bundesliga","2024-2025",date(2024,8,17),
                      "ISOLATED Home","ISOLATED Away",0,5,None,2,None,0)
    return {"source":"football-data.co.uk","source_url":"https://www.football-data.co.uk/mmz4281/2425/D1.csv",
            "file_sha256":sha256(key.encode()).hexdigest(),"league":"de.bl1","season":"2024-2025","rows":[row]}


def test_merged_head_both_routers_and_retention_independence(db):
    from app.main import app
    assert db.scalar(text("SELECT version_num FROM alembic_version"))=="0013_ledger_discipline_merge"
    paths={route.path for route in app.routes}
    assert {"/api/v1/prediction-ledger","/api/v1/historical-discipline/matches"} <= paths
    p,match=candidate(db)
    report=synthetic();store=InMemoryObjectStore()
    outcome=archive_then_index(db,store,report=report,permission_reference="SYNTHETIC-NOT-A-LICENCE")
    db.delete(match);db.commit()
    assert db.get(P,p.id) is not None
    saved=db.get(H,report["rows"][0].source_key)
    assert saved.home_corners==0 and saved.home_reds is None
    assert store.head_object(outcome["r2_key"]) is not None
    with pytest.raises(DBAPIError):
        with db.begin_nested(): db.execute(text("DELETE FROM historical_discipline_matches"))


def test_failed_readback_does_not_insert_stats_and_resume_reuses_object(db):
    class OnceBroken(InMemoryObjectStore):
        broken=True
        writes=0
        def put_object_if_absent(self,*args,**kwargs):
            self.writes+=1
            return super().put_object_if_absent(*args,**kwargs)
        def get_object(self,key):
            return b"corrupt" if self.broken else super().get_object(key)
    report=synthetic();store=OnceBroken()
    with pytest.raises(RuntimeError):
        archive_then_index(db,store,report=report,permission_reference="SYNTHETIC-NOT-A-LICENCE")
    db.rollback()
    assert db.get(H,report["rows"][0].source_key) is None
    assert store.writes==1
    store.broken=False
    result=archive_then_index(db,store,report=report,permission_reference="SYNTHETIC-NOT-A-LICENCE")
    assert result["inserted"]==1 and store.writes==1
    assert archive_then_index(db,store,report=report,permission_reference="SYNTHETIC-NOT-A-LICENCE")["unchanged"]==1


def test_receipt_cannot_index_different_stats(db):
    report=synthetic();store=InMemoryObjectStore()
    from app.historical.discipline_archive import archive_source_file
    from app.storage.archive import SQLArchiveTracker
    receipt=archive_source_file(store,SQLArchiveTracker(db),report=report,permission_reference="SYNTHETIC-NOT-A-LICENCE")
    changed={**report,"rows":[replace(report["rows"][0],home_corners=99)]}
    with pytest.raises(ValueError,match="R2_SQL_CONTENT_MISMATCH"):
        write_verified_file(db,report=changed,permission_reference="SYNTHETIC-NOT-A-LICENCE",receipt=receipt)
    assert db.get(H,report["rows"][0].source_key) is None
