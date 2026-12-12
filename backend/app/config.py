from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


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
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-flash"
    llm_embedding_model: str | None = None
    # 只来自环境变量 TUTOR_LLM_API_KEY 或 DEEPSEEK_API_KEY。
    llm_api_key: str | None = Field(
        default=None, validation_alias=AliasChoices("TUTOR_LLM_API_KEY", "DEEPSEEK_API_KEY")
    )
    llm_timeout_seconds: float = 120.0
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # 构建好的界面放在哪。不填就是 frontend/dist；那里没有东西时只提供接口（开发时用 5173）。
    frontend_dist: Path | None = None
    # 学生做题的时候，后台先把下一道题备好。测试里按剧本给模型的回话对号，要关掉它。
    stock_next: bool = True
    # 应用启动时，装了学科包、知识库里却还没有的学科，照数据文件自动载入。测试里关掉。
    autoload_kb: bool = True
