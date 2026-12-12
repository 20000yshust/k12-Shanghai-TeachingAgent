from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app import dates
from app.container import Container
from app.db.models import Recommendation, Student
from app.deps import get_container, get_db
from app.harness import extensions, recommend
from app.schemas import NoteIn, PickIn

router = APIRouter(prefix="/api", tags=["recommendations"])


def _row(db: Session, row_id: int) -> Recommendation:
    row = db.get(Recommendation, row_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这一周的推荐")
    return row


@router.get("/students/{student_id}/recommendations")
async def of_week(student_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """这一周的课外推荐。还没有的，放后台去挑，下一次来读就有了；库里没有可推荐的就直说。"""
    student = db.get(Student, student_id)
    if student is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    monday = dates.week_start(dates.today())
    if recommend.week_row(db, student_id, monday) is None and not recommend.in_flight(
        student_id, monday
    ):
        if recommend.week_candidates(db, student):
            container: Container = get_container(request)
            engine = container.get_engine()

            async def pick_week() -> None:
                with container.db.session() as session:
                    await recommend.ensure_week(
                        engine.runtime, session, student_id=student_id, week_start=monday
                    )

            if container.inline_actions:
                await pick_week()
            else:
                engine.launch(pick_week())
        else:
            return {"week_start": monday.isoformat(), "current": None, "empty_library": True}
    return {
        "week_start": monday.isoformat(),
        "current": recommend.week_view(db, student_id, monday),
        "empty_library": False,
    }


@router.post("/recommendations/{row_id}/open")
def open_item(row_id: int, payload: PickIn, db: Session = Depends(get_db)) -> dict:
    """孩子点开一条：给出链接，记一笔。"""
    try:
        return {"url": recommend.open_item(db, _row(db, row_id), payload.index)}
    except extensions.ExtensionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@router.post("/recommendations/{row_id}/dismiss")
def give_up(row_id: int, payload: NoteIn | None, db: Session = Depends(get_db)) -> dict:
    """不感兴趣。记一笔，以后挑的时候参考。"""
    row = _row(db, row_id)
    recommend.dismiss(db, row, note=payload.note if payload else "")
    return recommend.week_view(db, row.student_id, dates.parse(row.week_start)) or {}
