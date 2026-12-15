# 作者: Niles Yang，商用必究
"""接口：界面发来的请求，到引擎，再回到界面。模型按剧本来，知识库用真实的数据文件。"""

from __future__ import annotations

import asyncio
import io
import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.db.models import DecisionRow
from app.harness import active, invoke, pipelines, sessions
from app.harness.guards import TRY_AGAIN
from app.harness.store import current_item, get_session, start_run
from app.llm.scripted import ScriptedProvider
from app.llm.usage import utcnow
from app.main import build_app
from tests.conftest import make_settings
from tests.test_drawing_flow import DRAWN
from tests.test_engine import CORRECT, DRAFT, VERIFY, grading_json, js

KP = "M6-0302"  # 一元一次方程及其解法
KP_NAME = "一元一次方程及其解法"
HELLO = js({"reply": "今天我们练一元一次方程。先自己试试。", "next_action": "continue_problem"})
KEEP_GOING = js({"reply": "第 1 步再检查一下。", "next_action": "continue_problem"})


def hint(level: int) -> str:
    return js(
        {
            "reply": f"第 {level} 级提示：把含 x 的项放到一边。",
            "next_action": "give_hint",
            "hint_level": level,
        }
    )


LEAK = js({"reply": "很简单，$x=2$。", "next_action": "continue_problem"})
SUMMARY = js(
    {
        "what_practised": ["一元一次方程"],
        "errors": [{"kp_id": KP, "error_type": "operation"}],
        "effective_explanations": ["用天平讲移项，他一下就懂了"],
        "student_mood": "越做越顺。",
        "next_suggestion": "下次练带分数的方程。",
        "memory_notes": [{"text": "移项时容易忘变号", "kp_id": KP}, {"text": "喜欢足球"}],
    }
)
UNCLEAR_READING = js({"lines": ["3×4=1[看不清]"], "unclear": ["第二个乘数"]})
TAG = js({"kp_ids": [KP], "difficulty_tier": 3, "question_type": "解答题", "confidence": 0.9})


def read_stem(stem: str) -> str:
    return js({"stem": stem, "has_figure": False, "figure_note": "", "unclear": []})


class Slow(ScriptedProvider):
    """每次调用都要等一小会儿，像真的模型。用来看"动作在后台跑"的那条路。"""

    async def chat(self, messages, **options):
        await asyncio.sleep(0.03)
        return await super().chat(messages, **options)


class App:
    """一台测试应用。动作默认原地跑完再回话；知识库已经载入。"""

    def __init__(
        self, folder: Path, *, inline: bool = True, slow: bool = False, stock: bool = False
    ) -> None:
        self.folder = folder
        self.app = build_app(make_settings(folder, stock_next=stock))
        self.container = self.app.state.container
        self.provider = (Slow if slow else ScriptedProvider)([])
        self.container.llm = self.provider
        self.container.inline_actions = inline
        self.container.judge_answers = (
            False  # 剧本里没有核对员的话；要试它的测试在 test_answer_check
        )
        self.container.draft_lanes = 1  # 剧本按调用的先后对号，第一稿多出一份就对不上了
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.client.post(
            "/api/kb/load", params={"subject": "math"}
        )  # 只载数学：别的学科各有自己的测试

    def close(self) -> None:
        self.client.__exit__(None, None, None)

    def script(self, *replies: str) -> App:
        """剧本按调用的先后次序对号。前面已经用掉的次数先垫上，换剧本不用自己数。"""
        self.provider.replies = [""] * len(self.provider.seen) + list(replies)
        return self

    def child(self, name: str = "陈舟", **fields) -> dict:
        response = self.client.post("/api/students", json={"name": name, "grade": 6, **fields})
        assert response.status_code < 300, response.text
        return response.json()

    def photo(self, student_id: int, kind: str = "work_photo") -> dict:
        buffer = io.BytesIO()
        Image.new("RGB", (96, 64), "white").save(buffer, format="PNG")
        response = self.client.post(
            "/api/files",
            data={"student_id": str(student_id), "kind": kind},
            files={"file": ("photo.png", buffer.getvalue(), "image/png")},
        )
        assert response.status_code == 200, response.text
        return response.json()

    def start(self, student_id: int, **fields) -> dict:
        response = self.client.post(
            "/api/sessions", json={"student_id": student_id, "kp_id": KP, **fields}
        )
        assert response.status_code == 202, response.text
        return response.json()

    def view(self, practice_id: int) -> dict:
        response = self.client.get(f"/api/sessions/{practice_id}")
        assert response.status_code == 200, response.text
        return response.json()

    def act(self, practice_id: int, expected: int = 202, **action) -> dict:
        response = self.client.post(f"/api/sessions/{practice_id}/actions", json=action)
        assert response.status_code == expected, response.text
        return response.json()

    def settle(self, practice_id: int, done) -> dict:
        """后台动作跑完之前一遍遍取状态，直到满足条件。"""
        deadline = time.monotonic() + 5
        while True:
            view = self.view(practice_id)
            if done(view) or time.monotonic() > deadline:
                return view
            time.sleep(0.01)


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


def test_the_session_view_carries_what_is_being_thought_right_now(app):
    """界面靠这一栏摆“在想……”：没人想的时候是空的。"""
    child = app.child()
    practice_id = app.start(child["id"])["session"]["id"]
    assert app.view(practice_id)["thinking"] == []


# ---------- 启动信息、知识地图 ----------


def test_boot_offers_six_difficulty_tiers_and_says_the_difficulty_orientation(client):
    subject = client.get("/api/meta/boot").json()["subjects"][0]
    assert subject["id"] == "math" and subject["orientation"]
    assert [tier["id"] for tier in subject["difficulty_tiers"]] == [1, 2, 3, 4, 5, 6]
    assert all(tier["name"] and tier["note"] for tier in subject["difficulty_tiers"])
    assert subject["difficulty_tiers"][-1]["name"] == "拔高拓展"
    assert subject["error_types"] and all(item["name"] for item in subject["error_types"])


