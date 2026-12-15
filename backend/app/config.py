# 作者: Niles Yang，商用必究
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import entries

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent

# 同时最多向模型接口发这么多请求（见 Settings.max_concurrency）。
# 各家接口自己的默认数见 app/llm/dialects.py。
DEFAULT_CONCURRENCY = 24


class Settings(BaseSettings):
    """进程级配置，来自环境变量。

    界面上可改的接入设置另存在 data/settings.json，见 settings_store。
    这里只放不适合放进界面的东西：数据目录、强制使用模拟模型、密钥。
    backend/.env 不在这里读，由 secrets.py 负责，它还认"直接贴一行密钥"的写法。
    """

    # populate_by_name：代码里可以按字段名传值，环境变量按下面的别名读。
    model_config = SettingsConfigDict(env_prefix="TUTOR_", extra="ignore", populate_by_name=True)

    data_dir: Path = REPO_ROOT / "data"
    # auto：有密钥用真实模型，没有就用模拟模型。mock 和 openai 用来强制。
    llm_provider: Literal["auto", "mock", "openai"] = "auto"
    # 界面上没改过接入设置时用默认的那个口（三个口见 app/entries.py）。
    llm_base_url: str = entries.DEFAULT.base_url
    llm_model: str = entries.DEFAULT.model
    llm_embedding_model: str | None = None
    # 只来自环境变量：TUTOR_LLM_API_KEY，或者写明是哪个口的 ZHIPU_API_KEY、
    # ZHIPU_CODING_API_KEY、GLM_API_KEY、DEEPSEEK_API_KEY。读到的那一把不是当前这个口的时，
    # secrets.resolve_key 会再看别的名字。
    llm_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "TUTOR_LLM_API_KEY",
            "ZHIPU_API_KEY",
            "ZHIPU_CODING_API_KEY",
            "GLM_API_KEY",
            "DEEPSEEK_API_KEY",
        ),
    )
    llm_timeout_seconds: float = 120.0
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # 构建好的界面放在哪。不填就是 frontend/dist；那里没有东西时只提供接口（开发时用 5173）。
    frontend_dist: Path | None = None
    # 学生做题的时候，后台先把下一道题备好。测试里按剧本给模型的回话对号，要关掉它。
    stock_next: bool = True
    # 孩子正等着的那道题，同时出几份、哪一份先验过用哪份：快，可几份都要花 token。
    # 真实模型量过（中档思考）：出一份中位 38.5 秒、最慢 107 秒，十回里四回超过一分钟，0.05 元；
    # 出两份 42 秒、66 秒，一回超过一分钟，0.07–0.08 元。
    # 2026-12-12 晚按你的决定默认出一份：多出一份要多花一半上下，中位只快几秒。
    # 嫌慢设成 2（环境变量 TUTOR_DRAFT_LANES）。
    draft_lanes: int = Field(default=1, ge=1, le=4)
    # 同时最多向模型接口发这么多请求，超出的在应用里排队。这是上限；环境变量里没写明时，
    # 实际按当前这个口自己的默认数来（见 concurrency_for）：智谱按 5 路，DeepSeek 按 24 路。
    # 练习卷几十道一起出时自己先限住，免得把自己挤到 429。
    # DeepSeek 的并发上限和账号余额挂钩：接口回过“余额 6.25 元，上限 156 路”，也就是余额的 25 倍。
    max_concurrency: int = Field(default=DEFAULT_CONCURRENCY, ge=1, le=500)
    # 应用启动时，装了学科包、知识库里却还没有的学科，照数据文件自动载入。测试里关掉。
    autoload_kb: bool = True
    # 功能开关的文件夹放在哪（“关闭-某个功能”）。不填就是应用的顶层目录；测试里指到一个临时目录。
    # 见 app/plugins.py。
    feature_dir: Path | None = None

    def concurrency_for(self, base_url: str, model: str) -> int:
        """现在实际同时最多发几路。环境变量里写明了就照它；没写就取这个口自己的默认数，不超过上面的上限。"""
        from app.llm.dialects import dialect_for

        if "TUTOR_MAX_CONCURRENCY" in os.environ:
            return self.max_concurrency
        return min(self.max_concurrency, dialect_for(base_url, model).concurrency)
