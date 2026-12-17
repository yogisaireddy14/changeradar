import logging

from app.core.errors import UpstreamError, upstream_message

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.schemas.intelligence import ChangeAnalysisRequest, ChangeAnalysisRead
from app.services.change_intelligence_service import analyze_pull_request

router = APIRouter(prefix="/change-intelligence", tags=["universal change intelligence"])
logger = logging.getLogger(__name__)


def _analysis_read(db: Session, item: ChangeIntelligenceAnalysis) -> ChangeAnalysisRead:
    from app.models.application import ChangeRecord

    change = db.get(ChangeRecord, item.change_record_id)
    result = ChangeAnalysisRead.model_validate(item)
    return result.model_copy(update={"application_id": change.application_id if change else None})


@router.post("/analyze", response_model=ChangeAnalysisRead)
def analyze_change(payload: ChangeAnalysisRequest, db: Session = Depends(get_db)):
    try:
        item = analyze_pull_request(
            db,
            integration_id=payload.integration_id,
            repository=payload.repository,
            number=payload.number,
            application_id=payload.application_id,
        )
        return _analysis_read(db, item)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError:  # e.g. GitHub rate limit: its own message says what happened and when it resets
        db.rollback()
        raise
    except httpx.HTTPStatusError as exc:
        db.rollback()
        up = upstream_message(exc, "The source-control provider")  # the provider is named from the URL when known
        raise HTTPException(status_code=up.status_code, detail=f"{up} (while loading the PR/MR)") from exc
    except httpx.HTTPError as exc:
        db.rollback()
        request = getattr(exc, "request", None)
        failed_url = str(request.url) if request is not None else "URL unavailable"
        raise HTTPException(
            status_code=502,
            detail=f"Could not retrieve PR/MR from {failed_url}: {exc!r}",
        ) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("PR analysis request failed (%s)", type(exc).__name__)
        raise  # the error handler reports the real cause with an error id instead of guessing that the model failed

@router.get("", response_model=list[ChangeAnalysisRead])
def list_change_analyses(limit: int = 50, application_id: str | None = None, db: Session = Depends(get_db)):
    safe_limit = max(1, min(limit, 100))
    stmt = select(ChangeIntelligenceAnalysis)
    if application_id:
        from app.models.application import ChangeRecord
        stmt = stmt.join(ChangeRecord, ChangeRecord.id == ChangeIntelligenceAnalysis.change_record_id).where(ChangeRecord.application_id == application_id)
    rows = db.scalars(stmt.order_by(ChangeIntelligenceAnalysis.created_at.desc())).all()
    # Older installations may already contain repeated analyses for one PR.
    # Return only the most recent result for each provider/repository/number.
    latest_by_pr = {}
    for row in rows:
        key = (row.provider, row.repository, row.external_number)
        latest_by_pr.setdefault(key, row)
        if len(latest_by_pr) >= safe_limit:
            break
    return [_analysis_read(db, row) for row in latest_by_pr.values()]


@router.get("/{analysis_id}", response_model=ChangeAnalysisRead)
def get_change_analysis(analysis_id: str, db: Session = Depends(get_db)):
    item = db.get(ChangeIntelligenceAnalysis, analysis_id)
    if not item:
        raise HTTPException(status_code=404, detail="Change analysis not found")
    return _analysis_read(db, item)
