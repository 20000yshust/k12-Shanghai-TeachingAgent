# 作者: Niles Yang，商用必究
"""功能开关：顶层目录里“关闭-某个功能”的文件夹。放进来就关掉，拿走就恢复，各管各的。

以前整份盖上去的“插件-”文件夹不再认：这里也盯着它真的没了——没有接管读文件，没有挂导入机制，
没有逐个文件核对校验值。每个测试都在临时目录里搭一个假的顶层目录，不碰真的应用。
"""

from __future__ import annotations

import builtins
import io
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import plugins
from app.files import files_in
from app.harness import guide
from app.main import build_app
from tests.conftest import make_settings
from tests.test_api_practice import KP, App

# 每个能关的功能各挑一个读的接口：开着的时候在，关掉的时候整段不挂。
PROBES = {
    "mocks": "/api/mocks",
    "exams": "/api/exams/catalogue",
    "sheets": "/api/worksheets",
    "explore": "/api/extensions/sites",
    "mobile": "/api/mobile/info",
}


@pytest.fixture(autouse=True)
def back_to_the_real_folder():
    yield
    plugins.reload(None)


def switched(tmp_path: Path, *names: str) -> Path:
    """一个假的应用顶层目录，里面建上这几个文件夹。"""
    top = tmp_path / "应用"
    top.mkdir(parents=True, exist_ok=True)
    for name in names:
        (top / name).mkdir()
    return top


def app_on(top: Path):
    return build_app(
        make_settings(top / "data", feature_dir=top, frontend_dist=top / "frontend" / "dist")
    )


def test_a_folder_named_after_a_feature_turns_only_that_one_off(tmp_path):
    top = switched(
        tmp_path,
        "关闭-模拟考试",
        "关闭-真题库 ",  # 名字后面多打个空格也算
        "关闭-组合题",
        "关闭-认不出的",
        "插件-老的",
        "别的文件夹",
    )
    (top / "关闭-练习卷.txt").write_text("这是个文件，不是文件夹", encoding="utf-8")
    found = plugins.load(top)
    assert found.off == {"mocks", "exams", "combo"}
    assert found.unknown == ("认不出的",) and found.old_style == ("插件-老的",)

    plugins.reload(top)
    assert [row["id"] for row in plugins.shown() if not row["on"]] == ["mocks", "exams", "combo"]
    assert plugins.named("组合题") is False
    assert plugins.named("练习卷") is True
    assert plugins.named("没登记的名字") is True and plugins.on("没登记的编号") is True
    assert plugins.summary() == "关着的功能：模拟考试、真题库、组合题"
    assert plugins.refusal("combo") == (
        "组合题这个功能关着了。想用，把应用文件夹里“关闭-组合题”那个文件夹拿走，再重新打开应用。"
    )
    # 目录不在（或没给）：全都开着。
    assert plugins.load(tmp_path / "没有这个目录").off == frozenset()
    assert plugins.summary(plugins.load(None)) == "功能都开着"


def test_turning_one_feature_off_takes_away_only_its_own_routes(tmp_path):
    """关掉模拟考试：只有它的接口不见，练习卷、真题库、课外探索、手机传图照旧。拿走文件夹就回来。"""
    top = switched(tmp_path, "关闭-模拟考试")
    dist = top / "frontend" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("home", encoding="utf-8")
    with TestClient(app_on(top)) as client:
        boot = client.get("/api/meta/boot").json()["features"]
        assert [row["id"] for row in boot if not row["on"]] == ["mocks"]
        assert client.get(PROBES["mocks"]).status_code == 404
        for feature, path in PROBES.items():
            if feature != "mocks":
                assert client.get(path).status_code != 404, feature
        health = client.get("/api/system/health").json()
        assert [row["name"] for row in health["features"] if not row["on"]] == ["模拟考试"]
        # 页面文件照常发：读的都是应用自己的文件夹。
        assert client.get("/").text == "home"
        assert client.get("/nowhere").text == "home"

    (top / "关闭-模拟考试").rmdir()
    with TestClient(app_on(top)) as client:
        assert client.get(PROBES["mocks"]).status_code != 404
        assert all(row["on"] for row in client.get("/api/system/health").json()["features"])


