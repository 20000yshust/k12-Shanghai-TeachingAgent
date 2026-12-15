# 作者: Niles Yang，商用必究
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field


class LlmUserSettings(BaseModel):
    """界面上可以修改的模型接入设置。不含密钥。"""

    base_url: str = Field(min_length=1)
    model: str = Field(min_length=1)
    embedding_model: str | None = None
    context_window: int | None = Field(default=None, gt=0)
    use_mock: bool = False


class UserSettings(BaseModel):
    llm: LlmUserSettings


class SettingsStore:
    """把用户设置存成 data/settings.json，可以直接查看和备份。"""

    def __init__(self, path: Path, defaults: LlmUserSettings) -> None:
        self.path = path
        self.defaults = defaults

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> UserSettings:
        if not self.path.exists():
            return UserSettings(llm=self.defaults.model_copy())
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return UserSettings.model_validate(data)

    def save(self, settings: UserSettings) -> UserSettings:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(settings.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(self.path)
        return settings
