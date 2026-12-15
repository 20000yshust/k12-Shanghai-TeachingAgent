# 作者: Niles Yang，商用必究
"""列文件夹里的文件。知识库、学科包、真题库找自己的数据文件都用它。"""

from __future__ import annotations

import os
from pathlib import Path


def files_in(folder: Path | str, pattern: str = "*") -> list[Path]:
    """这个文件夹里合着 pattern 的文件，按真实路径排。文件夹不存在的回空的。"""
    return sorted(
        (path for path in Path(folder).glob(pattern) if path.is_file()),
        key=lambda path: os.path.realpath(path),
    )