def test_the_knowledge_map_can_be_browsed_searched_and_corrected(app):
    tree = app.client.get("/api/kb/tree").json()
    assert [grade["grade"] for grade in tree] == [6, 7, 8, 9, 10, 11, 12]
    chapters = tree[0]["chapters"]
    # 课本章号就是知识地图上的章号：六年级从衔接复习的第 0 章到第 9 章，四个年级连着排到第 33 章。
    assert [chapter["number"] for chapter in chapters] == list(range(10))
    assert [chapter["name"] for chapter in chapters][:2] == ["小学学过的数（衔接复习）", "有理数"]
    assert chapters[2]["label"] == "第 2 章 简单的代数式"
    assert sum(len(chapter["points"]) for chapter in chapters) == 52
    assert chapters[0]["points"][0] == {
        "id": "M6-0001",
        "name": "整数和整除的意义",
        "level": "理解",
        "tier_cap": 6,
        "edited": False,
    }

    found = app.client.get("/api/kb/kps", params={"q": "勾股"}).json()
    assert [row["id"] for row in found] == ["M8-0404"]
    by_id = app.client.get("/api/kb/kps", params={"q": "m11-0503"}).json()  # 编号不分大小写
    assert [row["id"] for row in by_id] == ["M11-0503"]
    only_six = app.client.get("/api/kb/kps", params={"grade": 6}).json()
    assert len(only_six) == 52 and all(row["grade"] == 6 for row in only_six)
    assert len(app.client.get("/api/kb/kps", params={"limit": 7}).json()) == 7

    detail = app.client.get("/api/kb/kps/M6-0302").json()
    assert detail["name"] == KP_NAME and (detail["level"], detail["tier_cap"]) == ("掌握", 6)
    assert detail["grade_label"] == "六年级（预备班）"
    assert detail["chapter"] == "第 3 章 一元一次方程"
    # 先修按课本顺序排，在前面的在前
    assert [row["id"] for row in detail["requires"]] == ["M6-0108", "M6-0206", "M6-0301"]
    assert detail["edited"] is False and detail["edited_at"] is None

    changed = app.client.patch("/api/kb/kps/M6-0302", json={"tier_cap": 3}).json()
    assert changed["tier_cap"] == 3 and changed["edited"] is True and changed["edited_at"]
    # 重新载入数据文件：家长改过的要求不动；名字没改过，照数据文件更新。这里只载数学。
    report = app.client.post("/api/kb/load", params={"subject": "math"}).json()
    assert report == {
        "created": 0,
        "updated": 230,
        "kept": 0,
        "prerequisites": 258,
        "retired": 0,
        "stranded": 0,
    }
    kept = app.client.get("/api/kb/kps/M6-0302").json()
    assert (kept["tier_cap"], kept["edited"], kept["name"]) == (3, True, KP_NAME)

    renamed = app.client.patch("/api/kb/kps/M6-0302", json={"name": "一元一次方程（家长核对）"})
    assert renamed.json()["name"] == "一元一次方程（家长核对）"
    report = app.client.post("/api/kb/load", params={"subject": "math"}).json()
    assert report == {
        "created": 0,
        "updated": 229,
        "kept": 1,
        "prerequisites": 258,
        "retired": 0,
        "stranded": 0,
    }
    detail = app.client.get("/api/kb/kps/M6-0302").json()
    assert (detail["name"], detail["tier_cap"]) == ("一元一次方程（家长核对）", 3)

    assert app.client.patch("/api/kb/kps/M6-0302", json={"name": "   "}).status_code == 422
    assert app.client.patch("/api/kb/kps/M6-0302", json={"requirement": "熟练"}).status_code == 422
    assert app.client.patch("/api/kb/kps/编的-1", json={"name": "x"}).status_code == 404
    assert app.client.get("/api/kb/kps/编的-1").status_code == 404

    meta = app.client.get("/api/kb/meta").json()
    assert meta["region"] == "上海" and meta["textbook"].startswith("沪教版")
    assert meta["sources"] and meta["edition_note"] and meta["orientation"]
    assert [tier["id"] for tier in meta["difficulty_tiers"]] == [1, 2, 3, 4, 5, 6]
    assert meta["levels"] == ["识记", "理解", "掌握", "运用"]


def test_a_lowered_ceiling_is_respected_by_the_next_practice(app):
    app.script(DRAFT, VERIFY, HELLO)
    child = app.child()
    app.client.patch("/api/kb/kps/M6-0302", json={"tier_cap": 2})
    # 这个知识点最高只练到第二档，起步的"综合应用"被压到第二档。
    assert app.start(child["id"])["item"]["tier"] == 2


# ---------- 文件 ----------


def test_a_photo_uploads_to_an_id_and_comes_back_as_a_jpeg(app):
    child = app.child()
    photo = app.photo(child["id"], kind="question_photo")
    assert photo["kind"] == "question_photo" and photo["url"] == f"/api/files/{photo['id']}"
    shown = app.client.get(photo["url"])
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "image/jpeg" and shown.content[:2] == b"\xff\xd8"
    stored = list((app.folder / "data" / "uploads").iterdir())
    assert len(stored) == 1 and stored[0].suffix == ".jpg"

    text = app.client.post(
        "/api/files",
        data={"student_id": str(child["id"])},
        files={"file": ("notes.txt", b"not a picture", "text/plain")},
    )
    assert text.status_code == 415 and "图片" in text.json()["detail"]
    unknown = app.client.post(
        "/api/files",
        data={"student_id": "99"},
        files={"file": ("a.png", b"\x89PNG", "image/png")},
    )
    assert unknown.status_code == 404
    wrong_kind = app.client.post(
        "/api/files",
        data={"student_id": str(child["id"]), "kind": "selfie"},
        files={"file": ("a.png", b"\x89PNG", "image/png")},
    )
    assert wrong_kind.status_code == 422
    assert app.client.get("/api/files/9999").status_code == 404


