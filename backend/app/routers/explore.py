from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.models import ExploreTopic, Student
from app.deps import get_db
from app.harness import explore, extensions
from app.schemas import PickIn

router = APIRouter(prefix="/api", tags=["explore"])


@router.get("/students/{student_id}/explore")
def topics(student_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """这个孩子探索过的话题，挂在知识地图上用。"""
    if db.get(Student, student_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return explore.topics(db, student_id)


@router.post("/explore/{topic_id}/open")
def open_pick(topic_id: int, payload: PickIn, db: Session = Depends(get_db)) -> dict:
    """孩子点开一条推荐的材料：给出链接。链接只能出自家长的白名单。"""
    if db.get(ExploreTopic, topic_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个话题")
    try:
        return {"url": explore.open_pick(db, topic_id, payload.index)}
    except extensions.ExtensionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
