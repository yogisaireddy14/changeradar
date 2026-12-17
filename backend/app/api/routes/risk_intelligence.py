from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.risk_assessment import RiskAssessment
from app.schemas.risk import RiskAssessmentRead, RiskAssessmentRequest
from app.services.dependency_risk_service import assess_change_risk

router = APIRouter(prefix="/risk-intelligence", tags=["dependency-and-risk-intelligence"])


@router.post("/assessments", response_model=RiskAssessmentRead)
def create_assessment(payload: RiskAssessmentRequest, db: Session = Depends(get_db)):
    try:
        return assess_change_risk(db, payload.change_analysis_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=f"Risk assessment dependency graph unavailable: {type(exc).__name__}: {exc}") from exc


@router.get("/assessments", response_model=list[RiskAssessmentRead])
def list_assessments(
    application_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(RiskAssessment).order_by(RiskAssessment.created_at.desc()).limit(limit)
    if application_id:
        stmt = stmt.where(RiskAssessment.application_id == application_id)
    return list(db.scalars(stmt).all())


@router.get("/assessments/{assessment_id}", response_model=RiskAssessmentRead)
def get_assessment(assessment_id: str, db: Session = Depends(get_db)):
    row = db.get(RiskAssessment, assessment_id)
    if not row:
        raise HTTPException(status_code=404, detail="Risk assessment not found")
    return row
