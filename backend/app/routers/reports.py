from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.deps import get_db
from app.harness import reports
from app.schemas import iso_z

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("")
def list_them(db: Session = Depends(get_db), student_id: int = Query(gt=0)) -> list[dict]:
    """一个孩子的报告，新的在前。列表里只带概要。"""
    rows = []
    for report in reports.reports_of(db, student_id):
        view = reports.view(db, report)
        view["created_at"] = iso_z(report.created_at)
        rows.append(view)
    return rows


@router.get("/{report_id}")
def read(
    report_id: int, db: Session = Depends(get_db), student_id: int | None = Query(default=None)
) -> dict:
    """一份报告。每条结论带着证据，证据指向原题。"""
    report = reports.report_of(db, report_id, student_id=student_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这份报告")
    view = reports.view(db, report)
    view["created_at"] = iso_z(report.created_at)
    return view
