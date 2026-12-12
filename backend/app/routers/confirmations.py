from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.db.models import Confirmation
from app.deps import get_container, get_db
from app.harness.sessions import EngineError
from app.harness.store import get_confirmation, list_confirmations
from app.routers.support import perform
from app.schemas import ResolveIn, iso_z

router = APIRouter(prefix="/api/confirmations", tags=["confirmations"])


def _row(confirmation: Confirmation) -> dict:
    return {
        "id": confirmation.id,
        "student_id": confirmation.student_id,
        "session_id": confirmation.session_id,
        "kind": confirmation.kind,
        "status": confirmation.status,
        "payload": confirmation.payload or {},
        "resolution": confirmation.resolution,
        "created_at": iso_z(confirmation.created_at),
    }


@router.get("")
def list_them(
    db: Session = Depends(get_db),
    student_id: int | None = Query(default=None, gt=0),
    status_filter: str | None = Query(default=None, alias="status"),
) -> list[dict]:
    """确认事项。家长页看全部，练习页只看自己的。"""
    return [
        _row(item) for item in list_confirmations(db, student_id=student_id, status=status_filter)
    ]


@router.post("/{confirmation_id}", status_code=status.HTTP_202_ACCEPTED)
async def resolve(confirmation_id: int, payload: ResolveIn, request: Request) -> dict:
    """处理一张确认卡：看过了、改过了，或者说读错了。流程从停下的地方接着跑。"""
    container = get_container(request)
    with container.db.session() as db:
        confirmation = get_confirmation(db, confirmation_id)
        if confirmation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这张确认卡")
        if confirmation.status != "pending":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="这张确认卡已经处理过了"
            )
        session_id, paper_id = confirmation.session_id, confirmation.paper_id
    engine = container.get_engine()
    try:
        if paper_id is not None and session_id is None:
            # 卷子的确认卡：家长交回核对过的每一道题，流程走卷子的。
            return await perform(
                container,
                paper_id,
                "confirm",
                lambda: engine.confirm_paper(
                    paper_id,
                    confirmation_id,
                    status=payload.status,
                    items=payload.items,
                    title=payload.title,
                    total_score=payload.total_score,
                    score=payload.score,
                    exam_date=payload.exam_date,
                ),
                check=engine.check_paper,
                view=engine.paper_view,
            )
        if session_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="这张确认卡不属于任何一次练习"
            )
        return await perform(
            container,
            session_id,
            "confirm",
            lambda: engine.confirm(
                session_id,
                confirmation_id,
                status=payload.status,
                lines=payload.lines,
                stem=payload.stem,
                figure_note=payload.figure_note,
            ),
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
