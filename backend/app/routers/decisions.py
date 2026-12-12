from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.models import DecisionRow
from app.deps import get_db
from app.harness import invoke, store
from app.schemas import iso_z

router = APIRouter(prefix="/api/decisions", tags=["decisions"])

ROLE_LABELS = {
    "教练": "教练",
    "录入员": "录入员",
    "标注员": "标注员",
    "出题员": "出题员",
    "验题员": "验题员",
    "批改员": "批改员",
    "记忆管理员": "记忆管理员",
    "核对员": "核对员",
}
STATUS_LABELS = {
    invoke.ACCEPTED: "采纳",
    invoke.REWRITTEN: "被改写",
    invoke.FALLBACK: "用了兜底",
    invoke.FAILED: "失败",
    invoke.RUNNING: "未结",
}


def _row(row: DecisionRow) -> dict:
    return {
        "id": row.id,
        "ts": iso_z(row.ts),
        "student_id": row.student_id,
        "session_id": row.session_id,
        "role": row.role,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "purpose": row.purpose,
        "proposal": row.proposal,
        "final": row.final,
        "changes": row.changes,
        "error": row.error,
        "attempts": row.attempts,
        "latency_ms": row.latency_ms,
    }


@router.get("")
def list_decisions(
    db: Session = Depends(get_db),
    student_id: int | None = Query(default=None, gt=0),
    role: str = Query(default="", max_length=20),
    status: str = Query(default="", max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    """决策日志：模型提议了什么，把关后用了什么，改了哪里。拦截记录从这里筛。"""
    rows, total = store.list_decisions(
        db,
        student_id=student_id,
        role=role or None,
        status=status or None,
        limit=limit,
        offset=offset,
    )
    return {
        "rows": [_row(row) for row in rows],
        "total": total,
        "roles": ROLE_LABELS,
        "statuses": STATUS_LABELS,
    }
