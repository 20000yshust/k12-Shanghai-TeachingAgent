"""补漏诊断：学校讲过、可练习里一次没做过、卷子上也没考过的知识点，每个做一道题，看看掌握得怎么样。

诊断里每道题交一次就定：不给提示、不改、不追问。稳不稳由代码按这一道题来定，报告不问模型。
出题、验题、批改和练习是同一套流程；不一样的只有这里的规矩和收尾时写的报告。
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy.orm import Session

from app import dates
from app.db.models import (
    Diagnosis,
    DiagnosisKind,
    ItemStatus,
    PracticeSession,
    Report,
    ReportKind,
    Student,
)
from app.harness import reports
from app.harness.store import items_of
from app.harness.student_model import CLEAN_WIN
from app.kb import store as kb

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
                    f"{kb.kp_name(db, row['kp_id'])}：{reports.STATUS_WORDS[row['status']]}。"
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
