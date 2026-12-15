# 作者: Niles Yang，商用必究
"""模拟考试的接口：开一场、看卷子、不要了。题目在后台出，这里只管发起和查看。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.container import get_container, get_db
from app.db.models import Student
from app.harness import mocks
from app.schemas import MockIn

mocks_router = APIRouter(prefix="/api/mocks", tags=["mocks"])


def _student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=404, detail="没有这个学生档案")
    return student


def _exam(db: Session, exam_id: int) -> mocks.MockExam:
    exam = mocks.get(db, exam_id)
    if exam is None:
        raise HTTPException(status_code=404, detail="没有这场模拟考试")
    return exam


@mocks_router.get("/form")
def form(
    student_id: int,
    db: Session = Depends(get_db),
    subject: str = Query(default="math", max_length=20),
) -> dict:
    """开一场之前给家长看的：卷子长什么样、能考哪些章、大概多久多少钱。"""
    return mocks.form(db, _student(db, student_id), subject)


@mocks_router.get("")
def listing(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="", max_length=20)
) -> list[dict]:
    """一个孩子的模拟考试，新开的在前。"""
    return mocks.of_student(db, _student(db, student_id).id, subject=subject)


@mocks_router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create(payload: MockIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """开一场模拟考试。题目后台出，拿着编号来问进度。"""
    student = _student(db, payload.student_id)
    try:
        exam = mocks.create(
            db,
            student,
            subject=payload.subject,
            chapters=payload.chapters,
            stretch=payload.stretch,
            predict=payload.predict,
        )
    except mocks.MockError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    container = get_container(request)
    # 题目后台出，和练习卷一条线。
    container.get_maker().start(container.get_engine().runtime, exam.worksheet_id)
    return mocks.view(db, exam)


@mocks_router.get("/{exam_id}")
def read(exam_id: int, db: Session = Depends(get_db)) -> dict:
    """一场模拟考试现在的样子：卷子出好没有、每一道是什么。"""
    return mocks.view(db, _exam(db, exam_id))


@mocks_router.delete("/{exam_id}", status_code=status.HTTP_204_NO_CONTENT)
async def drop(exam_id: int, request: Request, db: Session = Depends(get_db)) -> None:
    exam = _exam(db, exam_id)
    # 先取消后台生成，再删数据库记录，避免任务回写孤儿数据。
    await get_container(request).get_maker().cancel(exam.worksheet_id)
    mocks.remove(db, exam)
