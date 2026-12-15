# 作者: Niles Yang，商用必究
"""报告：起点报告、考后复盘、周报、月报。数字由代码算，结论由模型写、过关卡。

这里管两件事：把一份报告变成界面看得懂的样子；写补漏诊断的报告（不问模型）。
起点报告、考后复盘和周报、月报怎么写出来，见 papers 和 planning。
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dates
from app.db.models import (
    Diagnosis,
    DiagnosisKind,
    ItemStatus,
    Paper,
    PaperItem,
    PracticeSession,
    Report,
    ReportKind,
    Student,
)
from app.harness import exams
from app.harness.store import items_of
from app.harness.student_model import CLEAN_WIN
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


def view(db: Session, report: Report, *, full: bool = True) -> dict:
    """一份报告。每条结论带着证据：卷子上的原题，或者那几次练习。界面上都能点回去。

    证据只认这个学生自己的记录：别人的题、别人的练习，在这里等于不存在。
    full 是打开一份报告看的时候：起点报告、考后复盘多带一份卷子的样子和上一张的对比（见 exams）。
    列表里只看概要，不算这些。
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
    exam = None
    if full and report.kind in (ReportKind.BASELINE, ReportKind.EXAM) and report.source_id:
        paper = db.get(Paper, report.source_id)
        if paper is not None and paper.student_id == report.student_id:
            exam = exams.analysis(db, paper)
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
        # 这张卷子按难度档、按章考得怎么样，和同一科上一张比怎么样；不是卷子的报告就是 None。
        "exam": exam,
        "created_at": report.created_at,
    }


# ---------- 补漏诊断 ----------
# 补漏诊断：学校讲过、可练习里一次没做过、卷子上也没考过的知识点，每个做一道题，看看掌握得怎么样。
# 诊断里每道题交一次就定：不给提示、不改、不追问。稳不稳由代码按这一道题来定，报告不问模型。
# 出题、验题、批改和练习是同一套流程；不一样的只有这里的规矩和收尾时写的报告。
# 每种结论对应的那道题是什么情况。
DONE_WORDS = {"mastered": "自己做对了", "shaky": "做对了一部分", "missing": "没做出来"}
# 结论里最多点名几个先补的。
FOCUS_LIMIT = 3


def judged(practice_items: list) -> list[dict]:
    """每道题的结论：这个知识点稳、不稳，还是不会。

    独立做对是稳；没全对，可有几步是对的，是不稳；一步都没对、或者没交，是不会。
    """
    rows = []
    for item in practice_items:
        if item.status == ItemStatus.VOID or not item.kp_ids:
            continue
        grading = item.grading or {}
        result = grading.get("result") or {}
        correct = bool(result.get("final_correct"))
        steps = result.get("steps") or []
        if correct and grading.get("score", 0) >= CLEAN_WIN:
            status = "mastered"
        elif correct or any(step.get("is_correct") for step in steps):
            status = "shaky"
        else:
            status = "missing"
        rows.append({"item": item, "kp_id": item.kp_ids[0], "status": status})
    return rows


def build(db: Session, student: Student, practice: PracticeSession) -> Report | None:
    """一次补漏诊断的报告：测了哪几个知识点，各是稳、不稳还是不会。每一条指回这次诊断。

    同时记下诊断员这一轮的判断（这里是代码下的），以后回头看知道当时的依据。
    """
    rows = judged(items_of(db, practice))
    if not rows:
        return None
    counts = Counter(row["status"] for row in rows)
    # 不会的排在不稳的前面。
    weak = sorted(rows, key=lambda row: row["status"] != "missing")
    focus = [row["kp_id"] for row in weak if row["status"] != "mastered"][:FOCUS_LIMIT]
    db.add(
        Diagnosis(
            student_id=student.id,
            kind=DiagnosisKind.GAP,
            session_id=practice.id,
            findings=[
                {
                    "kp_id": row["kp_id"],
                    "status": row["status"],
                    "evidence": f"补漏诊断第 {row['item'].position} 题（第 {row['item'].tier} 档）"
                    f"{DONE_WORDS[row['status']]}",
                }
                for row in rows
            ],
            focus=focus,
        )
    )
    conclusions = []
    for row in rows:
        item = row["item"]
        conclusions.append(
            {
                "text": (
                    f"{kb.kp_name(db, row['kp_id'])}：{STATUS_WORDS[row['status']]}。"
                    f"第 {item.position} 题（第 {item.tier} 档）{DONE_WORDS[row['status']]}"
                ),
                "kp_id": row["kp_id"],
                "status": row["status"],
                "focus": row["kp_id"] in focus,
                "evidence": [
                    {
                        "kind": "session",
                        "id": practice.id,
                        "label": f"补漏诊断第 {item.position} 题",
                    }
                ],
            }
        )
    tiers = sorted({row["item"].tier for row in rows})
    tier_text = "、".join(f"第 {tier} 档" for tier in tiers)
    narrative = (
        f"这次补漏诊断测了 {len(rows)} 个学过、可还没练过的知识点，每个做一道题（{tier_text}）："
        f"稳 {counts['mastered']} 个，不稳 {counts['shaky']} 个，不会 {counts['missing']} 个。"
    )
    if focus:
        narrative += f"先补：{'、'.join(kb.kp_name(db, kp_id) for kp_id in focus)}。"
    else:
        narrative += "都稳，不用补。"
    today = dates.today().isoformat()
    return Report(
        student_id=student.id,
        subject=practice.subject,
        kind=ReportKind.GAP,
        title="补漏诊断",
        period_start=today,
        period_end=today,
        numbers={
            "items": len(rows),
            "mastered": counts["mastered"],
            "shaky": counts["shaky"],
            "missing": counts["missing"],
        },
        conclusions=conclusions,
        narrative=narrative,
    )
