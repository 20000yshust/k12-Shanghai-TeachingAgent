# 作者: Niles Yang，商用必究
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app import dates
from app.container import get_container, get_db
from app.db.models import Student, WeeklyPlan
from app.harness import planning, weekly
from app.schemas import WeekAdjustIn, WeekConfirmIn, WeekTalkIn

router = APIRouter(prefix="/api/weeks", tags=["weeks"])


def _student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return student


def _row(db: Session, row_id: int, student_id: int) -> WeeklyPlan:
    row = db.get(WeeklyPlan, row_id)
    if row is None or row.student_id != student_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这一周的计划")
    return row


@router.get("")
async def read(
    request: Request,
    db: Session = Depends(get_db),
    student_id: int = Query(gt=0),
    week_start: date | None = Query(default=None),
) -> dict:
    """一周的计划：七天各排了什么、是草案还是家长定了、商量过什么、周报出来没有。

    不说是哪一周就是这一周：还没有草案就先排一份。往前的周只看，不新建；
    那一周过完了、周报还没写，就放后台去写。
    """
    student = _student(db, student_id)
    this_monday = dates.week_start(dates.today())
    if week_start is None or week_start >= this_monday:
        row = planning.ensure_week(db, student, week_start or this_monday)
    else:
        row = planning.weekly_of(db, student_id, week_start)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="那一周没有计划")
        if weekly.pending_close(db, student_id, week_start):
            engine = get_container(request).get_engine()
            engine.launch(weekly.close_week(engine.runtime, student_id, week_start))
    return planning.week_view(db, student, row)


@router.post("/{row_id}/talk")
async def talk(
    row_id: int, payload: WeekTalkIn, request: Request, db: Session = Depends(get_db)
) -> dict:
    """学生对教练说一句话，商量这一周怎么练。当场回话：要等模型一两秒。"""
    row = db.get(WeeklyPlan, row_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这一周的计划")
    student = _student(db, row.student_id)
    engine = get_container(request).get_engine()
    async with weekly.lock_for(row_id):
        try:
            result = await weekly.discuss(engine.runtime, db, row, payload.text.strip())
        except weekly.WeekError as error:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    db.refresh(row)
    return {**planning.week_view(db, student, row), "reply": result}


@router.post("/{row_id}/adjust")
def adjust(
    row_id: int, payload: WeekAdjustIn, db: Session = Depends(get_db), student_id: int = Query(gt=0)
) -> dict:
    """家长直接改几处：挪一天、去掉一项、加一项练习。不经教练，规则相同。"""
    student = _student(db, student_id)
    row = _row(db, row_id, student_id)
    try:
        weekly.adjust(db, row, [change.model_dump() for change in payload.changes])
    except weekly.WeekError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return planning.week_view(db, student, row)


@router.post("/{row_id}/confirm")
def confirm(
    row_id: int,
    db: Session = Depends(get_db),
    student_id: int = Query(gt=0),
    payload: WeekConfirmIn | None = None,
) -> dict:
    """定了这一周的计划。从这天起，每日计划照它排。家长定，或者初中起学生自己定
    （payload.by）。可以带一句话说明。"""
    student = _student(db, student_id)
    row = _row(db, row_id, student_id)
    try:
        weekly.confirm(
            db,
            row,
            note=payload.note if payload else "",
            by=payload.by if payload else "parent",
        )
    except weekly.WeekError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return planning.week_view(db, student, row)


@router.post("/{row_id}/reopen")
def reopen(row_id: int, db: Session = Depends(get_db), student_id: int = Query(gt=0)) -> dict:
    """家长改主意了：定过的计划放回草案。"""
    student = _student(db, student_id)
    row = _row(db, row_id, student_id)
    try:
        weekly.reopen(db, row)
    except weekly.WeekError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return planning.week_view(db, student, row)
