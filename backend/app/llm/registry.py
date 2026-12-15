# 作者: Niles Yang，商用必究
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from app import secrets
from app.config import DEFAULT_CONCURRENCY, Settings
from app.llm.base import LLMProvider
from app.llm.mock import MockProvider
from app.llm.openai_compat import OpenAICompatProvider
from app.llm.types import Capabilities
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
    resolved: ResolvedLlm,
    recorder: CallRecorder | None = None,
    timeout: float = 60.0,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> LLMProvider:
    """concurrency：同时最多向接口发这么多请求，超出的排队（见 Settings.max_concurrency）。"""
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
            concurrency=concurrency,
        )
    if recorder is None:
        return inner
    return LoggingProvider(inner, recorder)


# ---------- 实测能力的存档 ----------


class CapabilityCache:
    """把最近一次探测的结果存在 data/capabilities.json。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self, *, model: str, base_url: str) -> Capabilities | None:
        """只认和当前模型、当前地址匹配的结果，换了就当没探测过。"""
        if not self.path.exists():
            return None
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("model") != model or data.get("base_url") != base_url.rstrip("/"):
            return None
        return Capabilities(**data)

    def save(self, capabilities: Capabilities) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(asdict(capabilities), ensure_ascii=False, indent=2), encoding="utf-8"
        )
