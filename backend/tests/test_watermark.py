# 作者: Niles Yang，商用必究
"""水印：作者和版权声明写在哪些地方，写新文件的时候别漏掉。

每个代码文件的开头一行、LICENSE、README、两个包的作者栏、页面左下角（照健康检查接口里的话显示）、
打出来的界面文件的开头，写的都是同一句。以后写新文件漏了这一行，这里会报出来。
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from app import AUTHOR, NOTICE
from app.main import build_app
from tests.conftest import make_settings

REPO = Path(__file__).resolve().parents[2]
CODE = {".py", ".ts", ".tsx", ".css", ".html", ".sh", ".command", ".bat"}
# 不进仓库的目录，也不查。
LEFT_OUT = {
    ".git",
    ".zcode",
    ".venv",
    "node_modules",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "data",
    "samples",
}


def code_files() -> list[Path]:
    """仓库里每个代码文件。第一行要让给 #!、doctype 的，水印不在最上面一行，所以只看开头四行。"""
    found: list[Path] = []
    for folder, dirs, files in os.walk(REPO):
        dirs[:] = sorted(name for name in dirs if name not in LEFT_OUT)
        found.extend(Path(folder) / name for name in sorted(files) if Path(name).suffix in CODE)
    return found


def opens_with_the_notice(path: Path) -> bool:
    head = "".join(path.read_text(encoding="utf-8").splitlines(keepends=True)[:4])
    return NOTICE in head


def test_the_notice_says_who_wrote_it_and_that_commercial_use_is_pursued():
    assert (AUTHOR, NOTICE) == ("Niles Yang", "作者: Niles Yang，商用必究")


def test_every_code_file_opens_with_the_notice():
    files = code_files()
    # 确实把仓库走了一遍，不是空着通过的。
    assert len(files) > 200
    assert [str(path.relative_to(REPO)) for path in files if not opens_with_the_notice(path)] == []


def test_the_notice_is_in_the_licence_the_readme_and_both_packages():
    licence = (REPO / "LICENSE").read_text(encoding="utf-8")
    assert licence.splitlines()[2] == NOTICE
    readme = "".join(
        (REPO / "README.md").read_text(encoding="utf-8").splitlines(keepends=True)[:12]
    )
    assert NOTICE in readme
    backend = tomllib.loads((REPO / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
    assert [author["name"] for author in backend["project"]["authors"]] == [AUTHOR]
    assert backend["project"]["license"] == "LicenseRef-Proprietary"  # 没有开源许可
    frontend = json.loads((REPO / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert (frontend["author"], frontend["license"]) == (AUTHOR, "UNLICENSED")


def test_the_page_shows_it_and_the_interface_files_carry_it(tmp_path):
    # 左侧栏底部照接口里的话显示；界面文件开头的抬头、页面里的作者标记各写着一句。
    layout = (REPO / "frontend" / "src" / "components" / "Layout.tsx").read_text(encoding="utf-8")
    assert "{health.notice}" in layout
    vite = (REPO / "frontend" / "vite.config.ts").read_text(encoding="utf-8")
    assert f"/*! {NOTICE} */" in vite
    page = (REPO / "frontend" / "index.html").read_text(encoding="utf-8")
    assert f'<meta name="author" content="{AUTHOR}" />' in page
    with TestClient(build_app(make_settings(tmp_path, feature_dir=tmp_path))) as client:
        assert client.get("/api/system/health").json()["notice"] == NOTICE
