from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.container import Container
from app.deps import get_container
from app.harness.sessions import EngineError
from app.routers.support import perform
from app.schemas import ActionIn, FeedbackIn, StartIn

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def _engine(container: Container):
    return container.get_engine()


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start(payload: StartIn, request: Request) -> dict:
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
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return await perform(container, practice_id, "prepare", lambda: engine.prepare(practice_id))


@router.get("")
def history(request: Request, student_id: int = Query(gt=0)) -> list[dict]:
    """一个孩子练过的每一次，新的在前。"""
    return _engine(get_container(request)).history(student_id)


@router.get("/{practice_id}")
def read(practice_id: int, request: Request) -> dict:
    """一次练习现在的全貌。参考解答在学生点"看解答"之前不发出去。"""
    try:
        return _engine(get_container(request)).view(practice_id)
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@router.post("/{practice_id}/actions", status_code=status.HTTP_202_ACCEPTED)
async def act(practice_id: int, payload: ActionIn, request: Request) -> dict:
    """学生的一个动作：说话、点提示、看解答、交作业、确认读图、换题、看时间。"""
    engine = _engine(get_container(request))
    session_id, body = practice_id, payload
    if body.action == "confirm" and body.confirmation_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="没说要处理哪一张确认卡"
        )
    works = {
        "say": lambda: engine.say(session_id, body.text),
        "hint": lambda: engine.hint(session_id, body.level),
        "view_solution": lambda: engine.view_solution(session_id),
        "submit": lambda: engine.submit(session_id, artifact_id=body.artifact_id, text=body.text),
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
        "tick": lambda: engine.tick(session_id),
    }
    return await perform(get_container(request), session_id, body.action, works[body.action])


@router.post("/{practice_id}/end", status_code=status.HTTP_202_ACCEPTED)
async def end(practice_id: int, request: Request) -> dict:
    """学生结束练习并收尾。"""
    engine = _engine(get_container(request))
    return await perform(
        get_container(request), practice_id, "end", lambda: engine.end(practice_id, "student")
    )


@router.post("/{practice_id}/resume", status_code=status.HTTP_202_ACCEPTED)
async def resume(practice_id: int, request: Request) -> dict:
    """暂停之后接着练。"""
    engine = _engine(get_container(request))
    return await perform(
        get_container(request), practice_id, "resume", lambda: engine.resume(practice_id)
    )


@router.post("/{practice_id}/feedback")
def feedback(practice_id: int, payload: FeedbackIn, request: Request) -> dict:
    """练完之后的一键评价。"""
    engine = _engine(get_container(request))
    try:
        engine.feedback(practice_id, rating=payload.rating, note=payload.note)
        return {"ok": True}
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error
