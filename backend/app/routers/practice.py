# 作者: Niles Yang，商用必究
"""练习相关：会话、解题辅导、确认事项、决策日志。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.container import Container, get_container, get_db
from app.db.models import Confirmation, DecisionRow, SessionItem
from app.harness import drawing, invoke, store
from app.harness.sessions import EngineError
from app.harness.store import get_confirmation, list_confirmations
from app.schemas import (
    ActionIn,
    FeedbackIn,
    HelpReadIn,
    HelpStartIn,
    PresenceIn,
    ResolveIn,
    StartIn,
    iso_z,
)

# ---------- 路由共用的一件事 ----------
# 先当场看动作能不能做，能做再交给引擎。


async def perform(
    container: Container,
    target_id: int,
    action: str,
    work: Callable[[], Coroutine[Any, Any, None]],
    *,
    check: Callable[[int, str], None] | None = None,
    view: Callable[[int], dict] | None = None,
) -> dict:
    """做不成的当场回 409 和一句人话；做得成的放到后台跑，马上返回当前状态。

    练习的动作用引擎的 check 和 view；卷子的动作把它们换成 check_paper 和 paper_view。
    测试把 container.inline_actions 打开，动作就原地跑完再回话。
    """
    engine = container.get_engine()
    check = check or engine.check
    view = view or engine.view
    try:
        check(target_id, action)
        if container.inline_actions:
            await work()
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    if not container.inline_actions:
        engine.launch(work())
        await asyncio.sleep(0)  # 让后台动作先跑到第一次等模型，状态里才看得到它在忙
    return view(target_id)


# ---------- 练习会话 ----------
# 练习会话：开始一次练习、练习里的每个动作、结束、接着练、练完的评价。

sessions_router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def _engine(container: Container):
    return container.get_engine()


@sessions_router.post("", status_code=status.HTTP_202_ACCEPTED, name="start")
async def start_practice(payload: StartIn, request: Request) -> dict:
    """开始一次练习。题目在后台准备，界面轮询状态。"""
    container = get_container(request)
    engine = _engine(container)
    try:
        # 上回没点结束就走了：先收尾，新的一次按收尾之后的档位起步。
        await engine.close_open(payload.student_id)
        practice_id = engine.begin(
            student_id=payload.student_id,
            kp_id=payload.kp_id,
            kp_ids=payload.kp_ids,
            artifact_id=payload.artifact_id,
            text=payload.text,
            review=payload.review,
            diagnose=payload.diagnose,
            paper_id=payload.paper_id,
            exploring=payload.explore,
            subject=payload.subject,
            mix=payload.mix,
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return await perform(container, practice_id, "prepare", lambda: engine.prepare(practice_id))


@sessions_router.get("")
def history(request: Request, student_id: int = Query(gt=0)) -> list[dict]:
    """一个孩子练过的每一次，新的在前。"""
    return _engine(get_container(request)).history(student_id)


@sessions_router.get("/{practice_id}", name="read")
def read_practice(practice_id: int, request: Request) -> dict:
    """一次练习现在的全貌。参考解答在学生点"看解答"之前不发出去。"""
    try:
        return _engine(get_container(request)).view(practice_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@sessions_router.post("/{practice_id}/presence")
def presence(practice_id: int, payload: PresenceIn, request: Request) -> dict:
    """练习页报一声“孩子还在看”。界面开着、人在的时候隔几秒报一次；切到后台、离开练习页、
    或者十分钟没有操作，报一声“走了”。

    有效作答时长靠它算：只在报“还在”的那几段里计时，走开的、过夜的不算（见 harness/active.py）。
    回的是练习现在的状态，界面拿它顶替平时的取状态。
    """
    try:
        return _engine(get_container(request)).present(practice_id, active=payload.active)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@sessions_router.post("/{practice_id}/actions", status_code=status.HTTP_202_ACCEPTED)
async def act(practice_id: int, payload: ActionIn, request: Request) -> dict:
    """学生的一个动作：说话、点提示、看解答、交作业、给教练看做到一半的过程、确认读图、换题、看时间。"""
    engine = _engine(get_container(request))
    session_id, body = practice_id, payload
    engine.touch(session_id)  # 孩子在做动作：也算一声“还在”
    if body.action == "confirm" and body.confirmation_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="没说要处理哪一张确认卡"
        )
    works = {
        "say": lambda: engine.say(session_id, body.text),
        "hint": lambda: engine.hint(session_id, body.level),
        "view_solution": lambda: engine.view_solution(session_id),
        "submit": lambda: engine.submit(session_id, artifact_id=body.artifact_id, text=body.text),
        "draft": lambda: engine.draft(session_id, artifact_id=body.artifact_id, text=body.text),
        "confirm": lambda: engine.confirm(
            session_id,
            body.confirmation_id or 0,
            status=body.status,
            lines=body.lines,
            stem=body.stem,
            figure_note=body.figure_note,
        ),
        "next_question": lambda: engine.next_question(session_id, direction=body.direction or ""),
        "reopen_reading": lambda: engine.reopen_reading(session_id),
        "variant": lambda: engine.variant(session_id),
        "add_own_question": lambda: engine.add_own_question(
            session_id, body.artifact_id, body.text
        ),
    }
    return await perform(get_container(request), session_id, body.action, works[body.action])


@sessions_router.post("/{practice_id}/end", status_code=status.HTTP_202_ACCEPTED)
async def end(practice_id: int, request: Request) -> dict:
    """学生结束练习并收尾。"""
    engine = _engine(get_container(request))
    return await perform(
        get_container(request), practice_id, "end", lambda: engine.end(practice_id, "student")
    )


@sessions_router.post("/{practice_id}/resume", status_code=status.HTTP_202_ACCEPTED)
async def resume(practice_id: int, request: Request) -> dict:
    """暂停之后接着练。"""
    engine = _engine(get_container(request))
    return await perform(
        get_container(request), practice_id, "resume", lambda: engine.resume(practice_id)
    )


@sessions_router.post("/{practice_id}/feedback")
def feedback(practice_id: int, payload: FeedbackIn, request: Request) -> dict:
    """练完之后的一键评价。"""
    engine = _engine(get_container(request))
    try:
        engine.feedback(practice_id, rating=payload.rating, note=payload.note)
        return {"ok": True}
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


# ---------- 解题辅导 ----------
# 解题辅导：孩子带一道难题来。先从一页上挑出这道题，再开一次辅导（会话本身走 /api/sessions）。

help_router = APIRouter(prefix="/api/help", tags=["help"])


@help_router.post("/read", name="read")
async def read_page(payload: HelpReadIn, request: Request) -> dict:
    """读一页，看上面有哪几道题：题号、题干开头、大概的位置。孩子照着点出要问的那一道。"""
    engine = _engine(get_container(request))
    try:
        return await engine.read_source_page(
            payload.student_id, payload.artifact_id, payload.subject
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@help_router.post("/start", status_code=status.HTTP_202_ACCEPTED, name="start")
async def start_from_page(payload: HelpStartIn, request: Request) -> dict:
    """从这一页上挑出一道题，开一次解题辅导。

    裁题、读题都在后台跑，界面轮询状态。
    """
    container = get_container(request)
    engine = _engine(container)
    try:
        # 上回没点结束就走了：先收尾。
        await engine.close_open(payload.student_id)
        practice_id = engine.begin_from_page(
            student_id=payload.student_id,
            artifact_id=payload.artifact_id,
            box=payload.box,
            number=payload.number,
            head=payload.head,
            uploaded=payload.uploaded,
            subject=payload.subject,
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return await perform(container, practice_id, "prepare", lambda: engine.prepare(practice_id))


@help_router.get("/tabs", name="tabs")
async def open_tabs(student_id: int, request: Request) -> dict:
    """解题辅导开着的几道题（一道题一个标签）各有各的进度。界面隔几秒来取一回。"""
    engine = _engine(get_container(request))
    try:
        return {"tabs": engine.tabs(student_id)}
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


# ---------- 确认事项 ----------
# 确认事项：流程停下来等人确认的卡片。处理了，流程从停下的地方接着跑。

confirmations_router = APIRouter(prefix="/api/confirmations", tags=["confirmations"])


def _confirmation_row(confirmation: Confirmation) -> dict:
    return {
        "id": confirmation.id,
        "student_id": confirmation.student_id,
        "session_id": confirmation.session_id,
        "kind": confirmation.kind,
        "status": confirmation.status,
        "payload": confirmation.payload or {},
        "resolution": confirmation.resolution,
        "created_at": iso_z(confirmation.created_at),
    }


@confirmations_router.get("")
def list_them(
    db: Session = Depends(get_db),
    student_id: int | None = Query(default=None, gt=0),
    status_filter: str | None = Query(default=None, alias="status"),
) -> list[dict]:
    """确认事项。家长页看全部，练习页只看自己的。"""
    return [
        _confirmation_row(item)
        for item in list_confirmations(db, student_id=student_id, status=status_filter)
    ]


@confirmations_router.post("/{confirmation_id}", status_code=status.HTTP_202_ACCEPTED)
async def resolve(confirmation_id: int, payload: ResolveIn, request: Request) -> dict:
    """处理一张确认卡：看过了、改过了，或者说读错了。流程从停下的地方接着跑。"""
    container = get_container(request)
    with container.db.session() as db:
        confirmation = get_confirmation(db, confirmation_id)
        if confirmation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这张确认卡")
        if confirmation.status != "pending":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="这张确认卡已经处理过了"
            )
        session_id, paper_id = confirmation.session_id, confirmation.paper_id
    engine = container.get_engine()
    try:
        if paper_id is not None and session_id is None:
            # 卷子的确认卡：家长交回核对过的每一道题，流程走卷子的。
            return await perform(
                container,
                paper_id,
                "confirm",
                lambda: engine.confirm_paper(
                    paper_id,
                    confirmation_id,
                    status=payload.status,
                    items=payload.items,
                    title=payload.title,
                    total_score=payload.total_score,
                    score=payload.score,
                    exam_date=payload.exam_date,
                ),
                check=engine.check_paper,
                view=engine.paper_view,
            )
        if session_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="这张确认卡不属于任何一次练习"
            )
        return await perform(
            container,
            session_id,
            "confirm",
            lambda: engine.confirm(
                session_id,
                confirmation_id,
                status=payload.status,
                lines=payload.lines,
                stem=payload.stem,
                figure_note=payload.figure_note,
            ),
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


# ---------- 决策日志 ----------
# 决策日志：模型提议了什么，把关后用了什么，改了哪里。

decisions_router = APIRouter(prefix="/api/decisions", tags=["decisions"])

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


def _decision_row(row: DecisionRow) -> dict:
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


@decisions_router.get("")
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
        "rows": [_decision_row(row) for row in rows],
        "total": total,
        "roles": ROLE_LABELS,
        "statuses": STATUS_LABELS,
    }


figure_router = APIRouter(prefix="/api/items", tags=["figures"])


@figure_router.get("/{item_id}/figures/{name}")
def item_figure(item_id: int, name: str, db: Session = Depends(get_db)) -> Response:
    """解题辅导的题配的图（学生自己带来的题，画法存在题目卡上）。

    name 同题库里的题：question（题目图）、solution（完整的解答图）、
    solution-3（解答图画到第 3 步）。
    """
    svg = drawing.svg_of(
        drawing.stored(db, db.get(SessionItem, item_id)), name.removesuffix(".svg")
    )
    if svg is None:
        raise HTTPException(status_code=404, detail="这道题没有这张图")
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


# main.py 把这四个连着挂上。解题辅导（help_router）排在更前面，在那里单独点名。
ROUTERS = (sessions_router, confirmations_router, decisions_router, figure_router)
