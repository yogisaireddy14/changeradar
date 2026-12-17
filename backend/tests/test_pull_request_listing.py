from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.integration import IntegrationConnection
from app.api.routes import integrations as integrations_route


class FakePullRequest:
    def model_dump(self):
        return {
            "provider": "github",
            "number": 42,
            "title": "Improve checkout validation",
            "state": "open",
            "author": "yogi",
            "source_branch": "feature/checkout-validation",
            "target_branch": "main",
            "url": "https://github.com/acme/shop/pull/42",
            "repository": "acme/shop",
            "draft": False,
            "updated_at": "2026-12-02T10:00:00Z",
        }


class FakeAdapter:
    def list_pull_requests(self, repository, state="open", limit=50):
        assert repository == "acme/shop"
        assert state == "open"
        assert limit == 50
        return [FakePullRequest()]


def test_list_pull_requests_returns_open_provider_changes(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    connection = IntegrationConnection(
        id="integration-1", provider="github", name="GitHub", enabled=True
    )
    db.add(connection)
    db.commit()

    monkeypatch.setattr(integrations_route, "build_adapter", lambda *args, **kwargs: FakeAdapter())
    result = integrations_route.list_pull_requests(
        integration_id="integration-1",
        repository="acme/shop",
        state="open",
        limit=50,
        db=db,
    )

    assert result["count"] == 1
    assert result["pull_requests"][0]["number"] == 42
    assert result["pull_requests"][0]["title"] == "Improve checkout validation"
    db.close()
    engine.dispose()
