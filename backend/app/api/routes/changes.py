from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.application import Application, ChangeRecord
from app.schemas.platform import ChangeCreate, ChangeRead
from app.services.risk_engine import calculate_change_risk

router = APIRouter(prefix="/changes", tags=["changes"])


@router.get("", response_model=list[ChangeRead])
def list_changes(db: Session = Depends(get_db)):
    return list(db.scalars(select(ChangeRecord).order_by(ChangeRecord.created_at.desc()).limit(20)).all())


@router.post("", response_model=ChangeRead, status_code=status.HTTP_201_CREATED)
def create_change(payload: ChangeCreate, db: Session = Depends(get_db)):
    criticality = "Medium"
    if payload.application_id:
        application = db.get(Application, payload.application_id)
        if not application:
            raise HTTPException(status_code=404, detail="Application not found")
        criticality = application.criticality

    score, level = calculate_change_risk(
        payload.title, payload.description, payload.change_type, criticality
    )
    item = ChangeRecord(
        **payload.model_dump(), risk_score=score, risk_level=level, status="Submitted"
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item
