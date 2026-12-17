import json
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.models.benchmark import GoldenDatasetRecord, BenchmarkRun
from app.services.benchmark_service import seed_dataset, evaluate_dataset

router = APIRouter(prefix="/benchmarks", tags=["golden-dataset-and-benchmarks"])

@router.get("/summary")
def dataset_summary(db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(GoldenDatasetRecord)) or 0
    splits = {name: db.scalar(select(func.count()).select_from(GoldenDatasetRecord).where(GoldenDatasetRecord.split == name)) or 0 for name in ("train", "validation", "test")}
    risks = {name: db.scalar(select(func.count()).select_from(GoldenDatasetRecord).where(GoldenDatasetRecord.risk_level == name)) or 0 for name in ("Low", "Moderate", "High", "Critical")}
    scenarios = db.scalar(select(func.count(func.distinct(GoldenDatasetRecord.scenario_id)))) or 0
    latest = db.scalar(select(func.count()).select_from(BenchmarkRun)) or 0
    return {"dataset_id":"changeradar-golden-v1", "version":"1.0.0", "total_records":total, "scenario_count":scenarios, "splits":splits, "risk_distribution":risks, "benchmark_run_count":latest, "seed_required":total == 0}

@router.get("/records")
def list_dataset_records(split: str | None = Query(default=None, pattern="^(train|validation|test)$"), limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)):
    stmt = select(GoldenDatasetRecord).order_by(GoldenDatasetRecord.id).limit(limit)
    if split: stmt = stmt.where(GoldenDatasetRecord.split == split)
    rows = db.scalars(stmt).all()
    return [json.loads(row.payload_json) for row in rows]

@router.post("/seed")
def seed_golden_dataset(db: Session = Depends(get_db)):
    try: return {"status":"seeded", **seed_dataset(db)}
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc: raise HTTPException(status_code=500, detail=str(exc)) from exc

@router.post("/evaluate")
def evaluate(split: str = Query(default="test", pattern="^(train|validation|test)$"), db: Session = Depends(get_db)):
    try: return evaluate_dataset(db, split)
    except ValueError as exc: raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/runs")
def list_runs(limit: int = Query(default=10, ge=1, le=100), db: Session = Depends(get_db)):
    rows = db.scalars(select(BenchmarkRun).order_by(BenchmarkRun.created_at.desc()).limit(limit)).all()
    return [{"id":r.id,"dataset_version":r.dataset_version,"split":r.split,"model_name":r.model_name,"sample_count":r.sample_count,"metrics":json.loads(r.metrics_json),"created_at":r.created_at.isoformat()} for r in rows]
