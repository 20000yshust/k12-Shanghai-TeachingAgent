from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.deps import get_db
from app.harness import parent

router = APIRouter(prefix="/api/parent", tags=["parent"])


@router.get("")
def overview(db: Session = Depends(get_db), day: date | None = Query(default=None)) -> dict:
    """家长总览：每个孩子今天用了多久、这一周练了多少、有什么在等着家长。不说是哪一天就是今天。"""
    return parent.overview(db, day=day)