# ---------- 一次完整的练习 ----------


def test_a_whole_practice_over_http(app):
    child = app.child()
    student_id = child["id"]
    app.script(
        DRAFT,
        VERIFY,
        HELLO,
        hint(1),
        hint(2),
        grading_json(),
        KEEP_GOING,
        LEAK,
        KEEP_GOING,
        SUMMARY,
    )

    view = app.start(student_id)
    practice_id = view["session"]["id"]
    assert view["session"]["status"] == "active" and view["session"]["mode"] == "coach"
    assert view["student"]["name"] == "陈舟"
    assert view["student"]["grade_label"] == "六年级（预备班）"
    assert view["busy"] is False and view["confirmation"] is None
    assert [(step["name"], step["status"]) for step in view["runs"][0]["steps"]] == [
        ("question", "done"),
        ("greet", "done"),
    ]
    item = view["item"]
    assert item["status"] == "ready" and item["stem"] == "解方程 $3x+1=7$"
    assert item["tier"] == 3 and item["kp_names"] == [KP_NAME]  # 从综合应用起步
    assert item["solution_steps"] == [] and item["final_answer"] == ""  # 没点"看解答"不给
    assert view["turns"][0]["speaker"] == "coach" and view["turns"][0]["text"].startswith("今天")
    assert app.view(practice_id) == view  # 同一个状态随时能再取一遍

    # 提示一级一级解锁。
    view = app.act(practice_id, action="hint", level=1)
    assert view["item"]["max_hint_level"] == 1
    notes = [turn["text"] for turn in view["turns"] if turn["kind"] == "note"]
    assert notes == ["（你点了第 1 级提示）"]
    view = app.act(practice_id, action="hint", level=4)
    assert view["item"]["max_hint_level"] == 2  # 不能跳级
    assert view["item"]["viewed_solution"] is False

    # 打字交作业：最后一步的批语先不给，免得把答案漏出来。
    view = app.act(practice_id, action="submit", text="3×4=12\n12+2=15\n15")
    item = view["item"]
    assert item["status"] == "graded" and item["attempts"] == 1
    grading = item["grading"]
    assert grading["final_correct"] is False and grading["first_error_step"] == 2
    assert (grading["error_type"], grading["error_name"]) == ("operation", "运算失误")
    assert [step["issue"] for step in grading["steps"]] == [
        "",
        "加法算错了",
        "这一步还没到答案，再算一算。",
    ]
    assert item["can_reopen_reading"] is False

    # 教练说漏了答案：拦下，换成固定话术，记进决策日志。
    view = app.act(practice_id, action="say", text="这题也太难了")
    assert [turn["speaker"] for turn in view["turns"][-2:]] == ["student", "coach"]
    assert view["turns"][-1]["text"] in TRY_AGAIN

    decisions = app.client.get(
        "/api/decisions", params={"student_id": student_id, "status": "rewritten"}
    ).json()
    assert decisions["total"] == 1
    row = decisions["rows"][0]
    assert row["role"] == "教练" and row["status_label"] == "被改写"
    assert row["purpose"] and row["proposal"].startswith("{")
    assert any(text in row["final"] for text in TRY_AGAIN)
    assert row["changes"] and row["error"] == "" and row["session_id"] == practice_id
    setter = app.client.get("/api/decisions", params={"role": "出题员"}).json()
    assert setter["total"] == 1 and setter["rows"][0]["status"] == "accepted"
    everything = app.client.get("/api/decisions").json()
    assert everything["total"] == 8
    assert set(everything["statuses"]) == {
        "accepted",
        "rewritten",
        "fallback",
        "failed",
        "running",
    }
    assert app.client.get("/api/decisions", params={"student_id": "99"}).json()["total"] == 0

    # 看解答：参考解答和最后一步的批语这时才给。
    view = app.act(practice_id, action="view_solution")
    assert view["item"]["viewed_solution"] is True
    assert view["item"]["solution_steps"] == ["移项，得 $3x=6$", "两边同除以 3，得 $x=2$"]
    assert view["item"]["final_answer"] == "$x=2$"
    assert view["item"]["grading"]["steps"][-1]["issue"] == "受第 2 步影响"

    # 结束：小结进记忆，然后才能评价。
    view = app.client.post(f"/api/sessions/{practice_id}/end").json()
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "student"
    assert view["session"]["summary"]["what_practised"] == ["一元一次方程"]
    assert view["session"]["summary"]["stats"]["items"] == 1
    assert view["session"]["feedback_rating"] is None
    rated = app.client.post(f"/api/sessions/{practice_id}/feedback", json={"rating": 4})
    assert rated.status_code == 200 and rated.json() == {"ok": True}
    assert app.view(practice_id)["session"]["feedback_rating"] == 4
    too_big = app.client.post(f"/api/sessions/{practice_id}/feedback", json={"rating": 9})
    assert too_big.status_code == 422

    page = app.client.get(f"/api/students/{student_id}/memory").json()
    # 模型记的两条，加上"哪种讲法管用"里的一条。
    assert {row["text"]: row["kp_names"] for row in page["items"]} == {
        "移项时容易忘变号": [KP_NAME],
        "喜欢足球": [],
        "用天平讲移项，他一下就懂了": [KP_NAME],
    }
    assert page["kp_states"] == [
        {
            "kp_id": KP,
            "kp_name": KP_NAME,
            "subject": "math",
            "subject_name": "数学",
            "tier": 3,
            "attempts": 1,
            "correct": 0,
        }
    ]

    history = app.client.get("/api/sessions", params={"student_id": student_id}).json()
    assert [row["id"] for row in history] == [practice_id]
    assert history[0]["status"] == "ended" and history[0]["summary"]["next_suggestion"]
    other = app.child("陈溪")
    assert app.client.get("/api/sessions", params={"student_id": other["id"]}).json() == []
    assert app.client.get(f"/api/students/{other['id']}/memory").json() == {
        "items": [],
        "kp_states": [],
        "habits": [],
        "hidden": [],
    }
    # 练过的孩子：“他平时怎么做题”按科给，每条记忆带着是哪一科的。
    mine = app.client.get(f"/api/students/{student_id}/memory").json()
    assert [row["subject"] for row in mine["habits"]] == ["math"]
    assert mine["habits"][0]["lines"] and all(
        not line.startswith("-") for line in mine["habits"][0]["lines"]
    )
    assert all({"subject", "subject_name"} <= set(item) for item in mine["items"])


