# 作者: Niles Yang，商用必究
"""打包：完整版带着真题库；分享版不带，另附一封给拿到代码的人的说明。"""

from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOP = "课外辅导"


def make_zip():
    """tools/ 不在包里，按路径把打包脚本读进来当模块用。"""
    spec = importlib.util.spec_from_file_location("make_zip", REPO / "tools" / "make_zip.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # 测试不读真的 backend/.env：密钥比对这一步当成“没有密钥”。
    module.real_key = lambda repo: None
    return module


def papers(names: list[str]) -> list[str]:
    """包里的真题；卷面排法的笔记不算。"""
    return [name for name in names if "/app/exams/data/" in name and "/notes/" not in name]


def test_the_full_package_carries_the_exam_papers_and_the_share_package_does_not(tmp_path):
    if not (REPO / "frontend" / "dist" / "index.html").is_file():
        pytest.skip("还没构建过界面")
    tool = make_zip()
    full, share = tmp_path / "full.zip", tmp_path / "share.zip"
    tool.build(REPO, full)
    tool.build(REPO, share, share=True, recipient="@小舟爸爸")
    with zipfile.ZipFile(full) as archive:
        kept = archive.namelist()
    with zipfile.ZipFile(share) as archive:
        shared = archive.namelist()
        note = archive.read(f"{TOP}/{tool.SHARE_NOTE}").decode("utf-8")
    # 完整版有真题、没有那封信；分享版少了真题、多了那封信，别的原样。
    assert len(papers(kept)) > 0 and papers(shared) == []
    assert f"{TOP}/{tool.SHARE_NOTE}" not in kept
    assert len(shared) == len(kept) - len(papers(kept)) + 1
    # 卷面排法的笔记是自己整理的，照带。
    assert any("/app/exams/data/notes/" in name for name in shared)
    assert "这一份是给 @小舟爸爸 的。" in note and "仅限个人使用" in note
    # 不写名字的那一份，开头就没有“给谁”那一句。
    assert "这一份是给" not in tool.share_note()
