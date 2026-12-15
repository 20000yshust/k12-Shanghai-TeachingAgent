# 作者: Niles Yang，商用必究
"""记录：记忆、错题本、报告。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.container import get_container, get_db
from app.db.models import MemoryItem, Mistake, Student, StudentKpState
from app.harness import memory, mistakes, monthly, reports, student_model
from app.harness import subjects as subject_book
from app.kb import store as kb
from app.packs import load_subject_pack
from app.schemas import MemoryEditIn, MemoryIn, RetireIn, iso_z

# ---------- 记忆 ----------
# 记忆：家长看和补充“教练对我的了解”。

memory_router = APIRouter(prefix="/api", tags=["memory"])


def _get_student(db: Session, student_id: int) -> Student:
    student = db.get(Student, student_id)
    if student is None or student.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return student


def _memory_view(db: Session, item: MemoryItem, *, hidden: bool = False) -> dict:
    """页面上的一条记忆：哪一科的、挂在哪几个知识点上、见过几回、是哪场练习里记下的。"""
    subject = memory.subject_of(db, item)
    view = {
        "id": item.id,
        "kind": item.kind,
        "text": item.text,
        "kp_ids": item.kp_ids,
        "kp_names": [kb.kp_name(db, kp_id) for kp_id in item.kp_ids],
        "subject": subject,
        "subject_name": subject_book.name(subject),
        "created_at": iso_z(item.created_at),
        "evidence_count": item.evidence_count,
        "source_session_id": item.source_session_id,
        "expires_at": iso_z(item.expires_at) if item.expires_at else None,
    }
    if hidden:
        view.update(
            hidden_at=iso_z(item.hidden_at) if item.hidden_at else None,
            hidden_why=item.hidden_why,
            superseded_by=item.superseded_by,
        )
    return view


@memory_router.get("/students/{student_id}/memory")
def read_memory(student_id: int, db: Session = Depends(get_db)) -> dict:
    """“教练对我的了解”：记忆条目、每个知识点练到了哪一档，还有收起来了哪些（能恢复）。"""
    student = _get_student(db, student_id)
    # 有效期到了的先收起来，页面上“已收起”里才是全的。
    memory.expire(db)
    items = [_memory_view(db, item) for item in memory.visible(db, student_id=student_id)]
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
    # 他平时怎么做题：孩子学的每一科各算一份，只列做过练习题的。句子前面的“- ”是给教练看的。
    habits = []
    for subject in subject_book.of_student(db, student):
        counts = student_model.habits_of(
            student_model.solved_items(db, student_id=student_id, subject=subject)
        )
        if counts["count"]:
            habits.append(
                {
                    "subject": subject,
                    "subject_name": subject_book.name(subject),
                    "lines": [line[2:] for line in memory.habit_lines(counts)],
                }
            )
    hidden = [
        _memory_view(db, item, hidden=True) for item in memory.history(db, student_id=student_id)
    ]
    return {"items": items, "kp_states": states, "habits": habits, "hidden": hidden}


@memory_router.post("/memory", status_code=status.HTTP_201_CREATED)
def add_memory(payload: MemoryIn, db: Session = Depends(get_db)) -> dict:
    """家长补充一条关于孩子的事实或喜好。可以说是哪一科的，也可以说个有效期。"""
    _get_student(db, payload.student_id)
    if payload.subject and payload.subject not in subject_book.known():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="没有这一科")
    item = memory.add(
        db,
        student_id=payload.student_id,
        kind=payload.kind,
        text=payload.text,
        kp_ids=payload.kp_ids,
        subject=payload.subject,
        expires_at=memory.term_end(payload.expires),
    )
    return {
        "id": item.id if item else None,
        "kind": payload.kind,
        "text": payload.text.strip(),
        "subject": item.subject if item else "",
    }


@memory_router.patch("/memory/{item_id}")
def edit_memory(item_id: int, payload: MemoryEditIn, db: Session = Depends(get_db)) -> dict:
    """家长改一条记忆：说法，也可以改它是哪一科的、是哪一类、挂在哪几个知识点上。"""
    item = db.get(MemoryItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这条记忆")
    if payload.subject is not None and payload.subject not in [*subject_book.known(), ""]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="没有这一科")
    memory.edit(
        db,
        item,
        text=payload.text,
        subject=payload.subject,
        kind=payload.kind,
        kp_ids=payload.kp_ids,
    )
    return _memory_view(db, item)


@memory_router.delete("/memory/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def hide_memory(item_id: int, db: Session = Depends(get_db)) -> None:
    """家长觉得这条记错了：收起来，不真删。"""
    item = db.get(MemoryItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这条记忆")
    memory.hide(db, item)


@memory_router.post("/memory/{item_id}/restore")
def restore_memory(item_id: int, db: Session = Depends(get_db)) -> dict:
    """恢复一条收起来的：重新带给教练。"""
    item = db.get(MemoryItem, item_id)
    if item is None or item.hidden_at is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有收起来的这条记忆")
    memory.restore(db, item)
    return _memory_view(db, item)


# ---------- 错题本 ----------
# 错题本：在复习、已掌握、已收起的错题；收起和恢复。

mistakes_router = APIRouter(prefix="/api/mistakes", tags=["mistakes"])

STATUSES = ("open", "mastered", "retired")


@mistakes_router.get("")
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


@mistakes_router.post("/{mistake_id}/retire")
def retire(mistake_id: int, payload: RetireIn, db: Session = Depends(get_db)) -> dict:
    """家长把一道错题收起来：不值得再复习了（比如读错了、还没学到）。记录留着，能恢复。"""
    mistake = db.get(Mistake, mistake_id)
    if mistake is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这道错题")
    mistakes.retire(db, mistake, note=payload.reason)
    db.commit()
    return mistakes.entry(db, mistake, load_subject_pack(mistake.subject))


@mistakes_router.post("/{mistake_id}/restore")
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


# ---------- 报告 ----------
# 报告：一个孩子的报告，列表里只带概要；一份报告带着证据。

reports_router = APIRouter(prefix="/api/reports", tags=["reports"])


@reports_router.get("")
async def list_them(
    request: Request, db: Session = Depends(get_db), student_id: int = Query(gt=0)
) -> list[dict]:
    """一个孩子的报告，新的在前。列表里只带概要。

    刚过完的月、信还没写的，放后台去写；刷新一下就看得到（见 monthly.close_month）。
    """
    rows = []
    for report in reports.reports_of(db, student_id):
        view = reports.view(db, report, full=False)
        view["created_at"] = iso_z(report.created_at)
        rows.append(view)
    pending = monthly.pending_months(db, student_id)
    if pending:
        engine = get_container(request).get_engine()
        for owner, start in pending:
            engine.launch(monthly.close_month(engine.runtime, owner, start))
    return rows


@reports_router.get("/{report_id}")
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


# 按应用里挂载的先后排。三个中间隔着别的模块，main.py 里一个个点名，不整段接。
ROUTERS = (mistakes_router, reports_router, memory_router)
