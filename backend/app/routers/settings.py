from __future__ import annotations

from fastapi import APIRouter, Request

from app import secrets
from app.container import Container
from app.deps import get_container
from app.llm.registry import REAL
from app.llm.types import LLMError
from app.schemas import CapabilitiesOut, LlmSettingsIn, LlmSettingsOut
from app.settings_store import LlmUserSettings, UserSettings

router = APIRouter(prefix="/api/settings", tags=["settings"])


def llm_settings_out(container: Container) -> LlmSettingsOut:
    resolved = container.resolve_llm()
    cached = None
    if resolved.provider_name == REAL:
        cached = container.capabilities.load(model=resolved.model, base_url=resolved.base_url)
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
        key_host=secrets.host_of(resolved.base_url),
        env_file=str(secrets.ENV_FILE),
        capabilities=CapabilitiesOut.of(cached) if cached else None,
    )


@router.get("/llm", response_model=LlmSettingsOut)
def read_llm_settings(request: Request) -> LlmSettingsOut:
    return llm_settings_out(get_container(request))


@router.put("/llm", response_model=LlmSettingsOut)
def update_llm_settings(payload: LlmSettingsIn, request: Request) -> LlmSettingsOut:
    """只改接入设置，不碰密钥。密钥走钥匙串或 .env。"""
    container = get_container(request)
    container.store.save(UserSettings(llm=LlmUserSettings(**payload.model_dump())))
    container.rebuild_llm()
    return llm_settings_out(container)


@router.post("/llm/reload", response_model=LlmSettingsOut)
def reload_llm(request: Request) -> LlmSettingsOut:
    """密钥刚存进钥匙串或 .env 之后调用：重新读一次密钥，重建模型接口。"""
    container = get_container(request)
    try:
        container.rebuild_llm()
    except LLMError:
        pass  # 还是没有密钥等情况：照常返回设置，让界面说明缺什么。
    return llm_settings_out(container)