def test_actions_that_cannot_be_done_answer_with_a_plain_sentence(app):
    child = app.child()
    refused = app.client.post("/api/sessions", json={"student_id": child["id"], "kp_id": "编的-1"})
    assert refused.status_code == 409 and refused.json()["detail"] == "先选一个知识点"
    assert app.client.post("/api/sessions", json={"student_id": 99, "kp_id": KP}).status_code == 409
    assert app.client.get("/api/sessions/99").status_code == 404
    lost = app.client.post("/api/sessions/99/actions", json={"action": "say", "text": "你好"})
    assert lost.status_code == 409 and lost.json()["detail"] == "没有这次练习"
    assert app.client.post("/api/sessions/99/feedback", json={"rating": 3}).status_code == 404
    stranger = app.client.post(
        "/api/sessions", json={"student_id": child["id"], "kp_id": KP, "artifact_id": 99}
    )
    assert stranger.status_code == 409 and stranger.json()["detail"] == "这张照片不是这个学生的"

    app.script(DRAFT, VERIFY, HELLO, SUMMARY)
    practice_id = app.start(child["id"])["session"]["id"]
    empty = app.act(practice_id, expected=409, action="submit", text="   ")
    assert empty["detail"] == "拍一张照片，或者把过程打出来"
    app.client.post(f"/api/sessions/{practice_id}/end")
    ended = app.act(practice_id, expected=409, action="say", text="还在吗")
    assert ended["detail"] == "这次练习已经结束了"
    twice = app.client.post(f"/api/sessions/{practice_id}/end")
    assert twice.status_code == 409 and twice.json()["detail"] == "这次练习已经结束了"
    resumed = app.client.post(f"/api/sessions/{practice_id}/resume")
    assert resumed.status_code == 409 and resumed.json()["detail"] == "这次练习没有暂停"
    # 动作名不认识，或者提示等级越界，是请求本身写错了。
    assert (
        app.client.post(
            f"/api/sessions/{practice_id}/actions", json={"action": "teleport"}
        ).status_code
        == 422
    )


def test_a_session_the_child_walked_away_from_is_wrapped_up_after_two_hours(app, monkeypatch):
    """他常常直接关了网页，不点“结束”。离开满两小时，后台替他收尾：写小结、把值得记的记下来。"""
    child = app.child()
    app.script(DRAFT, VERIFY, HELLO, SUMMARY)
    practice_id = app.start(child["id"])["session"]["id"]
    engine = app.container.get_engine()
    clock = [utcnow()]
    monkeypatch.setattr(sessions, "utcnow", lambda: clock[0])

    def sweep() -> list[int]:
        return app.client.portal.call(engine.sweep_idle)

    # 才离开半小时：还在等他回来。
    clock[0] += timedelta(minutes=30)
    assert sweep() == [] and app.view(practice_id)["session"]["status"] == "active"
    clock[0] += timedelta(hours=2)
    assert sweep() == [practice_id]
    ended = app.view(practice_id)["session"]
    assert (ended["status"], ended["end_reason"]) == ("ended", "idle")
    assert ended["summary"]["what_practised"]
    assert sweep() == []


def test_only_the_time_the_child_was_actually_there_counts_as_practising(app, monkeypatch):
    """不设时长上限，也不按挂钟算：练习页开着过一夜再接着做，只算真在练的那几段。

    练习页开着的时候隔几秒报一声“还在”，页面切到后台报一声“走了”。两声之间隔得太久（走开、睡着），
    中间的不算。以前照“从开练到结束过了多久”算，开着页面睡一觉，一晚上都算成在练。
    """
    child = app.child()
    app.script(DRAFT, VERIFY, HELLO, SUMMARY)
    practice_id = app.start(child["id"])["session"]["id"]
    clock = [utcnow()]
    for module in (active, pipelines):
        monkeypatch.setattr(module, "utcnow", lambda: clock[0])

    def there(active_flag: bool) -> int:
        reply = app.client.post(
            f"/api/sessions/{practice_id}/presence", json={"active": active_flag}
        )
        assert reply.status_code == 200, reply.text
        return reply.json()["session"]["elapsed_seconds"]

    assert there(True) == 0
    clock[0] += timedelta(minutes=4)
    assert there(True) == 4 * 60
    # 页面切到后台十分钟：报过“走了”，回来接着练，这十分钟不算。
    assert there(False) == 4 * 60
    clock[0] += timedelta(minutes=10)
    assert there(True) == 4 * 60
    # 界面没来得及报“走了”电脑就睡着了：过一夜再回来，中间的不算，从回来的时候重新起。
    clock[0] += timedelta(hours=9, minutes=4)
    assert there(True) == 4 * 60
    clock[0] += timedelta(minutes=6)
    assert there(True) == 10 * 60
    # 做一个动作也算一声“还在”：做完一分钟再结束，这一分钟算上。
    clock[0] += timedelta(minutes=1)
    assert "limit_seconds" not in app.view(practice_id)["session"]
    app.client.post(f"/api/sessions/{practice_id}/end")
    ended = app.view(practice_id)
    assert ended["session"]["status"] == "ended"
    assert ended["session"]["elapsed_seconds"] == 11 * 60
    assert (
        app.client.post(f"/api/sessions/{practice_id}/actions", json={"action": "tick"}).status_code
        == 422
    )

    app.client.post(f"/api/sessions/{practice_id}/end")
    view = app.view(practice_id)
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "student"
    assert view["turns"][-1]["text"] == "今天的练习到这里，辛苦了。"


