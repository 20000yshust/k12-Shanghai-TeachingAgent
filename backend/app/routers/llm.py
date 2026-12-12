from __future__ import annotations

import time
from datetime import UTC

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.db.models import LlmCallLog
from app.deps import get_container, get_db
from app.llm.probe import now_iso
from app.llm.types import NO_THINKING, Capabilities, LLMError
from app.llm.usage import call_context
from app.schemas import CapabilitiesOut, TestChatOut, UsagePage, UsageRow, UsageTotals

router = APIRouter(prefix="/api/llm", tags=["llm"])

PROBE = "capability_probe"
TEST = "connectivity_test"
SYSTEM = "系统"


@router.post("/probe", response_model=CapabilitiesOut)
async def probe(request: Request) -> CapabilitiesOut:
    """实测当前接口支持什么。会花几百个 token。"""
    container = get_container(request)
    resolved = container.resolve_llm()
    try:
        provider = container.rebuild_llm()  # 密钥可能刚存好，重新解析一次
    except LLMError as error:
        capabilities = Capabilities(
            model=resolved.model,
            base_url=resolved.base_url,
            probed_at=now_iso(),
            notes=[str(error)],
        )
        container.capabilities.save(capabilities)
        return CapabilitiesOut.of(capabilities)
    with call_context(purpose=PROBE, role=SYSTEM):
        capabilities = await provider.probe(context_window=resolved.context_window)
    container.capabilities.save(capabilities)
    return CapabilitiesOut.of(capabilities)


@router.post("/test", response_model=TestChatOut)
async def test_chat(request: Request) -> TestChatOut:
    """发一句话，确认能连通。"""
    provider = get_container(request).get_llm()
    started = time.perf_counter()
    with call_context(purpose=TEST, role=SYSTEM):
        result = await provider.chat(
            [{"role": "user", "content": "请只回复四个字：连接成功"}],
            max_tokens=64,
            thinking=NO_THINKING,  # 思考会吃掉输出上限，正文可能变空
        )
    return TestChatOut(
        content=result.content,
        provider=provider.name,
        model=result.model,
        latency_ms=int((time.perf_counter() - started) * 1000),
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
    )


@router.get("/usage", response_model=UsagePage)
def usage(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    student_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> UsagePage:
    """调用记录。带 student_id 时只返回这个学生的，用于检查隔离。"""
    conditions = []
    if student_id is not None:
        conditions.append(LlmCallLog.student_id == student_id)
    rows = db.scalars(
        select(LlmCallLog)
        .where(*conditions)
        .order_by(LlmCallLog.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    totals = db.execute(
        select(
            func.count(),
            func.sum(case((LlmCallLog.success, 1), else_=0)),
            func.coalesce(func.sum(LlmCallLog.input_tokens), 0),
            func.coalesce(func.sum(LlmCallLog.output_tokens), 0),
            func.coalesce(func.sum(LlmCallLog.reasoning_tokens), 0),
        ).where(*conditions)
    ).one()
    return UsagePage(
        rows=[UsageRow(**_usage_row(row)) for row in rows],
        totals=UsageTotals(
            calls=totals[0],
            successful=totals[1] or 0,
            input_tokens=totals[2],
            output_tokens=totals[3],
            reasoning_tokens=totals[4],
        ),
    )


def _usage_row(row: LlmCallLog) -> dict:
    return {
        "id": row.id,
        "ts": row.ts.replace(tzinfo=UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "purpose": row.purpose,
        "role": row.role,
        "student_id": row.student_id,
        "provider": row.provider,
        "model": row.model,
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "reasoning_tokens": row.reasoning_tokens,
        "latency_ms": row.latency_ms,
        "success": row.success,
        "error": row.error,
    }
