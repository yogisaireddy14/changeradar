from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.application import Application
from app.schemas.platform import ApplicationCreate, ApplicationRead

router = APIRouter(prefix="/applications", tags=["applications"])


@router.get("", response_model=list[ApplicationRead])
def list_applications(db: Session = Depends(get_db)):
    return list(db.scalars(select(Application).order_by(Application.created_at.desc())).all())


@router.post("", response_model=ApplicationRead, status_code=status.HTTP_201_CREATED)
def create_application(payload: ApplicationCreate, db: Session = Depends(get_db)):
    if db.scalar(select(Application).where(Application.slug == payload.slug)):
        raise HTTPException(status_code=409, detail="Application slug already exists")
    item = Application(**payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item