# ---------- 拍照 ----------

CLEAR_READING = js({"lines": ["3×4=12"], "unclear": []})


class Watching(ScriptedProvider):
    """回话前等一小会儿，记下最多有几个调用同时在等模型。"""

    def __init__(self, replies: list[str]) -> None:
        super().__init__(replies)
        self.waiting = 0
        self.together = 0

    async def chat(self, messages, **options):
        self.waiting += 1
        self.together = max(self.together, self.waiting)
        try:
            await asyncio.sleep(0.02)
            return await super().chat(messages, **options)
        finally:
            self.waiting -= 1


def test_a_photo_submission_waits_for_the_child_to_confirm_the_reading(app):
    child = app.child()
    student_id = child["id"]
    app.script(DRAFT, VERIFY, HELLO, UNCLEAR_READING, grading_json(), CORRECT, KEEP_GOING)
    practice_id = app.start(student_id)["session"]["id"]
    photo = app.photo(student_id)
    assert photo["kind"] == "work_photo"

    view = app.act(practice_id, action="submit", artifact_id=photo["id"])
    assert view["session"]["status"] == "waiting"
    assert view["session"]["waiting_for"] == "work_read"
    card = view["confirmation"]
    assert card["kind"] == "work_read" and card["payload"]["lines"] == ["3×4=1[看不清]"]
    assert card["payload"]["artifact_id"] == photo["id"]
    assert card["payload"]["reason"] == "unclear"  # 录入员标了看不清
    assert view["item"]["status"] == "grading"
    listed = app.client.get(
        "/api/confirmations", params={"student_id": student_id, "status": "pending"}
    ).json()
    assert [row["id"] for row in listed] == [card["id"]]
    assert listed[0]["session_id"] == practice_id and listed[0]["student_id"] == student_id
    assert (
        app.client.get(
            "/api/confirmations", params={"student_id": student_id, "status": "accepted"}
        ).json()
        == []
    )

    # 等确认的时候别的事做不了；确认要说清楚是哪一张。
    blocked = app.act(practice_id, expected=409, action="say", text="好了")
    assert blocked["detail"] == "先看一下确认卡"
    missing = app.client.post(f"/api/sessions/{practice_id}/actions", json={"action": "confirm"})
    assert missing.status_code == 422

    # 孩子把看不清的那一步改对了：按改过的文字重批。
    view = app.client.post(f"/api/confirmations/{card['id']}", json={"lines": ["3×4=12"]}).json()
    assert view["session"]["status"] == "active" and view["confirmation"] is None
    assert view["item"]["status"] == "graded"
    assert view["item"]["grading"]["final_correct"] is True
    assert view["item"]["can_reopen_reading"] is True
    handled = app.client.get("/api/confirmations", params={"student_id": student_id}).json()
    assert (handled[0]["status"], handled[0]["resolution"]) == (
        "edited",
        {"status": "edited", "lines": ["3×4=12"]},
    )
    # 一张卡只处理一次。
    assert app.client.post(f"/api/confirmations/{card['id']}", json={}).status_code == 409
    assert app.client.post("/api/confirmations/99", json={}).status_code == 404

    # "读错了？"：把上次的转写拿出来重看。说读错了，这道题退回去可以再交。
    view = app.act(practice_id, action="reopen_reading")
    assert view["session"]["status"] == "waiting" and view["item"]["status"] == "grading"
    again = view["confirmation"]
    assert again["payload"]["reason"] == "reopen" and again["payload"]["lines"] == ["3×4=12"]
    view = app.act(practice_id, action="confirm", confirmation_id=again["id"], status="rejected")
    assert view["session"]["status"] == "active" and view["item"]["status"] == "ready"
    assert view["item"]["attempts"] == 1 and view["item"]["can_reopen_reading"] is False


def test_the_reader_and_the_grader_look_at_the_photo_at_the_same_time(tmp_path):
    """拍照交的：录入员和批改员同时看图。以前先读完再批，白等录入员那几秒。"""
    app = App(tmp_path)
    try:
        watching = Watching([])
        app.provider = app.container.llm = watching
        app.container.engine = None  # 引擎握着旧的模型接口，换了要重建
        child = app.child()
        app.script(DRAFT, VERIFY, HELLO, CLEAR_READING, CORRECT, KEEP_GOING)
        practice_id = app.start(child["id"])["session"]["id"]
        photo = app.photo(child["id"])

        view = app.act(practice_id, action="submit", artifact_id=photo["id"])
        assert view["item"]["status"] == "graded"
        assert view["item"]["grading"]["final_correct"] is True
        assert watching.together == 2  # 读图和批改同时在等模型回话
    finally:
        app.close()


