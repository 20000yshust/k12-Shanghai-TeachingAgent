from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db.models import Mistake, Student
from app.deps import get_db
from app.harness import mistakes
from app.packs import load_subject_pack
from app.schemas import RetireIn

router = APIRouter(prefix="/api/mistakes", tags=["mistakes"])

STATUSES = ("open", "mastered", "retired")


def _get_student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return student


@router.get("")
def book(
    db: Session = Depends(get_db),
    student_id: int = Query(gt=0),
    wanted: str = Query(default="open", alias="status"),
    subject: str = Query(default="", max_length=20),
) -> dict:
    """错题本：某个状态下的错题（默认在复习的），加上几个数和接下来哪几天有复习。
    说了 subject 就只看这一科的。"""
    _get_student(db, student_id)
    if wanted not in STATUSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="状态只能是在复习、已掌握或已收起",
        )
    return {
        "status": wanted,
        # 错题本是按科分开看的：几个数、接下来哪几天有复习，也只说这一科。
        "counts": mistakes.counts(db, student_id, subject=subject),
        "upcoming": mistakes.upcoming(db, student_id, subject=subject or None),
        "rows": [
            mistakes.entry(db, mistake, load_subject_pack(mistake.subject))
            for mistake in mistakes.of_status(db, student_id, wanted, subject=subject)
        ],
    }


@router.post("/{mistake_id}/retire")
def retire(mistake_id: int, payload: RetireIn, db: Session = Depends(get_db)) -> dict:
    """家长把一道错题收起来：不值得再复习了（比如读错了、还没学到）。记录留着，能恢复。"""
    mistake = db.get(Mistake, mistake_id)
    if mistake is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这道错题")
    mistakes.retire(db, mistake, note=payload.reason)
    db.commit()
    return mistakes.entry(db, mistake, load_subject_pack(mistake.subject))


@router.post("/{mistake_id}/restore")
def restore(mistake_id: int, db: Session = Depends(get_db)) -> dict:
    """收起的错题放回复习：从下一次接着排。"""
    mistake = db.get(Mistake, mistake_id)
    if mistake is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这道错题")
    if mistake.status != "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="这道错题没有被收起，不用恢复"
        )
    mistakes.restore(db, mistake)
    db.commit()
    return mistakes.entry(db, mistake, load_subject_pack(mistake.subject))
