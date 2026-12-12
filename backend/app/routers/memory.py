from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import MemoryItem, Student, StudentKpState
from app.deps import get_db
from app.harness import memory
from app.harness import subjects as subject_book
from app.kb import store as kb
from app.schemas import MemoryEditIn, MemoryIn, iso_z

router = APIRouter(prefix="/api", tags=["memory"])


def _student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return student


@router.get("/students/{student_id}/memory")
def read_memory(student_id: int, db: Session = Depends(get_db)) -> dict:
    """ "教练对我的了解"：记忆条目，加上每个知识点练到了哪一档。"""
    _student(db, student_id)
    items = [
        {
            "id": item.id,
            "kind": item.kind,
            "text": item.text,
            "kp_ids": item.kp_ids,
            "kp_names": [kb.kp_name(db, kp_id) for kp_id in item.kp_ids],
            "created_at": iso_z(item.created_at),
        }
        for item in memory.visible(db, student_id=student_id)
    ]
    states = []
    for row in db.scalars(
        select(StudentKpState)
        .where(StudentKpState.student_id == student_id)
        .order_by(StudentKpState.last_practised_at.desc())
    ).all():
        # 各科的档位名字不一样：每一行带上是哪一科的。
        subject = subject_book.of_kp(db, row.kp_id)
        states.append(
            {
                "kp_id": row.kp_id,
                "kp_name": kb.kp_name(db, row.kp_id),
                "subject": subject,
                "subject_name": subject_book.name(subject),
                "tier": row.tier,
                "attempts": row.attempts,
                "correct": row.correct,
            }
        )
    return {"items": items, "kp_states": states}


@router.post("/memory", status_code=status.HTTP_201_CREATED)
def add_memory(payload: MemoryIn, db: Session = Depends(get_db)) -> dict:
    """家长补充一条关于孩子的事实或喜好。"""
    _student(db, payload.student_id)
    item = memory.add(
        db,
        student_id=payload.student_id,
        kind=payload.kind,
        text=payload.text,
        kp_ids=payload.kp_ids,
    )
    return {"id": item.id if item else None, "kind": payload.kind, "text": payload.text.strip()}


@router.patch("/memory/{item_id}")
def edit_memory(item_id: int, payload: MemoryEditIn, db: Session = Depends(get_db)) -> dict:
    item = db.get(MemoryItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这条记忆")
    memory.edit(db, item, text=payload.text)
    return {"id": item.id, "text": item.text}


@router.delete("/memory/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def hide_memory(item_id: int, db: Session = Depends(get_db)) -> None:
    """家长觉得这条记错了：收起来，不真删。"""
    item = db.get(MemoryItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这条记忆")
    memory.hide(db, item)
