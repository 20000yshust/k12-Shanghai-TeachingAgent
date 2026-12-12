"""解题辅导：孩子带一道难题来。先从一页上挑出这道题，再开一次辅导（会话本身走 /api/sessions）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.container import Container
from app.deps import get_container
from app.harness.sessions import EngineError
from app.routers.support import perform
from app.schemas import HelpReadIn, HelpStartIn

router = APIRouter(prefix="/api/help", tags=["help"])


def _engine(container: Container):
    return container.get_engine()


@router.post("/read")
async def read(payload: HelpReadIn, request: Request) -> dict:
    """读一页，看上面有哪几道题：题号、题干开头、大概的位置。孩子照着点出要问的那一道。"""
    engine = _engine(get_container(request))
    try:
        return await engine.read_source_page(
            payload.student_id, payload.artifact_id, payload.subject
        )
    except EngineError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@router.post("/start", status_code=status.HTTP_202_ACCEPTED)
async def start(payload: HelpStartIn, request: Request) -> dict:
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