def test_a_photographed_question_is_read_confirmed_and_practised(app):
    child = app.child("陈溪")
    student_id = child["id"]
    app.script(
        read_stem("解方程 $2x=3$"),
        TAG,
        VERIFY,
        HELLO,
        read_stem("解方程 $5x=1$"),
        TAG,
        VERIFY,
        HELLO,
    )
    photo = app.photo(student_id, kind="question_photo")

    view = app.start(student_id, artifact_id=photo["id"])
    practice_id = view["session"]["id"]
    assert view["session"]["mode"] == "photo" and view["session"]["status"] == "waiting"
    assert view["session"]["waiting_for"] == "question_read"
    card = view["confirmation"]
    assert card["kind"] == "question_read" and card["payload"]["stem"] == "解方程 $2x=3$"
    assert card["payload"]["artifact_id"] == photo["id"]
    assert card["payload"]["kp_ids"] == [KP]  # 确认之前标注员已经挂好知识点

    view = app.act(practice_id, action="confirm", confirmation_id=card["id"])
    assert view["session"]["status"] == "active" and view["confirmation"] is None
    assert view["item"]["status"] == "ready" and view["item"]["kp_names"] == [KP_NAME]
    assert view["item"]["solution_steps"] == []  # 自己拍的题，解答同样要等"看解答"
    assert view["turns"][-1]["speaker"] == "coach"
    # 自己拍的题不进公共题库。
    assert app.client.get("/api/questions").json() == {"rows": [], "total": 0}

    # 练到一半，再拍一道。
    app.act(practice_id, action="next_question")
    second = app.photo(student_id, kind="question_photo")
    view = app.act(practice_id, action="add_own_question", artifact_id=second["id"])
    assert view["session"]["status"] == "waiting"
    assert view["confirmation"]["payload"]["artifact_id"] == second["id"]
    assert view["confirmation"]["payload"]["stem"] == "解方程 $5x=1$"
    view = app.act(practice_id, action="confirm", confirmation_id=view["confirmation"]["id"])
    assert view["item"]["position"] == 2 and view["item"]["stem"] == "解方程 $5x=1$"

    # 教练出题的那次不能塞自己的照片进来；一个孩子的照片另一个孩子也用不了。
    other = app.child()
    app.script(DRAFT, VERIFY, HELLO)
    coached = app.start(other["id"])["session"]["id"]
    assert app.view(coached)["item"]["status"] == "ready"
    stranger = app.photo(other["id"], kind="question_photo")
    refused = app.act(coached, expected=409, action="add_own_question", artifact_id=stranger["id"])
    assert refused["detail"] == "这次练习是教练出题的"
    not_mine = app.act(coached, expected=409, action="submit", artifact_id=second["id"])
    assert not_mine["detail"] == "这张照片不是这个学生的"


def test_a_question_the_child_says_was_misread_can_be_typed_out(app):
    child = app.child()
    student_id = child["id"]
    blank = js({"stem": "", "has_figure": False, "figure_note": "", "unclear": ["没读出题目"]})
    app.script(blank, TAG, VERIFY, HELLO)
    view = app.start(student_id, artifact_id=app.photo(student_id, "question_photo")["id"])
    practice_id = view["session"]["id"]
    assert view["confirmation"]["payload"]["stem"] == ""
    assert view["turns"][-1]["text"] == "这张图我没读清楚，你把内容打一遍好吗？"

    empty = app.act(
        practice_id, expected=409, action="confirm", confirmation_id=view["confirmation"]["id"]
    )
    assert empty["detail"] == "题目不能是空的"
    view = app.act(
        practice_id,
        action="confirm",
        confirmation_id=view["confirmation"]["id"],
        stem="解方程 $4x=1$",
    )
    assert view["item"]["stem"] == "解方程 $4x=1$" and view["item"]["status"] == "ready"


# ---------- 后台跑、中断、收尾 ----------


def test_actions_run_in_the_background_and_the_view_says_so(tmp_path):
    slow = App(tmp_path / "slow", inline=False, slow=True)
    try:
        slow.script(DRAFT, VERIFY, HELLO, KEEP_GOING)
        child = slow.child()
        first = slow.start(child["id"])
        practice_id = first["session"]["id"]
        assert first["session"]["status"] == "active" and first["busy"] is True
        assert first["item"]["status"] == "preparing"
        assert first["runs"][0]["status"] == "running"
        too_soon = slow.client.post(
            f"/api/sessions/{practice_id}/actions", json={"action": "hint", "level": 1}
        )
        assert too_soon.status_code == 409
        assert too_soon.json()["detail"] == "还在准备题目，稍等一下。"

        view = slow.settle(practice_id, lambda state: not state["busy"])
        assert view["item"]["status"] == "ready" and view["item"]["stem"] == "解方程 $3x+1=7$"
        assert [run["status"] for run in view["runs"]] == ["done"]

        told = slow.act(practice_id, action="say", text="你好")
        assert told["turns"][-1]["speaker"] == "student"  # 话记下了，教练还在想
        view = slow.settle(practice_id, lambda state: state["turns"][-1]["speaker"] == "coach")
        assert view["turns"][-1]["text"] == "第 1 步再检查一下。"

        slow.script(SUMMARY)
        slow.client.post(f"/api/sessions/{practice_id}/end")
        view = slow.settle(practice_id, lambda state: state["session"]["status"] == "ended")
        assert view["session"]["end_reason"] == "student"
    finally:
        slow.close()


def test_starting_a_new_practice_closes_the_one_left_open(app):
    child = app.child()
    app.script(DRAFT, VERIFY, HELLO, SUMMARY, DRAFT, VERIFY, HELLO)
    first = app.start(child["id"])["session"]["id"]
    second = app.start(child["id"])["session"]["id"]
    old = app.view(first)
    assert old["session"]["status"] == "ended" and old["session"]["end_reason"] == "replaced"
    assert old["session"]["summary"]["what_practised"] == ["一元一次方程"]
    assert app.view(second)["item"]["status"] == "ready"
    history = app.client.get("/api/sessions", params={"student_id": child["id"]}).json()
    assert [row["id"] for row in history] == [second, first] and history[1]["summary"]
    # 第二次不用等收尾：收尾占的是第 4 次调用，第二次练习从第 5 次接着来。
    assert [schemas for schemas in app.provider.schemas_seen[3:5]] == [
        "SessionSummary",
        "DraftQuestion",
    ]


