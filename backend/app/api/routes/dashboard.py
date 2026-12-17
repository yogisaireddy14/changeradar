from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.application import Application, ChangeRecord

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary")
def dashboard_summary(db: Session = Depends(get_db)):
    application_count = db.scalar(select(func.count()).select_from(Application)) or 0
    change_count = db.scalar(select(func.count()).select_from(ChangeRecord)) or 0
    high_risk_count = db.scalar(
        select(func.count()).select_from(ChangeRecord).where(
            ChangeRecord.risk_level.in_(["High", "Critical"])
        )
    ) or 0
    critical_apps = db.scalar(
        select(func.count()).select_from(Application).where(
            Application.criticality == "Critical"
        )
    ) or 0
    recent_changes = list(
        db.scalars(select(ChangeRecord).order_by(ChangeRecord.created_at.desc()).limit(5)).all()
    )
    risk_rows = db.execute(
        select(ChangeRecord.risk_level, func.count())
        .group_by(ChangeRecord.risk_level)
    ).all()
    risk_distribution = {level: count for level, count in risk_rows}
    return {
        "application_count": application_count,
        "change_count": change_count,
        "high_risk_count": high_risk_count,
        "critical_applications": critical_apps,
        "risk_distribution": {
            "Low": risk_distribution.get("Low", 0),
            "Moderate": risk_distribution.get("Moderate", 0),
            "High": risk_distribution.get("High", 0),
            "Critical": risk_distribution.get("Critical", 0),
        },
        "recent_changes": [
            {
                "id": item.id,
                "title": item.title,
                "risk_score": item.risk_score,
                "risk_level": item.risk_level,
                "status": item.status,
                "created_at": item.created_at.isoformat(),
            }
            for item in recent_changes
        ],
    }
