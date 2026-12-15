# 作者: Niles Yang，商用必究
"""系统：健康检查、模型设置、模型接口、启动元数据、问怎么用。"""

from __future__ import annotations

import time
from dataclasses import asdict
from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app import APP_VERSION, NOTICE, entries, plugins, secrets
from app.container import Container, get_container, get_db
from app.db.migrations import current_version
from app.db.models import LlmCallLog, Student
from app.grades import GRADES, grade_label, grade_name
from app.harness import guide
from app.harness import subjects as subject_book
from app.llm.probe import now_iso
from app.llm.registry import REAL
from app.llm.types import NO_THINKING, Capabilities, LLMError
from app.llm.usage import call_context
from app.packs import load_stages, load_subject_pack, stage_for_grade
from app.schemas import (
    AVATARS,
    AskIn,
    CapabilitiesOut,
    EntryOut,
    FeatureOut,
    HealthOut,
    LlmSettingsIn,
    LlmSettingsOut,
    StageRef,
    TestChatOut,
    UsagePage,
    UsageRow,
    UsageTotals,
)
from app.settings_store import LlmUserSettings, UserSettings

# ---------- 健康检查 ----------
# 健康检查：版本、作者和版权、用的哪个模型、数据目录、几个学生。

health_router = APIRouter(prefix="/api/system", tags=["system"])


@health_router.get("/health", response_model=HealthOut)
def health(request: Request, db: Session = Depends(get_db)) -> HealthOut:
    container = get_container(request)
    resolved = container.resolve_llm()
    students = (
        db.scalar(select(func.count()).select_from(Student).where(Student.archived_at.is_(None)))
        or 0
    )
    return HealthOut(
        status="ok",
        version=APP_VERSION,
        notice=NOTICE,
        active_provider=resolved.provider_name,
        is_mock=resolved.provider_name == "mock",
        data_dir=str(container.settings.data_dir),
        database=container.db.engine.url.database or "",
        schema_version=current_version(container.db.engine),
        students=students,
        # 哪些功能关着（顶层目录里的“关闭-”文件夹）。
        features=plugins.shown(),
    )


# ---------- 模型接入设置 ----------
# 模型接入设置：读、改、重新读密钥。

settings_router = APIRouter(prefix="/api/settings", tags=["settings"])


def llm_settings_out(container: Container) -> LlmSettingsOut:
    resolved = container.resolve_llm()
    cached = None
    if resolved.provider_name == REAL:
        cached = container.capabilities.load(model=resolved.model, base_url=resolved.base_url)
    found = entries.match(resolved.base_url)
    return LlmSettingsOut(
        base_url=resolved.base_url,
        model=resolved.model,
        embedding_model=resolved.embedding_model,
        context_window=resolved.context_window,
        use_mock=resolved.use_mock,
        mode=resolved.mode,
        active_provider=resolved.provider_name,
        api_key_configured=bool(resolved.api_key),
        api_key_source=resolved.key_source,
        key_host=secrets.keychain_account(resolved.base_url),
        key_variable=secrets.key_name_for_host(resolved.base_url),
        entries=[EntryOut(**asdict(entry)) for entry in entries.ENTRIES],
        entry=EntryOut(**asdict(found)) if found is not None else None,
        env_file=str(secrets.ENV_FILE),
        capabilities=CapabilitiesOut.of(cached) if cached else None,
    )


@settings_router.get("/llm", response_model=LlmSettingsOut)
def read_llm_settings(request: Request) -> LlmSettingsOut:
    return llm_settings_out(get_container(request))


@settings_router.put("/llm", response_model=LlmSettingsOut)
def update_llm_settings(payload: LlmSettingsIn, request: Request) -> LlmSettingsOut:
    """只改接入设置，不碰密钥。密钥走钥匙串或 .env。"""
    container = get_container(request)
    container.store.save(UserSettings(llm=LlmUserSettings(**payload.model_dump())))
    container.rebuild_llm()
    return llm_settings_out(container)


class ApiKeyIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)


