from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db.models import Student
from app.deps import get_db
from app.harness import onboarding, progress
from app.schemas import ProgressIn, StudentRead

router = APIRouter(prefix="/api/students/{student_id}", tags=["onboarding"])


def _get_student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return student


@router.get("/onboarding")
def view(
    student_id: int, db: Session = Depends(get_db), subject: str = Query(default="", max_length=20)
) -> dict:
    """初始化做到哪一步了。一科一份：不说学科就是孩子学的第一科。"""
    try:
        return onboarding.view(db, _get_student(db, student_id), subject=subject)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error


@router.put("/progress")
def set_progress(student_id: int, payload: ProgressIn, db: Session = Depends(get_db)) -> dict:
    """家长说学校讲到哪了：本年级哪几章学过了、哪一章正在学。"""
    student = _get_student(db, student_id)
    try:
        progress.set_progress(
            db, student, subject=payload.subject, states=payload.chapters, note=payload.note
        )
    except progress.ProgressError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    return onboarding.view(db, student, subject=payload.subject)


@router.post("/onboarding/finish")
def finish(student_id: int, db: Session = Depends(get_db)) -> dict:
    """初始化做完了，开始正常用。"""
    student = _get_student(db, student_id)
    onboarding.finish(db, student)
    return {"student": StudentRead.of(student), **onboarding.view(db, student)}