def test_every_feature_can_be_switched_off_on_its_own(tmp_path):
    for feature in PROBES:
        top = switched(tmp_path / feature, f"关闭-{plugins.BY_ID[feature].name}")
        with TestClient(app_on(top)) as client:
            for other, path in PROBES.items():
                gone = client.get(path).status_code == 404
                assert gone == (other == feature), (feature, other)


def test_with_the_phone_upload_off_a_phone_on_the_lan_gets_nothing(tmp_path):
    """关掉手机传图：局域网来的请求连 /m/ 也进不来（以前会漏出去应用的空页面）；本机照常。"""
    top = switched(tmp_path, "关闭-手机传图")
    phone = TestClient(app_on(top), client=("192.168.1.23", 50000))
    assert phone.get("/m/abc").status_code == 403
    upload = phone.post("/api/mobile/abc/upload", files={"file": ("a.jpg", b"j", "image/jpeg")})
    assert upload.status_code == 403
    with TestClient(app_on(top)) as local:
        assert local.get("/api/system/health").status_code == 200
        assert local.get("/api/mobile/info").status_code == 404  # 接口没挂，不是被拦


def test_the_guide_hides_the_sections_of_a_feature_that_is_off(tmp_path):
    source = "## 甲 {#a}\n\n一直有的。\n\n## 乙 {#b feature=模拟考试}\n\n开着才有的。\n"
    plugins.reload(switched(tmp_path, "关闭-模拟考试"))
    assert [passage.text for passage in guide.extract(source)] == ["一直有的。"]
    assert [key for key, _ in guide.outline(source)] == ["a"]


def test_the_engine_refuses_what_belongs_to_a_feature_that_is_off(tmp_path):
    top = switched(tmp_path, "关闭-组合题", "关闭-课外探索")
    app = App(tmp_path)
    try:
        child = app.child()
        plugins.reload(top)
        refused = app.client.post(
            "/api/sessions", json={"student_id": child["id"], "kp_ids": [KP, "M6-0301"]}
        )
        assert refused.status_code == 409 and "组合题这个功能关着了" in refused.json()["detail"]
        asked = app.client.post(
            "/api/sessions",
            json={"student_id": child["id"], "explore": True, "text": "为什么天是蓝的"},
        )
        assert asked.status_code == 409 and "课外探索这个功能关着了" in asked.json()["detail"]
        # 只练一个知识点的照常能开。
        alone = app.client.post("/api/sessions", json={"student_id": child["id"], "kp_id": KP})
        assert alone.status_code == 202
    finally:
        app.close()


def test_nothing_is_hooked_into_reading_files_or_importing():
    """以前接管了读文件、往导入机制里挂了一个找模块的、逐个文件核对校验值。现在都没有。"""
    assert not hasattr(plugins, "_hook") and not hasattr(plugins, "_opening")
    assert builtins.open is io.open
    finders = [
        finder for finder in sys.meta_path if getattr(finder, "__module__", "") == "app.plugins"
    ]
    assert finders == []
    source = Path(plugins.__file__).read_text(encoding="utf-8")
    for word in ("builtins", "meta_path", "sha256", "importlib"):
        assert word not in source, word


def test_listing_matches_the_whole_relative_path_like_glob(tmp_path):
    (tmp_path / "math").mkdir()
    (tmp_path / "math" / "a.yaml").write_text("a", encoding="utf-8")
    (tmp_path / "math" / "notes.md").write_text("n", encoding="utf-8")
    (tmp_path / "b.yaml").write_text("b", encoding="utf-8")
    assert [path.name for path in files_in(tmp_path, "*/*.yaml")] == ["a.yaml"]
    assert [path.name for path in files_in(tmp_path, "*.yaml")] == ["b.yaml"]
    assert [path.name for path in files_in(tmp_path, "*")] == ["b.yaml"]  # 文件夹不算
    assert files_in(tmp_path / "没有这个文件夹", "*.yaml") == []
    assert files_in(tmp_path, "*.yaml")[0].read_text(encoding="utf-8") == "b"
