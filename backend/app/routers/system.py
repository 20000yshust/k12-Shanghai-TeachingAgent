from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import APP_VERSION
from app.db.migrations import current_version
from app.db.models import Student
from app.deps import get_container, get_db
from app.schemas import HealthOut

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health", response_model=HealthOut)
def health(request: Request, db: Session = Depends(get_db)) -> HealthOut:
    container = get_container(request)
    resolved = container.resolve_llm()
    students = (
        db.scalar(select(func.count()).select_from(Student).where(Student.archived_at.is_(None)))
        or 0
    )
    return HealthOut(
        status="ok",
        version=APP_VERSION,
        active_provider=resolved.provider_name,
        is_mock=resolved.provider_name == "mock",
        data_dir=str(container.settings.data_dir),
        database=container.db.engine.url.database or "",
        schema_version=current_version(container.db.engine),
        students=students,
    )
