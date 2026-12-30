from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db.base import Base
from app.db.session import get_db
from app.api.routes.benchmarks import router

engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
TestingSession=sessionmaker(bind=engine,autoflush=False,autocommit=False)
Base.metadata.create_all(engine)

def override_db():
    db=TestingSession()
    try: yield db
    finally: db.close()

app=FastAPI()
app.include_router(router,prefix="/api/v1")
app.dependency_overrides[get_db]=override_db
client=TestClient(app)

def test_seed_summary_and_evaluation_api(benchmark_dataset):
    seeded=client.post("/api/v1/benchmarks/seed")
    assert seeded.status_code == 200
    assert seeded.json()["total"] == 72
    summary=client.get("/api/v1/benchmarks/summary").json()
    assert summary["splits"] == {"train":40,"validation":16,"test":16}
    result=client.post("/api/v1/benchmarks/evaluate?split=test")
    assert result.status_code == 200
    assert result.json()["sample_count"] == 16
    assert client.get("/api/v1/benchmarks/runs").json()[0]["split"] == "test"
