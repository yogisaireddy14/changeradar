import asyncio

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker


@pytest.fixture
def environment(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.db.base import Base
    from app.db.session import import_all_models
    from app.models.application import Application
    from app.services import cosmos_telemetry

    import_all_models()
    engine = create_engine(f"sqlite:///{(tmp_path / 'reader.sqlite').as_posix()}",
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(cosmos_telemetry, "SessionLocal", sessions)
    with sessions.begin() as db:
        app = Application(name="test", slug="test", organization_id="test-org")
        db.add(app)
        db.flush()
        monkeypatch.setattr(settings, "cosmos_application_id", app.id)
    yield sessions
    engine.dispose()


def test_replayed_item_is_processed_once(environment):
    from app.core.config import settings
    from app.models.phase9_10 import TelemetrySignal
    from app.services.cosmos_telemetry import process_item

    app = settings.cosmos_application_id
    item = {"id": "one", "schemaVersion": 1, "applicationId": app, "partitionKey": app,
            "kind": "traces", "payload": {"resourceSpans": [{"scopeSpans": [{"spans": [{"name": "request"}]}]}]}}
    asyncio.run(process_item(item))
    asyncio.run(process_item(item))
    with environment() as db:
        rows = db.scalars(select(TelemetrySignal)).all()
        assert len(rows) == 1
        assert rows[0].organization_id == "test-org"


def test_failed_item_has_no_processed_marker(environment):
    from app.core.config import settings
    from app.models.cosmos_telemetry import CosmosTelemetryProcessed
    from app.services.cosmos_telemetry import process_item

    app = settings.cosmos_application_id
    item = {"id": "bad", "schemaVersion": 1, "applicationId": app, "partitionKey": app,
            "kind": "traces", "payload": {"resourceSpans": [{"resource": {"attributes": [
                {"key": "changeradar.application_id", "value": {"stringValue": "other"}}
            ]}}]}}
    with pytest.raises(ValueError):
        asyncio.run(process_item(item))
    with environment() as db:
        assert db.scalar(select(func.count()).select_from(CosmosTelemetryProcessed)) == 0


def test_checkpoint_only_advances_when_saved(environment):
    from app.services.cosmos_telemetry import _read_checkpoint, _save_checkpoint
    assert _read_checkpoint() is None
    _save_checkpoint("first")
    assert _read_checkpoint() == "first"
    _save_checkpoint(None)
    assert _read_checkpoint() == "first"


def test_change_feed_uses_saved_continuation_and_application_partition(environment):
    from app.core.config import settings
    from app.services.cosmos_telemetry import _read_page

    class Pages:
        continuation_token = "next-token"
        def __next__(self):
            return iter([{"id": "one"}])
    class Results:
        def by_page(self, continuation_token):
            assert continuation_token == "old-token"
            return Pages()
    class Container:
        def query_items_change_feed(self, **kwargs):
            assert kwargs["partition_key"] == settings.cosmos_application_id
            assert kwargs["start_time"] == "Beginning"
            return Results()
    assert _read_page(Container(), "old-token") == ([{"id": "one"}], "next-token")


def test_item_marker_rolls_back_if_signal_ingestion_fails(environment, monkeypatch):
    from app.api.routes.operations import SignalIn, _ingest_otlp_batches
    from app.core.config import settings
    from app.models.cosmos_telemetry import CosmosTelemetryProcessed
    from app.models.phase9_10 import TelemetrySignal

    app = settings.cosmos_application_id
    monkeypatch.setattr(settings, "telemetry_max_batch_size", 1)
    signals = [SignalIn(application_id=app, service="s", signal_type="log"),
               SignalIn(application_id="missing", service="s", signal_type="log")]
    with environment() as db, pytest.raises(Exception):
        _ingest_otlp_batches(signals, db, "item-id")
    with environment() as db:
        assert db.get(CosmosTelemetryProcessed, "item-id") is None
        assert db.scalar(select(func.count()).select_from(TelemetrySignal)) == 0


def test_histogram_count_and_sum_are_ingested(environment):
    from app.api.routes.operations import ingest_otlp_metrics
    from app.core.config import settings
    from app.models.phase9_10 import TelemetrySignal

    class Request:
        async def json(self):
            return {"resourceMetrics": [{"scopeMetrics": [{"metrics": [{
                "name": "duration", "histogram": {"dataPoints": [{"count": "5", "sum": 7.5}]}
            }]}]}]}
    with environment() as db:
        result = asyncio.run(ingest_otlp_metrics(Request(), application_id=settings.cosmos_application_id, db=db))
        assert result["accepted"] == 2
    with environment() as db:
        assert set(db.scalars(select(TelemetrySignal.metric_name)).all()) == {"duration.count", "duration.sum"}
