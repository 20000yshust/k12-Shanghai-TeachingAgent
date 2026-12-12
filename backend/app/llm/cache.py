from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from app.llm.types import Capabilities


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