def test_a_flow_cut_off_by_closing_the_app_is_put_back_on_the_next_start(tmp_path):
    first = App(tmp_path)
    child = first.child()
    other = first.child("陈溪")
    first.script(DRAFT, VERIFY, HELLO, read_stem("解方程 $2x=3$"))
    practice_id = first.start(child["id"])["session"]["id"]
    photo = first.photo(other["id"], "question_photo")
    waiting_id = first.start(other["id"], artifact_id=photo["id"])["session"]["id"]

    # 应用在出下一题的途中被关掉：流水线和一次模型调用停在"在跑"。
    with first.container.db.session() as db:
        practice = get_session(db, practice_id)
        current_item(db, practice).status = "preparing"
        start_run(
            db,
            kind="prepare_coach_item",
            steps=("question", "greet"),
            practice=practice,
            context={},
        )
        db.add(
            DecisionRow(
                student_id=child["id"],
                session_id=practice_id,
                purpose="next_turn",
                role="教练",
                status=invoke.RUNNING,
            )
        )
        db.commit()
    first.close()

    again = App(tmp_path)
    try:
        view = again.view(practice_id)
        assert view["session"]["status"] == "active" and view["busy"] is False
        assert view["item"] is None  # 出到一半的题作废
        assert view["turns"][-1]["text"] == "刚才出了点问题，不是你的错。我们再试一次。"
        assert [(run["status"], run["error"]) for run in view["runs"]] == [
            ("done", ""),
            ("failed", "应用关闭时中断"),
        ]
        cut_off = again.client.get("/api/decisions", params={"status": "failed"}).json()["rows"]
        assert [row["error"] for row in cut_off] == ["应用关闭时中断"]
        # 等确认卡的那次没在跑，照旧等着。
        still = again.view(waiting_id)
        assert still["session"]["status"] == "waiting"
        assert still["confirmation"]["kind"] == "question_read"

        # 接着练：换一题就是重新出。
        again.script(DRAFT, VERIFY, HELLO)
        view = again.act(practice_id, action="next_question")
        assert view["item"]["status"] == "ready" and view["item"]["position"] == 2
    finally:
        again.close()


def test_a_child_can_come_back_for_more_however_much_they_practised_today(app):
    """档案上每天排 10 分钟：练满了再来，照开。排计划的量不是硬上限。"""
    child = app.child(daily_limit_minutes=10)
    app.script(DRAFT, VERIFY, HELLO, SUMMARY)
    practice_id = app.start(child["id"])["session"]["id"]
    app.client.post(f"/api/sessions/{practice_id}/end")

    # 过了一阵又来。上次练了十分钟，早超过了档案上的量。
    with app.container.db.session() as db:
        get_session(db, practice_id).elapsed_seconds = 10 * 60
        db.commit()
    app.script(DRAFT, VERIFY, HELLO)
    again = app.client.post("/api/sessions", json={"student_id": child["id"], "kp_id": KP})
    assert again.status_code == 202, again.text
    view = again.json()
    assert view["session"]["status"] == "active" and view["session"]["id"] != practice_id


# ---------- 家长这边 ----------


def test_the_question_bank_can_be_checked_and_a_bad_question_retired(app):
    child = app.child()
    app.script(DRAFT, VERIFY, HELLO, SUMMARY, DRAFT, VERIFY, HELLO)
    first = app.start(child["id"])["session"]["id"]
    bank = app.client.get("/api/questions").json()
    assert bank["total"] == 1
    question = bank["rows"][0]
    assert question["kp_ids"] == [KP] and question["kp_names"] == [KP_NAME]
    assert (question["difficulty_tier"], question["status"], question["times_used"]) == (
        3,
        "active",
        0,  # 这次是现出的，还没从题库里取用过
    )
    assert question["stem"] == "解方程 $3x+1=7$" and question["solution_steps"]
    assert app.client.get("/api/questions", params={"kp_id": KP}).json()["total"] == 1
    assert app.client.get("/api/questions", params={"kp_id": "M6-0301"}).json()["total"] == 0

    app.client.post(f"/api/questions/{question['id']}/retire", json={"reason": "这道题超出进度"})
    retired = app.client.get("/api/questions", params={"status": "retired"}).json()
    assert retired["total"] == 1 and retired["rows"][0]["retired_reason"] == "这道题超出进度"
    assert app.client.get("/api/questions", params={"status": "active"}).json()["total"] == 0
    assert app.client.post("/api/questions/99/retire", json={}).status_code == 404

    # 下架的题不再出：下一次练习要出题员重新出一道。
    app.client.post(f"/api/sessions/{first}/end")
    second = app.start(child["id"])["session"]["id"]
    assert app.view(second)["item"]["status"] == "ready"
    bank = app.client.get("/api/questions").json()
    assert [row["status"] for row in bank["rows"]] == ["active", "retired"]
    assert [row["times_used"] for row in bank["rows"]] == [0, 0]


