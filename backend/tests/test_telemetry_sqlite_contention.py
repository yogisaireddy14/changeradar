"""Concurrent ingestion should not make SQLite batches race each other."""
from concurrent.futures import ThreadPoolExecutor
import asyncio
from threading import Barrier

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker


def test_concurrent_sqlite_batches_are_all_stored(tmp_path):
    from app.api.routes.operations import SignalBatch, SignalIn, ingest_signals
    from app.db.base import Base
    from app.db.session import import_all_models
    from app.models.application import Application
    from app.models.phase9_10 import TelemetrySignal

    import_all_models()
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'telemetry.sqlite').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 0.05},
    )

    @event.listens_for(engine, "connect")
    def setup_sqlite(connection, _record):
        connection.execute("PRAGMA journal_mode=WAL")

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session.begin() as db:
        app = Application(name="test", slug="test")
        db.add(app)
        db.flush()
        app_id = app.id

    workers, size = 8, 20
    barrier = Barrier(workers)

    def send_batch(worker):
        payload = SignalBatch(signals=[SignalIn(
            application_id=app_id, service=f"svc-{worker}", signal_type="metric",
            metric_name="requests", metric_value=1.0,
        ) for _ in range(size)])
        with Session() as db:
            barrier.wait(timeout=10)
            return ingest_signals(payload, db)["accepted"]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        assert list(pool.map(send_batch, range(workers))) == [size] * workers
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(TelemetrySignal)) == workers * size
    engine.dispose()


def test_otlp_worker_preserves_organization_context(tmp_path):
    from app.api.routes.operations import ingest_otlp_traces
    from app.core.tenancy import org_context, system_context
    from app.db.base import Base
    from app.db.session import import_all_models
    from app.models.application import Application

    import_all_models()
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'tenants.sqlite').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session.begin() as db, system_context():
        app = Application(name="other", slug="other", organization_id="other-org")
        db.add(app)
        db.flush()
        other_app_id = app.id

    class Request:
        async def json(self):
            return {"resourceSpans": [{"scopeSpans": [{"spans": [{"name": "request"}]}]}]}

    with Session() as db, org_context("our-org"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(ingest_otlp_traces(Request(), application_id=other_app_id, db=db))
        assert exc.value.status_code == 404
    engine.dispose()


def test_otlp_signal_types_are_still_ingested(tmp_path):
    from app.api.routes.operations import ingest_otlp_logs, ingest_otlp_metrics, ingest_otlp_traces
    from app.db.base import Base
    from app.db.session import import_all_models
    from app.models.application import Application
    from app.models.phase9_10 import TelemetrySignal

    import_all_models()
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'otlp.sqlite').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session.begin() as db:
        app = Application(name="test", slug="test")
        db.add(app)
        db.flush()
        app_id = app.id

    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "service"}}]}
    inputs = [
        (ingest_otlp_traces, {"resourceSpans": [{"resource": resource, "scopeSpans": [{"spans": [
            {"name": "request", "traceId": "1", "spanId": "2", "startTimeUnixNano": "1", "endTimeUnixNano": "2"}
        ]}]}]}),
        (ingest_otlp_metrics, {"resourceMetrics": [{"resource": resource, "scopeMetrics": [{"metrics": [
            {"name": "requests", "gauge": {"dataPoints": [{"asInt": "1"}]}}
        ]}]}]}),
        (ingest_otlp_logs, {"resourceLogs": [{"resource": resource, "scopeLogs": [{"logRecords": [
            {"body": {"stringValue": "message"}}
        ]}]}]}),
    ]

    class Request:
        def __init__(self, payload):
            self.payload = payload

        async def json(self):
            return self.payload

    for handler, payload in inputs:
        with Session() as db:
            result = asyncio.run(handler(Request(payload), application_id=app_id, db=db))
            assert result["accepted"] == 1
    with Session() as db:
        kinds = set(db.scalars(select(TelemetrySignal.signal_type)).all())
        assert kinds == {"trace", "metric", "log"}
    engine.dispose()


def test_large_otlp_metric_batches_are_not_truncated(tmp_path):
    from app.api.routes.operations import ingest_otlp_metrics
    from app.db.base import Base
    from app.db.session import import_all_models
    from app.models.application import Application
    from app.models.phase9_10 import TelemetrySignal

    import_all_models()
    engine = create_engine(f"sqlite:///{(tmp_path / 'large.sqlite').as_posix()}",
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session.begin() as db:
        app = Application(name="test", slug="test")
        db.add(app)
        db.flush()
        app_id = app.id

    class Request:
        async def json(self):
            return {"resourceMetrics": [{"scopeMetrics": [{"metrics": [{
                "name": "requests", "gauge": {"dataPoints": [{"asInt": "1"}] * 510}
            }]}]}]}

    with Session() as db:
        assert asyncio.run(ingest_otlp_metrics(Request(), application_id=app_id, db=db))["accepted"] == 510
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(TelemetrySignal)) == 510
    engine.dispose()


def test_large_batch_rolls_back_all_chunks_on_failure(tmp_path, monkeypatch):
    from app.api.routes.operations import SignalIn, _ingest_otlp_batches
    from app.core.config import settings
    from app.db.base import Base
    from app.db.session import import_all_models
    from app.models.application import Application
    from app.models.phase9_10 import TelemetrySignal

    import_all_models()
    engine = create_engine(f"sqlite:///{(tmp_path / 'rollback.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session.begin() as db:
        app = Application(name="test", slug="test")
        db.add(app)
        db.flush()
        app_id = app.id
    monkeypatch.setattr(settings, "telemetry_max_batch_size", 1)
    signals = [SignalIn(application_id=app_id, service="service", signal_type="log"),
               SignalIn(application_id="missing", service="service", signal_type="log")]
    with Session() as db, pytest.raises(HTTPException):
        _ingest_otlp_batches(signals, db)
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(TelemetrySignal)) == 0
    engine.dispose()
