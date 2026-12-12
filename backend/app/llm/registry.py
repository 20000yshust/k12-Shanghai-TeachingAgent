from __future__ import annotations

from dataclasses import dataclass

from app import secrets
from app.config import Settings
from app.llm.base import LLMProvider
from app.llm.mock import MockProvider
from app.llm.openai_compat import OpenAICompatProvider
from app.llm.types import LLMError
from app.llm.usage import CallRecorder, LoggingProvider
from app.settings_store import SettingsStore

MOCK = "mock"
REAL = "openai-compatible"


@dataclass(frozen=True)
class ResolvedLlm:
    """把环境变量、界面设置和密钥合在一起，得到此刻该用哪个模型。"""

    base_url: str
    model: str
    embedding_model: str | None
    context_window: int | None
    use_mock: bool
    mode: str  # 环境变量指定的模式：auto、mock 或 openai
    api_key: str | None
    key_source: str | None

    @property
    def provider_name(self) -> str:
        if self.mode == MOCK or self.use_mock:
            return MOCK
        if self.mode == "openai":
            return REAL
        return REAL if self.api_key else MOCK

    @property
    def key_missing(self) -> bool:
        return self.provider_name == REAL and not self.api_key


def resolve(settings: Settings, store: SettingsStore) -> ResolvedLlm:
    llm = store.load().llm
    api_key, key_source = secrets.resolve_key(settings.llm_api_key, llm.base_url)
    return ResolvedLlm(
        base_url=llm.base_url,
        model=llm.model,
        embedding_model=llm.embedding_model,
        context_window=llm.context_window,
        use_mock=llm.use_mock,
        mode=settings.llm_provider,
        api_key=api_key,
        key_source=key_source,
    )


def build_provider(
    resolved: ResolvedLlm, recorder: CallRecorder | None = None, timeout: float = 60.0
) -> LLMProvider:
    if resolved.provider_name == MOCK:
        inner: LLMProvider = MockProvider(
            model=f"模拟/{resolved.model}",
            embedding_model=resolved.embedding_model or "mock-embedding",
        )
    else:
        inner = OpenAICompatProvider(
            base_url=resolved.base_url,
            api_key=resolved.api_key or "",
            model=resolved.model,
            embedding_model=resolved.embedding_model,
            timeout=timeout,
        )
    if recorder is None:
        return inner
    return LoggingProvider(inner, recorder)


def require_real(resolved: ResolvedLlm) -> None:
    if resolved.provider_name != REAL:
        raise LLMError("当前用的是模拟模型。配置密钥后才能做真实调用。")