def test_a_parent_can_add_correct_and_remove_a_memory(app):
    child = app.child()
    student_id = child["id"]
    added = app.client.post(
        "/api/memory", json={"student_id": student_id, "kind": "preference", "text": "喜欢足球"}
    )
    assert added.status_code == 201 and added.json()["id"]
    linked = app.client.post(
        "/api/memory", json={"student_id": student_id, "text": "移项容易忘变号", "kp_ids": [KP]}
    ).json()

    page = app.client.get(f"/api/students/{student_id}/memory").json()
    assert {row["id"]: (row["text"], row["kp_names"]) for row in page["items"]} == {
        added.json()["id"]: ("喜欢足球", []),
        linked["id"]: ("移项容易忘变号", [KP_NAME]),
    }
    # 页面上“改”了保存：说法、学科、知识点三样一起发过来（挂着知识点的时候学科留空）。
    edited = app.client.patch(
        f"/api/memory/{linked['id']}",
        json={"text": "移项时容易忘变号", "subject": "", "kp_ids": [KP]},
    )
    assert edited.status_code == 200
    assert (edited.json()["id"], edited.json()["text"]) == (linked["id"], "移项时容易忘变号")
    assert edited.json()["subject"] == "math"  # 挂着数学的知识点，就是数学的
    assert edited.json()["kp_ids"] == [KP]
    # 不挂知识点的，可以改成算哪一科的；也可以改成只换类别。
    sorted_ = app.client.patch(
        f"/api/memory/{added.json()['id']}",
        json={"text": "喜欢足球", "subject": "math", "kind": "preference", "kp_ids": []},
    )
    assert (sorted_.status_code, sorted_.json()["subject"]) == (200, "math")
    unknown = app.client.patch(
        f"/api/memory/{linked['id']}", json={"text": "x", "subject": "没有这一科"}
    )
    assert unknown.status_code == 422
    assert app.client.delete(f"/api/memory/{added.json()['id']}").status_code == 204
    left = app.client.get(f"/api/students/{student_id}/memory").json()["items"]
    assert [row["text"] for row in left] == ["移项时容易忘变号"]
    # 收起来的说得出原因，能恢复。
    page = f"/api/students/{student_id}/memory"
    gone = app.client.get(page).json()["hidden"]
    assert [(row["id"], row["hidden_why"]) for row in gone] == [
        (added.json()["id"], "家长觉得这条不对，收起来了")
    ]
    back = app.client.post(f"/api/memory/{added.json()['id']}/restore")
    assert back.status_code == 200 and back.json()["text"] == "喜欢足球"
    assert app.client.get(page).json()["hidden"] == []
    assert app.client.post(f"/api/memory/{added.json()['id']}/restore").status_code == 404
    # 可以说是哪一科的，带个有效期；没有的科不收。
    short = app.client.post(
        "/api/memory",
        json={
            "student_id": student_id,
            "text": "英语作文喜欢用从句",
            "subject": "english",
            "expires": "仅本周",
        },
    )
    assert short.status_code == 201 and short.json()["subject"] == "english"
    newest = app.client.get(page).json()["items"][0]
    assert newest["text"] == "英语作文喜欢用从句" and newest["expires_at"]
    assert (
        app.client.post(
            "/api/memory", json={"student_id": student_id, "text": "x", "subject": "没有这一科"}
        ).status_code
        == 422
    )
    # 另一个孩子看不到。
    other = app.child("陈溪")
    assert app.client.get(f"/api/students/{other['id']}/memory").json()["items"] == []

    assert app.client.get("/api/students/99/memory").status_code == 404
    assert app.client.post("/api/memory", json={"student_id": 99, "text": "x"}).status_code == 404
    assert app.client.patch("/api/memory/99", json={"text": "x"}).status_code == 404
    assert app.client.delete("/api/memory/99").status_code == 404
    assert (
        app.client.post("/api/memory", json={"student_id": student_id, "text": " "}).status_code
        == 422
    )


def test_a_child_can_ask_for_a_harder_or_easier_question(app):
    child = app.child()
    app.script(*[DRAFT, VERIFY, HELLO] * 5)  # 开一次，再换四次
    practice_id = app.start(child["id"])["session"]["id"]
    # 一句"太难"或"太简单"动一档，由代码执行。
    assert app.act(practice_id, action="next_question", direction="harder")["item"]["tier"] == 4
    assert app.act(practice_id, action="next_question", direction="easier")["item"]["tier"] == 3
    assert app.act(practice_id, action="next_question", direction="easier")["item"]["tier"] == 2
    app.client.patch("/api/kb/kps/M6-0302", json={"tier_cap": 2})
    # 这个知识点最高到第二档：再要难的也停在第二档。
    app.act(practice_id, expected=422, action="next_question", direction="sideways")
    assert app.act(practice_id, action="next_question", direction="harder")["item"]["tier"] == 2


def test_a_brought_question_gets_its_figure_while_the_coach_talks(app):
    """解题辅导：题解出来以后图在后台画，教练不等它；画好了页面上取得到。"""
    child = app.child("陈溪")
    student_id = child["id"]
    app.script(
        js({"stem": "如图，AB=AC", "has_figure": True, "figure_note": "等腰三角形", "unclear": []}),
        TAG,
        js(
            {
                "verdict": "pass",
                "reasons": [],
                "solution_steps": ["略"],
                "final_answer": "略",
                "figure": "both",
            }
        ),
        HELLO,
        DRAWN,
        js(
            {
                "verdict": "pass",
                "reasons": [],
                "solution_steps": [],
                "final_answer": "",
                "figure_problem": "",
            }
        ),
    )
    view = app.start(student_id, artifact_id=app.photo(student_id, "question_photo")["id"])
    practice_id = view["session"]["id"]
    view = app.act(practice_id, action="confirm", confirmation_id=view["confirmation"]["id"])
    assert view["session"]["status"] == "active" and view["turns"][-1]["speaker"] == "coach"
    figure = view["item"]["figure"]
    assert figure is None or figure["state"] in ("drawing", "ready")  # 画的时候说一声，画好了换样
    view = app.settle(
        practice_id, lambda found: (found["item"]["figure"] or {}).get("state") == "ready"
    )
    figure, item_id = view["item"]["figure"], view["item"]["id"]
    assert figure["where"] == "item" and figure["item_id"] == item_id
    assert "/figures/" not in view["item"]["stem"]  # 题目图摆在对话框里，不塞进题目文字
    got = app.client.get(f"/api/items/{item_id}/figures/question.svg")
    assert got.status_code == 200 and got.text.startswith("<svg")
    assert app.client.get(f"/api/items/{item_id}/figures/solution.svg").status_code == 200
    assert app.client.get(f"/api/items/{item_id}/figures/solution-1.svg").status_code == 200
    assert app.client.get(f"/api/items/{item_id}/figures/nope.svg").status_code == 404
    assert app.client.get("/api/items/9999/figures/question.svg").status_code == 404