@settings_router.put("/llm/key", response_model=LlmSettingsOut)
def save_llm_key(payload: ApiKeyIn, request: Request) -> LlmSettingsOut:
    """在界面上直接保存接口密钥到 backend/.env，并立刻重建模型接口。"""
    container = get_container(request)
    base_url = container.resolve_llm().base_url
    try:
        secrets.save_key_to_env(payload.api_key, base_url=base_url)
        container.rebuild_llm()
    except (ValueError, LLMError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return llm_settings_out(container)


@settings_router.post("/llm/reload", response_model=LlmSettingsOut)
def reload_llm(request: Request) -> LlmSettingsOut:
    """密钥刚存进钥匙串或 .env 之后调用：重新读一次密钥，重建模型接口。"""
    container = get_container(request)
    try:
        container.rebuild_llm()
    except LLMError:
        pass  # 还是没有密钥等情况：照常返回设置，让界面说明缺什么。
    return llm_settings_out(container)


# ---------- 模型接口 ----------
# 模型接口：实测能力、连通测试、调用记录。

llm_router = APIRouter(prefix="/api/llm", tags=["llm"])

PROBE = "capability_probe"
TEST = "connectivity_test"
SYSTEM = "系统"


@llm_router.post("/probe", response_model=CapabilitiesOut)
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


@llm_router.post("/test", response_model=TestChatOut)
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


@llm_router.get("/usage", response_model=UsagePage)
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


# ---------- 启动元数据 ----------
# 界面启动时一次取齐的元数据：年级、学段、学科包。

meta_router = APIRouter(prefix="/api/meta", tags=["meta"])


class GradeOption(BaseModel):
    value: int
    label: str = Field(description="界面显示的年级，例如 六年级（预备班）")
    name: str
    stage: StageRef


class StageOut(BaseModel):
    id: str
    name: str
    grades: list[int]
    session_minutes: dict[str, int]
    daily_limit_minutes: int
    parent_involvement: str
    report_cadence: str
    rhythm: str
    interaction: str


class TierOut(BaseModel):
    id: int
    name: str
    note: str = ""


class ErrorTypeOut(BaseModel):
    id: str
    name: str


class SubjectRef(BaseModel):
    id: str
    name: str
    # 知识库里有哪几个年级的知识点。空的表示这一科的知识库还没载入。
    grades: list[int] = []
    orientation: str = ""
    difficulty_tiers: list[TierOut] = []
    error_types: list[ErrorTypeOut] = []


class BootOut(BaseModel):
    version: str
    grades: list[GradeOption]
    stages: list[StageOut]
    subjects: list[SubjectRef]
    avatars: list[str]
    # 哪些功能开着：页面照它藏入口（关着的接口也没挂上）。
    features: list[FeatureOut] = []


@meta_router.get("/boot", response_model=BootOut)
def boot(db: Session = Depends(get_db)) -> BootOut:
    """界面启动时一次取齐：年级、学段、学科包。"""
    covered = subject_book.grades(db)
    return BootOut(
        version=APP_VERSION,
        grades=[
            GradeOption(
                value=grade,
                label=grade_label(grade),
                name=grade_name(grade),
                stage=StageRef.of(stage_for_grade(grade)),
            )
            for grade in GRADES
        ],
        stages=[
            StageOut(
                id=stage.id,
                name=stage.name,
                grades=stage.grades,
                session_minutes={
                    "min": stage.session_minutes.min,
                    "max": stage.session_minutes.max,
                },
                daily_limit_minutes=stage.daily_limit_minutes,
                parent_involvement=stage.parent_involvement,
                report_cadence=stage.report_cadence,
                rhythm=stage.rhythm,
                interaction=stage.interaction,
            )
            for stage in load_stages()
        ],
        # 按“语数英理化”的次序给，界面上照这个排。
        subjects=[
            _subject(subject_id, sorted(covered.get(subject_id, set())))
            for subject_id in subject_book.known()
        ],
        avatars=AVATARS,
        features=plugins.shown(),
    )


def _subject(subject_id: str, grades: list[int]) -> SubjectRef:
    """学科包里界面要用的东西：难度分档、错因分类、难度取向、知识库覆盖的年级。"""
    pack = load_subject_pack(subject_id)
    return SubjectRef(
        id=subject_id,
        name=pack.name,
        grades=grades,
        orientation=pack.orientation,
        difficulty_tiers=[
            TierOut(id=tier.id, name=tier.name, note=tier.note) for tier in pack.difficulty_tiers
        ],
        error_types=[ErrorTypeOut(id=item.id, name=item.name) for item in pack.error_types],
    )


# ---------- 问怎么用 ----------
# 问怎么用：家长问这个应用怎么用。

usage_router = APIRouter(prefix="/api/usage", tags=["usage"])


def model_line(container: Container) -> str:
    """告诉向导模型接没接上。用的是模拟模型时向导不出场，这一句只是把状态写全。"""
    resolved = container.resolve_llm()
    if resolved.provider_name == "mock":
        return "模型：现在用的是模拟模型，题和批改都是按固定样子编的示例，不能当真用"
    return f"模型：已经接上，用的是 {resolved.model}"


@usage_router.post("/ask")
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


# main.py 把这三个连着挂上。启动元数据（meta_router）和问怎么用（usage_router）排在别处，
# 在那里单独点名。
ROUTERS = (health_router, settings_router, llm_router)
