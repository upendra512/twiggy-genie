from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from twiggy import db
from twiggy.app import app


@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_health_database_readiness(tmp_path,monkeypatch):
    engine=db.make_engine("sqlite:///"+str(tmp_path/"readiness.db"))
    monkeypatch.setattr(db,"engine",engine)
    try:
        with TestClient(app) as client:
            res=client.get("/api/health")
            assert res.status_code==200
            assert res.json()=={"status":"ok","database":"ready","restaurants":120,"dishes":3000}
            assert res.headers["Cache-Control"]=="no-store"

            def failed_connection():
                raise OperationalError("private query",{},RuntimeError("private connection detail"))

            with monkeypatch.context() as broken:
                broken.setattr(engine,"connect",failed_connection)
                res=client.get("/api/health")
                assert res.status_code==503
                assert res.json()=={"status":"unavailable","database":"unreachable"}
                assert "private" not in res.text
            assert client.get("/api/health").status_code==200
    finally:
        engine.dispose()
