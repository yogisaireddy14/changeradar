import json
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db.base import Base
from app.models.benchmark import GoldenDatasetRecord, BenchmarkRun
from app.services.benchmark_service import seed_dataset, evaluate_dataset


def make_db():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_seed_is_idempotent(benchmark_dataset):
    db=make_db()
    first=seed_dataset(db); second=seed_dataset(db)
    assert first["inserted"] == 72
    assert second["inserted"] == 0
    assert second["updated"] == 72
    assert db.query(GoldenDatasetRecord).count() == 72
    db.close()


def test_test_split_evaluation_persists_run(benchmark_dataset):
    db=make_db(); seed_dataset(db)
    result=evaluate_dataset(db,"test")
    assert result["sample_count"] == 16
    assert "risk_level_accuracy" in result["metrics"]
    assert "impact_component_micro" in result["metrics"]
    assert db.query(BenchmarkRun).count() == 1
    db.close()
