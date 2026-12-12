from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.container import Container
from app.deps import get_container, get_db
from app.harness import guide
from app.schemas import AskIn

router = APIRouter(prefix="/api/usage", tags=["usage"])


def model_line(container: Container) -> str:
    """告诉向导模型接没接上。用的是模拟模型时向导不出场，这一句只是把状态写全。"""
    resolved = container.resolve_llm()
    if resolved.provider_name == "mock":
        return "模型：现在用的是模拟模型，题和批改都是按固定样子编的示例，不能当真用"
    return f"模型：已经接上，用的是 {resolved.model}"


@router.post("/ask")
async def ask(payload: AskIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """家长问一句这个应用怎么用。照“使用指导”回答，接了模型的话一般几秒。"""
    container = get_container(request)
    status = guide.status(db, model=model_line(container))
    try:
        return await container.get_desk().ask(
            status=status, question=payload.text, thread=payload.thread_id.strip()
        )
    except guide.GuideError as error:
        # 422：问法有问题（空的、太长），改了再问。
        raise HTTPException(status_code=422, detail=str(error)) from None
