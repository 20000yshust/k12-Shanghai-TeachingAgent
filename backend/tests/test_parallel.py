# 作者: Niles Yang，商用必究
"""解题辅导并行：一道题一个标签，随时再录一道（0.5.0）。

两道题同时跑的时候谁先谁后说不准，按到达次序对号的剧本没法用：这里的模型按岗位回话，
每个岗位一份剧本，各按各的先后对号。
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.db.models import Artifact, ArtifactKind, PracticeSession
from app.harness import sessions
from app.llm.scripted import ScriptedProvider
from app.llm.types import ChatResult, Usage
from app.llm.usage import utcnow
from tests.test_api_practice import DRAFT, HELLO, SUMMARY, TAG, VERIFY, App, read_stem
from tests.test_drawing_flow import CHECKED, DRAWN, STEM, solved
from tests.test_engine import js
from tests.test_help import source_page
from tests.test_papers import locate

# 每个岗位要模型交的 JSON 叫什么（模型那边只看得到这个，看不到岗位说明）。
SCHEMAS = {
    "QuestionTag": "tagger",
    "Verification": "verifier",
    "FigureChecked": "verifier",  # 核对画好的图
    "CoachTurn": "tutor",
    "Figure": "draftsman",
    "GradingResult": "grader",
    "SessionSummary": "memory",
    "TranscribedQuestion": "reader",
    "TranscribedWork": "reader",
    "PaperBox": "reader",
}


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


EXPLAIN = js({"reply": "两边同除以 2，得 $x=3$。", "next_action": "explain"})
HEADS = [
    ("你是标注员", "tagger"),
    ("你是解题员", "solver"),
    ("你是画图员", "draftsman"),
    ("你是录入员", "reader"),
    ("你是验题员", "verifier"),
    ("你是批改员", "grader"),
    ("你是记忆管理员", "memory"),
]


class ByRole(ScriptedProvider):
    """按岗位回话的模型。hold 里的岗位每次都等到放行才回话，用来演一个还在想的解题员。"""

    def __init__(self, replies: dict[str, list[str]], *, hold: str = "") -> None:
        super().__init__([])
        self.replies = replies
        self.held: set[str] = {hold} if hold else set()
        self.calls: list[str] = []

    def release(self, role: str) -> None:
        self.held.discard(role)

    def role_of(self, messages, options) -> str:
        role = SCHEMAS.get(getattr(options.get("json_format"), "name", ""), "other")
        if role == "verifier" and "## 年级" in str(messages[-1].get("content")):
            return "solver"  # 解题员和核对图的验题员交的是同一种 JSON，靠问的话分开
        return role

    async def chat(self, messages, **options) -> ChatResult:
        role = self.role_of(messages, options)
        self.calls.append(role)
        mine = self.calls.count(role) - 1
        while role in self.held:
            await asyncio.sleep(0.005)
        script = self.replies[role]
        self.seen.append(messages)
        self.thinking_seen.append(options.get("thinking"))
        self.schemas_seen.append("")
        return ChatResult(
            content=script[min(mine, len(script) - 1)],
            usage=Usage(input_tokens=10, output_tokens=5),
            model="by_role",
        )

    def arrived(self, role: str, times: int = 1) -> bool:
        return self.calls.count(role) >= times


def parallel_app(folder, replies: dict[str, list[str]], *, hold: str = "") -> tuple[App, ByRole]:
    """动作在后台跑的应用，模型按岗位回话。"""
    app = App(folder, inline=False)
    app.provider = ByRole(replies, hold=hold)
    app.container.llm = app.provider
    # 引擎开头就建好了、手里拿着原先那个模型：让它带着新的重建一个。
    app.container.engine = None
    return app, app.provider


def wait_until(condition) -> None:
    """等到条件成立，最多等五秒。"""
    deadline = time.monotonic() + 5
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("等了五秒也没等到")
        time.sleep(0.005)


def tabs_of(app: App, student_id: int) -> list[dict]:
    response = app.client.get("/api/help/tabs", params={"student_id": student_id})
    assert response.status_code == 200, response.text
    return response.json()["tabs"]


def typed(app: App, student_id: int, text: str) -> int:
    """打字录一道题，回这次练习的编号。"""
    return app.start(student_id, kp_id="", text=text)["session"]["id"]


def ready(state: dict) -> bool:
    return state["item"]["status"] == "ready"


def test_a_second_question_can_be_brought_in_while_the_first_is_still_being_solved(tmp_path):
    """解题员想一道题要好几分钟。这会儿再去录一道，两道各解各的：谁也不等谁，谁也不挤掉谁。"""
    app, model = parallel_app(
        tmp_path,
        {"tagger": [TAG, TAG], "solver": [VERIFY, VERIFY], "tutor": [HELLO, HELLO, EXPLAIN]},
        hold="solver",
    )
    try:
        child = app.child()["id"]
        first = typed(app, child, "解方程 $2x=3$")
        wait_until(lambda: model.arrived("solver"))
        assert [(tab["title"], tab["stage"]) for tab in tabs_of(app, child)] == [
            ("解方程 2x=3", "solving")
        ]
        # 第一道还在解：第二道照样录得进去，标注、解题都照常走。
        second = typed(app, child, "解方程 $5x=1$")
        wait_until(lambda: model.arrived("solver", 2))
        assert model.calls.count("tagger") == 2
        assert [
            (tab["id"], tab["title"], tab["stage"], tab["awaiting"], tab["figure"])
            for tab in tabs_of(app, child)
        ] == [
            (first, "解方程 2x=3", "solving", False, None),
            (second, "解方程 5x=1", "solving", False, None),
        ]
        old = app.view(first)["session"]
        assert old["status"] == "active" and not old["end_reason"]  # 没被挤掉
        # 解题员放行：两道各各讲完，标签上先录的在前。
        model.release("solver")
        assert app.settle(first, ready)["item"]["stem"] == "解方程 $2x=3$"
        assert app.settle(second, ready)["item"]["stem"] == "解方程 $5x=1$"
        assert [(tab["stage"], tab["awaiting"]) for tab in tabs_of(app, child)] == [
            ("ready", True),
            ("ready", True),
        ]
        # 在第一道上说话：只有第一道的标签变成“教练在想”，第二道照旧等着他回话。
        model.held.add("tutor")
        app.act(first, action="say", text="我看看")
        assert [tab["awaiting"] for tab in tabs_of(app, child)] == [False, True]
        model.release("tutor")
        said = app.settle(first, lambda state: state["turns"][-1]["speaker"] == "coach")
        assert said["turns"][-2]["text"] == "我看看"  # 回的是他刚说的这句
        assert [tab["awaiting"] for tab in tabs_of(app, child)] == [True, True]
        # 两道各是各的一次辅导，练习记录里各算一次。
        history = app.client.get("/api/sessions", params={"student_id": child}).json()
        assert [row["id"] for row in history] == [second, first]
        assert [row["mode"] for row in history] == ["photo", "photo"]
    finally:
        model.held.clear()
        app.close()


def test_a_tab_says_when_its_figure_is_still_being_drawn(tmp_path):
    """题解完了、教练开口了，图还在后台画：标签上写着，免得他以为这道题没有图。"""
    app, model = parallel_app(
        tmp_path,
        {
            "tagger": [TAG],
            "solver": [solved("both")],
            "tutor": [HELLO],
            "draftsman": [DRAWN],
            "verifier": [CHECKED],
        },
        hold="draftsman",
    )
    try:
        child = app.child()["id"]
        first = typed(app, child, STEM)
        wait_until(lambda: model.arrived("draftsman"))
        [tab] = tabs_of(app, child)
        assert (tab["stage"], tab["figure"], tab["awaiting"]) == ("ready", "drawing", True)
        model.release("draftsman")
        drawn = app.settle(
            first, lambda state: (state["item"]["figure"] or {}).get("state") == "ready"
        )
        assert drawn["item"]["figure"]["need"] == "both"
        [tab] = tabs_of(app, child)
        assert (tab["stage"], tab["figure"]) == ("ready", None)
    finally:
        model.held.clear()
        app.close()


def test_each_tab_says_what_its_question_is_waiting_for(tmp_path):
    """标签上的小标照它走：拍来的题先读题、等他确认、解题、可以讲了；他一说话就不写“等你回话”。"""
    app, model = parallel_app(
        tmp_path,
        {
            "reader": [read_stem("解方程 $2x=3$")],
            "tagger": [TAG],
            "solver": [VERIFY],
            "tutor": [HELLO, EXPLAIN],
        },
        hold="reader",
    )
    try:
        child = app.child()["id"]
        response = app.client.post(
            "/api/sessions",
            json={
                "student_id": child,
                "kp_id": "",
                "artifact_id": app.photo(child, "question_photo")["id"],
            },
        )
        assert response.status_code == 202, response.text
        practice_id = response.json()["session"]["id"]
        wait_until(lambda: model.arrived("reader"))
        assert [(tab["title"], tab["stage"]) for tab in tabs_of(app, child)] == [
            ("新的一道题", "reading")
        ]
        model.held.add("solver")
        model.release("reader")
        view = app.settle(practice_id, lambda state: state["confirmation"] is not None)
        [(title, stage, awaiting)] = [
            (tab["title"], tab["stage"], tab["awaiting"]) for tab in tabs_of(app, child)
        ]
        assert (title, stage, awaiting) == ("解方程 2x=3", "confirming", False)
        app.act(
            practice_id,
            action="confirm",
            confirmation_id=view["confirmation"]["id"],
            status="accepted",
        )
        wait_until(lambda: model.arrived("solver"))
        assert tabs_of(app, child)[0]["stage"] == "solving"
        model.release("solver")
        app.settle(practice_id, ready)
        assert tabs_of(app, child)[0]["awaiting"] is True
        model.held.add("tutor")
        app.act(practice_id, action="say", text="我不会")
        assert tabs_of(app, child)[0]["awaiting"] is False  # 教练在想
        model.release("tutor")
        app.settle(practice_id, lambda state: state["turns"][-1]["speaker"] == "coach")
        assert tabs_of(app, child)[0]["awaiting"] is True
        # 没有这个学生：404。
        assert app.client.get("/api/help/tabs", params={"student_id": 999}).status_code == 404
    finally:
        model.held.clear()
        app.close()


def test_a_student_with_no_open_questions_has_no_tabs(app: App):
    child = app.child()["id"]
    assert tabs_of(app, child) == []
    app.script(TAG, VERIFY, HELLO, SUMMARY)
    practice_id = typed(app, child, "解方程 $2x=3$")
    app.client.post(f"/api/sessions/{practice_id}/end")
    # 讲完收掉的不再占标签。
    assert app.view(practice_id)["session"]["status"] == "ended"
    assert tabs_of(app, child) == []
    other = app.child("陈溪")["id"]
    assert tabs_of(app, other) == []


def test_going_to_practise_leaves_the_open_questions_alone(app: App):
    """去练习页练教练出的题：开着的几道题留着。练习自己还是一次只练一次。"""
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, TAG, VERIFY, HELLO)
    first = typed(app, child, "解方程 $2x=3$")
    second = typed(app, child, "解方程 $5x=1$")
    app.script(DRAFT, VERIFY, HELLO)
    third = app.start(child)["session"]["id"]
    assert app.view(first)["session"]["status"] == "active"
    assert app.view(second)["session"]["status"] == "active"
    assert [tab["id"] for tab in tabs_of(app, child)] == [first, second]
    # 再开一次练习：上一次练习照旧收掉，开着的题不动。
    app.script(SUMMARY, DRAFT, VERIFY, HELLO)
    app.start(child)
    old = app.view(third)["session"]
    assert old["status"] == "ended" and old["end_reason"] == "replaced"
    assert [tab["id"] for tab in tabs_of(app, child)] == [first, second]


def test_open_questions_are_only_wrapped_up_when_the_child_left_all_of_them(app: App, monkeypatch):
    """他在一道上聊得久，另外几道不能被当成走了收掉；全都太久没动静才一起收。"""
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, TAG, VERIFY, HELLO)
    first = typed(app, child, "解方程 $2x=3$")
    second = typed(app, child, "解方程 $5x=1$")
    engine = app.container.get_engine()
    clock = [utcnow()]
    monkeypatch.setattr(sessions, "utcnow", lambda: clock[0])

    def sweep() -> list[int]:
        return app.client.portal.call(engine.sweep_idle)

    def came_back(practice_id: int, minutes_ago: int) -> None:
        with app.container.db.session() as db:
            db.execute(
                update(PracticeSession)
                .where(PracticeSession.id == practice_id)
                .values(updated_at=clock[0] - timedelta(minutes=minutes_ago), active_since=None)
            )
            db.commit()

    # 两个半钟头过去了：第一道早该收，可他一刻钟前还在第二道上，两道都留着。
    clock[0] += timedelta(hours=2, minutes=30)
    came_back(second, 15)
    assert sweep() == []
    assert app.view(first)["session"]["status"] == "active"
    assert app.view(second)["session"]["status"] == "active"
    # 又过了三个钟头，哪道都没动静：一起收。
    clock[0] += timedelta(hours=3)
    app.script(SUMMARY, SUMMARY)
    assert sweep() == [first, second]
    for practice_id in (first, second):
        ended = app.view(practice_id)["session"]
        assert (ended["status"], ended["end_reason"]) == ("ended", "idle")
    assert tabs_of(app, child) == []


def test_the_same_page_can_be_picked_from_twice(app: App):
    """一页上先后挑两道题：以前第二道会把第一道的出处抢走，现在各留一份（指着同一个文件）。"""
    elder = app.child()["id"]
    page = source_page(app, elder)
    app.script(
        locate(104, 318),
        read_stem("解方程 $2x=3$"),
        TAG,
        VERIFY,
        HELLO,
        locate(104, 318),
        read_stem("解方程 $5x=1$"),
        TAG,
        VERIFY,
        HELLO,
    )

    def pick(number: str, head: str) -> dict:
        response = app.client.post(
            "/api/help/start",
            json={
                "student_id": elder,
                "artifact_id": page["id"],
                "box": [60, 100, 950, 320],
                "number": number,
                "head": head,
            },
        )
        assert response.status_code == 202, response.text
        return response.json()

    def accept(view: dict) -> dict:
        return app.act(
            view["session"]["id"],
            action="confirm",
            confirmation_id=view["confirmation"]["id"],
            status="accepted",
        )

    first = accept(pick("1", "解方程 $2x=3$"))
    second = accept(pick("2", "解方程 $5x=1$"))
    assert first["item"]["from_page"] is True and second["item"]["from_page"] is True
    first_id, second_id = first["session"]["id"], second["session"]["id"]
    with app.container.db.session() as db:
        pages = db.scalars(
            select(Artifact).where(Artifact.kind == ArtifactKind.SOURCE_PAGE).order_by(Artifact.id)
        ).all()
        assert [(row.id, row.session_id) for row in pages][:1] == [(page["id"], first_id)]
        assert pages[1].id != page["id"] and pages[1].session_id == second_id
        assert pages[0].path == pages[1].path  # 同一个文件，两行记录
        assert [row.transcription["number"] for row in pages] == ["1", "2"]
    # 第一道的出处没被抢走；标签上各叫各的题号。
    assert app.view(first_id)["item"]["from_page"] is True
    assert [(tab["title"], tab["stage"]) for tab in tabs_of(app, elder)] == [
        ("第1题", "ready"),
        ("第2题", "ready"),
    ]


def test_a_tab_is_named_after_the_question_number_without_its_full_stop(app: App):
    """录入员读出来的题号常带句点（“27.”）：标签上写“第27题”，不是“第27.题”。"""
    elder = app.child()["id"]
    page = source_page(app, elder)
    # 带题号的先定位一遍上下沿，再读裁下来的题。
    app.script(locate(104, 318), read_stem("解方程 $2x=3$"), TAG, VERIFY, HELLO)
    view = app.client.post(
        "/api/help/start",
        json={
            "student_id": elder,
            "artifact_id": page["id"],
            "box": [60, 100, 950, 320],
            "number": "27.",
        },
    ).json()
    app.act(
        view["session"]["id"],
        action="confirm",
        confirmation_id=view["confirmation"]["id"],
        status="accepted",
    )
    [tab] = tabs_of(app, elder)
    assert tab["title"] == "第27题"


def test_the_same_photo_can_be_brought_twice(app: App):
    child = app.child()["id"]
    photo = app.photo(child, "question_photo")["id"]
    app.script(*([read_stem("解方程 $2x=3$"), TAG, VERIFY, HELLO] * 2))
    views = []
    for _ in range(2):
        view = app.start(child, kp_id="", artifact_id=photo)
        views.append(
            app.act(
                view["session"]["id"],
                action="confirm",
                confirmation_id=view["confirmation"]["id"],
                status="accepted",
            )
        )
    assert [view["item"]["status"] for view in views] == ["ready", "ready"]
    with app.container.db.session() as db:
        rows = db.scalars(
            select(Artifact)
            .where(Artifact.kind == ArtifactKind.QUESTION_PHOTO)
            .order_by(Artifact.id)
        ).all()
        assert rows[0].id == photo and rows[0].session_id == views[0]["session"]["id"]
        assert rows[1].id != photo and rows[1].session_id == views[1]["session"]["id"]
        assert rows[0].path == rows[1].path
    assert views[0]["item"]["question_photo_id"] != views[1]["item"]["question_photo_id"]
    assert len(tabs_of(app, child)) == 2


def test_a_tab_is_named_in_plain_words(app: App):
    """标签上是纯文字，不排公式：题干里的 $\\triangle ABC$ 写成 △ABC，美元号、花括号都不见。"""
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO)
    typed(
        app,
        child,
        "如图，在 $\\triangle ABC$ 中 $AB=AC$，$\\frac{1}{2}$ 的 $30^\\circ$ 角。求 $AD$。",
    )
    [tab] = tabs_of(app, child)
    assert tab["title"].startswith("如图，在 △ABC 中 AB=AC，1/2 的")
    assert "$" not in tab["title"] and "\\" not in tab["title"]


def test_no_more_than_eight_questions_can_be_open_at_once(app: App):
    child = app.child()["id"]
    app.script(*([TAG, VERIFY, HELLO] * 9))
    ids = [typed(app, child, f"解方程 ${n}x=1$") for n in range(1, 9)]
    ninth = app.client.post(
        "/api/sessions", json={"student_id": child, "kp_id": "", "text": "解方程 $9x=1$"}
    )
    assert ninth.status_code == 409
    assert ninth.json()["detail"] == "开着的题太多了（一次最多 8 道），先结束几道再录"
    assert [tab["title"] for tab in tabs_of(app, child)] == [f"解方程 {n}x=1" for n in range(1, 9)]
    # 结束一道，就录得进第九道了。
    app.script(*([TAG, VERIFY, HELLO] * 8), SUMMARY, TAG, VERIFY, HELLO)
    app.client.post(f"/api/sessions/{ids[0]}/end")
    assert app.view(ids[0])["session"]["status"] == "ended"
    assert typed(app, child, "解方程 $9x=1$") > ids[-1]
    assert len(tabs_of(app, child)) == 8
