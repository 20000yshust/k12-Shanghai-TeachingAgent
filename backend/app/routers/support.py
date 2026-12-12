"""路由共用的一件事：先当场看动作能不能做，能做再交给引擎。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, status

from app.container import Container
from app.harness.sessions import EngineError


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
