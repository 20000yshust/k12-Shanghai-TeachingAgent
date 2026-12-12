"""报告：起点报告、考后复盘、周报、月报。数字由代码算，结论由模型写、过关卡。

这里只管把一份报告变成界面看得懂的样子。
怎么写出来，见 papers（起点报告、考后复盘）和 planning（周报、月报）。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PaperItem, PracticeSession, Report
from app.kb import store as kb

KIND_WORDS = {
    "baseline": "起点报告",
    "exam": "考后复盘",
    "weekly": "周报",
    "monthly": "月报",
    "gap": "补漏诊断",
    "bridge": "学年衔接",
}
STATUS_WORDS = {"mastered": "稳", "shaky": "不稳", "missing": "不会"}


def report_of(db: Session, report_id: int, *, student_id: int | None = None) -> Report | None:
    report = db.get(Report, report_id)
    if report is None or (student_id is not None and report.student_id != student_id):
        return None
    return report


def reports_of(db: Session, student_id: int) -> list[Report]:
    return list(
        db.scalars(
            select(Report).where(Report.student_id == student_id).order_by(Report.id.desc())
        ).all()
    )


def view(db: Session, report: Report) -> dict:
    """一份报告。每条结论带着证据：卷子上的原题，或者那几次练习。界面上都能点回去。

    证据只认这个学生自己的记录：别人的题、别人的练习，在这里等于不存在。
    """
    conclusions = []
    for conclusion in report.conclusions or []:
        proof = []
        for evidence in conclusion.get("evidence") or []:
            entry = dict(evidence)
            if evidence.get("kind") == "paper_item":
                item = db.get(PaperItem, evidence.get("id") or 0)
                if item is not None and item.student_id == report.student_id:
                    entry["paper_id"] = item.paper_id
                    entry["url"] = (
                        f"/api/files/{item.answer_artifact_id}" if item.answer_artifact_id else ""
                    )
                    entry["path"] = f"/papers/{item.paper_id}?item={item.id}"
            elif evidence.get("kind") == "session":
                practice = db.get(PracticeSession, evidence.get("id") or 0)
                if practice is not None and practice.student_id == report.student_id:
                    entry["path"] = f"/practice/{practice.id}"
            proof.append(entry)
        conclusions.append(
            {
                **{name: value for name, value in conclusion.items() if name != "evidence"},
                "kp_name": kb.kp_name(db, conclusion["kp_id"]) if conclusion.get("kp_id") else "",
                "status_word": STATUS_WORDS.get(conclusion.get("status", ""), ""),
                "evidence": proof,
            }
        )
    return {
        "id": report.id,
        "student_id": report.student_id,
        "subject": report.subject,
        "kind": report.kind,
        "kind_word": KIND_WORDS.get(report.kind, report.kind),
        "title": report.title,
        "period_start": report.period_start,
        "period_end": report.period_end,
        "numbers": report.numbers or {},
        "conclusions": conclusions,
        "narrative": report.narrative,
        "source_id": report.source_id,
        "created_at": report.created_at,
    }
