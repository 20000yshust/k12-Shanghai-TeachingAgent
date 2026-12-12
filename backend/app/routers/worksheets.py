from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.db.models import Student
from app.deps import get_container, get_db
from app.harness import qtypes, worksheets
from app.harness import subjects as subject_book
from app.schemas import WorksheetIn

router = APIRouter(prefix="/api", tags=["worksheets"])


def _student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=404, detail="没有这个学生档案")
    return student


@router.get("/students/{student_id}/weak")
def weak(
    student_id: int, subject: str = Query(default="math"), db: Session = Depends(get_db)
) -> list[dict]:
    """这一科的薄弱点，最该先练的在前。只按记录说。"""
    return worksheets.weak_points(db, _student(db, student_id), subject)


@router.get("/students/{student_id}/qtypes")
def question_types(
    student_id: int, subject: str = Query(default="math"), db: Session = Depends(get_db)
) -> dict:
    """这一科、这个学段能勾的题型（预备班到初三是中考的，高一以上是高考的），照卷面上的先后排。"""
    return worksheets.types_of(_student(db, student_id), subject)


def _start(request: Request, db: Session, sheet) -> dict:
    """后台开始出题，把这张卷子现在的样子给界面。"""
    container = get_container(request)
    answer = worksheets.view(db, sheet)
    container.get_maker().start(container.get_engine().runtime, sheet.id)
    return answer


@router.get("/worksheets")
def listing(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="")
) -> list[dict]:
    """一个孩子的练习卷，新开的在前。说了 subject 就只看那一科的。"""
    _student(db, student_id)
    sheets = worksheets.sheet_ids_of(db, student_id)
    return [
        worksheets.view(db, sheet) for sheet in sheets if not subject or sheet.subject == subject
    ]


@router.post("/worksheets", status_code=202)
async def create(payload: WorksheetIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """家长开一张练习卷。题目后台出，拿着编号来问进度。"""
    student = _student(db, payload.student_id)
    subject = payload.subject or subject_book.of_student(db, student)[0]
    try:
        sheet = worksheets.create(
            db,
            student,
            subject=subject,
            kp_ids=payload.kp_ids,
            per_kp=payload.per_kp,
            tier_mode=payload.tier_mode,
            qtype_counts=payload.qtypes,
        )
    except (worksheets.SheetError, qtypes.QTypeError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return _start(request, db, sheet)


@router.get("/worksheets/{sheet_id}")
def read(
    sheet_id: int, db: Session = Depends(get_db), student_id: int | None = Query(default=None)
) -> dict:
    sheet = worksheets.get(db, sheet_id, student_id=student_id)
    if sheet is None:
        raise HTTPException(status_code=404, detail="没有这张练习卷")
    return worksheets.view(db, sheet)


@router.post("/worksheets/{sheet_id}/resume", status_code=202)
async def resume(sheet_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """接着出：没出出来的、还没轮到的重新排队。"""
    sheet = worksheets.get(db, sheet_id)
    if sheet is None:
        raise HTTPException(status_code=404, detail="没有这张练习卷")
    if not worksheets.resume(db, sheet):
        raise HTTPException(status_code=409, detail="这张练习卷正在出，或者已经出好了")
    return _start(request, db, sheet)


@router.delete("/worksheets/{sheet_id}", status_code=204)
async def drop(sheet_id: int, request: Request, db: Session = Depends(get_db)) -> None:
    sheet = worksheets.get(db, sheet_id)
    if sheet is None:
        raise HTTPException(status_code=404, detail="没有这张练习卷")
    worksheets.remove(db, sheet)
    # 起后台任务要在事件循环里：这几个接口是 async 的。
    await get_container(request).get_maker().cancel(sheet_id)
