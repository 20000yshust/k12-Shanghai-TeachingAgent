# 作者: Niles Yang，商用必究
"""课外探索和拓展库：白名单、登记、抽检、抓正文写摘要、推荐员挑材料、探索聊一轮、收尾记兴趣。模型按剧本来。"""

from __future__ import annotations

import time
from datetime import timedelta

import httpx
from sqlalchemy import func, select

from app import dates
from app.db.models import (
    DailyPlan,
    DecisionRow,
    ExtensionItem,
    MemoryItem,
    MemoryKind,
    StudentKpState,
)
from app.harness import active as explore_active
from app.harness import explore
from app.llm.usage import utcnow
from tests import test_api_practice as api_tests
from tests.test_api_practice import KP, KP_NAME
from tests.test_engine import js

app = api_tests.app

C1 = "1706年英国数学家琼斯第一次用 π 表示圆周率"
C2 = "祖冲之发明了圆周率"
C3 = "祖冲之算到了小数点后 7 位"


def say(reply: str, claims: list[str] | None = None, action: str = "continue_problem") -> str:
    return js({"reply": reply, "next_action": action, "claims": claims or []})


def verdicts(*pairs: tuple[str, str]) -> str:
    return js(
        {"checks": [{"claim": claim, "verdict": verdict, "note": ""} for claim, verdict in pairs]}
    )


def stock(application, *items: tuple[str, str, list[str]]) -> list[dict]:
    """白名单里加上 math.example，登记几条材料并抽检通过。"""
    if not application.client.get("/api/extensions/sites").json():
        application.client.post(
            "/api/extensions/sites", json={"host": "math.example", "name": "数学例子"}
        )
    views = []
    for title, path, kps in items:
        view = application.client.post(
            "/api/extensions/items",
            json={
                "title": title,
                "url": f"https://{path}",
                "kp_ids": kps,
                "license_tag": "CC BY-NC",
            },
        ).json()
        views.append(application.client.post(f"/api/extensions/items/{view['id']}/approve").json())
    return views


def rules_of(application, student_id: int) -> list[tuple[str, list[str]]]:
    with application.container.db.session() as db:
        rows = db.scalars(
            select(DecisionRow).where(DecisionRow.student_id == student_id).order_by(DecisionRow.id)
        ).all()
        return [(row.role, [change["rule"] for change in row.changes]) for row in rows]


# ---------- 拓展库 ----------


def test_a_site_has_to_be_whitelisted_before_its_pages_can_be_registered(app):
    bad = app.client.post(
        "/api/extensions/items", json={"title": "圆周率", "url": "https://x.example/pi"}
    )
    assert bad.status_code == 409 and "白名单" in bad.json()["detail"]
    assert app.client.post("/api/extensions/sites", json={"host": "不是域名"}).status_code == 409
    assert app.client.post("/api/extensions/sites", json={"host": "127.0.0.1"}).status_code == 409

    site = app.client.post(
        "/api/extensions/sites", json={"host": "Www.Math.example", "name": "数学例子"}
    ).json()
    assert site["host"] == "math.example"  # www. 不算
    assert (
        app.client.post("/api/extensions/sites", json={"host": "math.example"}).status_code == 409
    )

    item = app.client.post(
        "/api/extensions/items",
        json={
            "title": "圆周率的故事",
            "url": "https://www.math.example/pi",
            "kp_ids": [KP, "M9-9999"],
        },
    ).json()
    assert item["kp_ids"] == [KP] and item["status"] == "candidate" and item["allowed"] is True
    assert item["status_word"] == "等家长抽检"
    # 同一条不能登记两遍；类型只认三种。
    twice = app.client.post(
        "/api/extensions/items", json={"title": "再来", "url": "https://math.example/pi"}
    )
    assert twice.status_code == 409
    # 没抽检的不能推荐。
    assert app.client.get("/api/extensions/catalogue").json() == []

    approved = app.client.post(f"/api/extensions/items/{item['id']}/approve").json()
    assert approved["status"] == "approved" and approved["checked_at"]
    assert [row["id"] for row in app.client.get("/api/extensions/catalogue").json()] == [item["id"]]

    # 改标题和摘要。
    edited = app.client.patch(
        f"/api/extensions/items/{item['id']}",
        json={"title": "π 的故事", "summary": "讲圆周率的历史。"},
    ).json()
    assert (edited["title"], edited["summary"]) == ("π 的故事", "讲圆周率的历史。")

    # 站点移出白名单：抽检过也不能推荐了，再点“通过”也不行。
    app.client.delete(f"/api/extensions/sites/{site['id']}")
    assert app.client.get("/api/extensions/catalogue").json() == []
    assert app.client.post(f"/api/extensions/items/{item['id']}/approve").status_code == 409

    retired = app.client.post(
        f"/api/extensions/items/{item['id']}/retire", json={"reason": "广告太多"}
    ).json()
    assert (retired["status"], retired["note"]) == ("retired", "广告太多")
    assert [row["status"] for row in app.client.get("/api/extensions/items").json()] == ["retired"]
    assert app.client.get("/api/extensions/items", params={"status": "approved"}).json() == []
    assert app.client.post("/api/extensions/items/99/retire", json={}).status_code == 404


def test_a_page_is_turned_into_text_and_only_whitelisted_pages_are_fetched(app, monkeypatch):
    html = (
        "<html><head><title>圆周率 -- 例子</title><script>var x = 1;</script></head><body>"
        "<p>圆周率是圆的周长和直径的比。</p><p>圆周率是圆的周长和直径的比。</p>"
        "<style>p { color: red }</style><p>它是一个无理数。</p></body></html>"
    )
    assert explore.page_text(html) == (
        "圆周率 -- 例子",
        "圆周率是圆的周长和直径的比。\n它是一个无理数。",
    )
    assert explore.page_text("<p>没写完的网页") == ("", "没写完的网页")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/away":
            return httpx.Response(302, headers={"location": "https://evil.example/x"})
        if request.url.path == "/pdf":
            return httpx.Response(
                200, content=b"%PDF-1.4", headers={"content-type": "application/pdf"}
            )
        if request.url.path == "/gone":
            return httpx.Response(404)
        return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

    real_client = httpx.AsyncClient

    monkeypatch.setattr(
        explore.httpx,
        "AsyncClient",
        lambda **options: real_client(transport=httpx.MockTransport(handler), **options),
    )
    app.client.post("/api/extensions/sites", json={"host": "math.example"})
    views = [
        app.client.post(
            "/api/extensions/items", json={"title": "圆周率", "url": f"https://math.example{path}"}
        ).json()
        for path in ("/pi", "/away", "/pdf", "/gone", "/plain")
    ]
    # 没在白名单里的：连抓都不抓。
    app.client.delete("/api/extensions/sites/1")
    refused = app.client.post(
        "/api/extensions/items", json={"title": "坏站", "url": "https://evil.example/x"}
    )
    assert refused.status_code == 409
    app.client.post("/api/extensions/sites", json={"host": "math.example"})

    digest = js(
        {
            "summary": "讲圆周率是什么、为什么算不尽。",
            "kp_ids": ["M9-9999", KP, KP],
            "suitable_grades": [5, 7, 99, 8],
            "kind": "Video",
        }
    )
    app.script(digest)
    done = app.client.post(f"/api/extensions/items/{views[0]['id']}/digest")
    assert done.status_code == 200, done.text
    done = done.json()
    assert done["summary"] == "讲圆周率是什么、为什么算不尽。"
    assert done["kp_ids"] == [KP]  # 清单里没有的、重复的都去掉了
    assert (done["kind"], done["kind_word"]) == ("video", "视频")
    assert done["text_length"] == len("圆周率是圆的周长和直径的比。\n它是一个无理数。")
    for index, word in ((1, "白名单"), (2, "不是网页"), (3, "打不开")):
        failed = app.client.post(f"/api/extensions/items/{views[index]['id']}/digest")
        assert failed.status_code == 409 and word in failed.json()["detail"], failed.text
    # 家长写过摘要的，模型写的只用来补知识点。
    app.client.patch(f"/api/extensions/items/{views[4]['id']}", json={"summary": "家长自己写的。"})
    app.script(digest)
    kept = app.client.post(f"/api/extensions/items/{views[4]['id']}/digest").json()
    assert (kept["summary"], kept["kp_ids"]) == ("家长自己写的。", [KP])
    assert app.client.post("/api/extensions/items/99/digest").status_code == 404


def test_a_page_that_refuses_to_be_fetched_can_be_pasted_in_instead(app, monkeypatch):
    """有的站点不让程序抓（实测：维基连不上，百科直接拒绝）。家长把正文贴进来，摘要照样写。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        explore.httpx,
        "AsyncClient",
        lambda **options: real_client(transport=httpx.MockTransport(handler), **options),
    )
    app.client.post("/api/extensions/sites", json={"host": "math.example"})
    item = app.client.post(
        "/api/extensions/items", json={"title": "圆周率", "url": "https://math.example/pi"}
    ).json()
    assert app.client.post(f"/api/extensions/items/{item['id']}/digest").status_code == 409
    assert app.provider.seen == []  # 没抓到正文就不叫模型

    body = "圆周率是圆的周长和直径的比。\n它是一个无理数。"
    pasted = app.client.patch(f"/api/extensions/items/{item['id']}", json={"text": body})
    assert pasted.status_code == 200, pasted.text
    assert pasted.json()["text_length"] == len("圆周率是圆的周长和直径的比。 它是一个无理数。")
    app.script(js({"summary": "讲圆周率是什么。", "kp_ids": [KP], "kind": "Article"}))
    done = app.client.post(f"/api/extensions/items/{item['id']}/digest").json()
    assert (done["summary"], done["kp_ids"], done["kind"]) == ("讲圆周率是什么。", [KP], "article")

    # 登记的时候就带上正文也行；贴得太多的不收。
    with_text = app.client.post(
        "/api/extensions/items",
        json={"title": "无穷", "url": "https://math.example/inf", "text": " 无穷大\n不是 一个数 "},
    ).json()
    assert with_text["text_length"] == len("无穷大 不是 一个数")
    assert (
        app.client.post(
            "/api/extensions/items",
            json={"title": "太长", "url": "https://math.example/long", "text": "字" * 20001},
        ).status_code
        == 422
    )


# ---------- 推荐员 ----------


def test_the_recommender_picks_once_a_week_and_remembers_feedback(app):
    child = app.child()
    empty = app.client.get(f"/api/students/{child['id']}/recommendations").json()
    assert empty["empty_library"] is True and empty["current"] is None
    assert len(app.provider.seen) == 0  # 库里没有可推荐的，不叫模型

    with app.container.db.session() as db:
        db.add(MemoryItem(student_id=child["id"], kind=MemoryKind.INTEREST, text="想弄明白圆周率"))
        db.commit()
    first, second = stock(
        app, ("圆周率的故事", "math.example/pi", [KP]), ("分数的故事", "math.example/fractions", [])
    )
    # 第二条没挂知识点：摘要里提到他的兴趣，也算候选。
    app.client.patch(f"/api/extensions/items/{second['id']}", json={"summary": "从分数说到圆周率"})
    app.script(
        js(
            {
                "items": [
                    {
                        "id": first["id"],
                        "title": "写错了的标题",
                        "reason": "  ",
                        "url": "https://evil.example/x",
                    },
                    {
                        "id": 0,
                        "title": "分数的故事",
                        "reason": (
                            "分数和圆周率一样，都是除法。"
                            "这篇材料从分数是怎么来的讲起，说到分数和小数怎么互相转化，"
                            "再说到圆周率为什么不能写成分数，最后还有几道练习题，"
                            "做完可以自己对答案，做错了可以回头看前面讲的部分。"
                        ),
                    },
                    {"id": 0, "title": "清单里没有的", "reason": "硬凑的"},
                ],
                "note": "",
            }
        )
    )
    page = app.client.get(f"/api/students/{child['id']}/recommendations").json()
    current = page["current"]
    assert page["empty_library"] is False and current["status"] == "pending"
    assert [
        (item["title"], item["url"], item["reason"], item["license_tag"])
        for item in current["items"]
    ] == [
        ("圆周率的故事", "https://math.example/pi", "和你最近在聊、在练的有关", "CC BY-NC"),
        # 理由太长：只留前面说得完的整句。
        (
            "分数的故事",
            "https://math.example/fractions",
            "分数和圆周率一样，都是除法。",
            "CC BY-NC",
        ),
    ]
    assert current["items"][0]["kp_ids"] == [KP]
    assert "recommend_reason_long" in [
        rule for _, rules in rules_of(app, child["id"]) for rule in rules
    ]
    assert len(app.provider.seen) == 1
    # 再来读，还是这一份，不重新挑。
    assert (
        app.client.get(f"/api/students/{child['id']}/recommendations").json()["current"]["id"]
        == current["id"]
    )
    assert len(app.provider.seen) == 1

    opened = app.client.post(f"/api/recommendations/{current['id']}/open", json={"index": 0})
    assert opened.status_code == 200 and opened.json() == {"url": "https://math.example/pi"}
    after = app.client.get(f"/api/students/{child['id']}/recommendations").json()["current"]
    assert after["status"] == "opened" and after["items"][0]["opened"] is True
    with app.container.db.session() as db:
        assert db.get(ExtensionItem, first["id"]).times_opened == 1
    assert (
        app.client.post(f"/api/recommendations/{current['id']}/open", json={"index": 5}).status_code
        == 409
    )
    assert app.client.post("/api/recommendations/99/open", json={"index": 0}).status_code == 404

    # 站点被移出白名单：这一条不再给孩子看，也点不开。
    app.client.delete("/api/extensions/sites/1")
    gone = app.client.get(f"/api/students/{child['id']}/recommendations").json()["current"]
    assert gone["items"] == [] and gone["status"] == "opened"
    assert (
        app.client.post(f"/api/recommendations/{current['id']}/open", json={"index": 0}).status_code
        == 409
    )

    dismissed = app.client.post(
        f"/api/recommendations/{current['id']}/dismiss", json={"note": "看过了"}
    )
    assert dismissed.json()["status"] == "dismissed" and dismissed.json()["feedback"] == "看过了"


def test_material_that_only_shares_a_knowledge_point_is_not_pushed_on_a_question(app):
    """实测：孩子问 0.999… 等不等于 1，库里只有圆周率的文章，挂的知识点对得上，推荐员照推不误，
    理由还写成“你正好在好奇圆周率的小数”。为一个具体的问题挑材料，光挂同一个知识点不算。
    又实测：“为什么 0 的阶乘等于 1”靠“为什么”“什么”两个词就跟《圆周率为什么算不尽》对上了：
    问句的套话不算证据。"""
    child = app.child()
    stock(
        app,
        ("圆周率为什么算不尽", "math.example/pi", [KP]),
        ("三角形内角和", "math.example/triangle", [KP]),
    )
    with app.container.db.session() as db:
        db.get(ExtensionItem, 1).summary = "从圆的周长和直径的比讲起，说到无理数。"
        db.commit()
    # 沾不上的连候选都不算：推荐员不被叫到，只有标注员和教练各一次。
    for question in ("0.999… 到底等不等于 1？", "为什么 0 的阶乘等于 1？"):
        app.script(
            js({"kp_ids": [KP], "confidence": 0.7}),
            say("你自己怎么看？"),
            js({"summary": "聊了两句。", "interests": []}),
        )
        view = app.start(child["id"], explore=True, text=question)
        assert view["session"]["explore"]["picks"] == []
        app.client.post(f"/api/sessions/{view['session']['id']}/end")
    assert [role for role, _ in rules_of(app, child["id"])] == [
        "标注员",
        "教练",
        "记忆管理员",
    ] * 2

    # 问的就是圆周率：对得上的照样推荐，只沾着同一个知识点的三角形那篇不进候选。
    app.script(
        js({"kp_ids": [KP], "confidence": 0.9}),
        js({"items": [{"id": 1, "title": "写错了", "reason": "你刚问的就是它"}], "note": ""}),
        say("你猜猜会不会出现循环？"),
    )
    view = app.start(child["id"], explore=True, text="为什么圆周率是算不尽的？")
    assert [pick["title"] for pick in view["session"]["explore"]["picks"]] == ["圆周率为什么算不尽"]


# ---------- 探索会话 ----------


def test_a_child_can_explore_a_question_without_touching_mastery(app):
    child = app.child()
    stock(app, ("圆周率的故事", "math.example/pi", [KP]))
    # 今天排了一件还没做完的练习。
    with app.container.db.session() as db:
        db.add(
            DailyPlan(
                student_id=child["id"],
                day=dates.today().isoformat(),
                status="active",
                minutes=1200,
                entries=[
                    {
                        "kind": "practice",
                        "kp_id": KP,
                        "title": "练方程",
                        "minutes": 10,
                        "done": False,
                        "session_ids": [],
                    }
                ],
            )
        )
        db.commit()

    reply = f"好问题！{C1}。{C2}。你猜猜，圆周率算到小数点后很多位，会不会出现循环？"
    app.script(
        js({"kp_ids": ["M9-9999", KP], "confidence": 0.9}),
        js(
            {
                "items": [
                    {
                        "id": 99,
                        "title": "圆周率的故事",
                        "reason": "你刚问的就是它",
                        "url": "https://evil.example/x",
                        "license_tag": "瞎写",
                    }
                ],
                "note": "",
            }
        ),
        say(reply, claims=[C1, C2]),
        verdicts((C1, "ok"), (C2, "wrong")),
    )
    view = app.start(child["id"], explore=True, text="为什么圆周率是算不尽的？")
    session = view["session"]
    assert (session["mode"], session["title"], session["status"]) == (
        "explore",
        "为什么圆周率是算不尽的？",
        "active",
    )
    assert view["item"] is None and "limit_seconds" not in session  # 不设时长上限
    explore = view["session"]["explore"]
    assert explore["question"] == "为什么圆周率是算不尽的？"
    assert explore["kp_names"] == [KP_NAME] and explore["plan_pending"] is True
    pick = explore["picks"][0]
    assert (pick["title"], pick["url"], pick["license_tag"], pick["reason"]) == (
        "圆周率的故事",
        "https://math.example/pi",
        "CC BY-NC",
        "你刚问的就是它",
    )
    assert [(turn["speaker"], turn["kind"]) for turn in view["turns"]] == [
        ("system", "note"),
        ("student", "message"),
        ("coach", "message"),
    ]
    assert "还有 1 件没做完" in view["turns"][0]["text"]
    assert view["turns"][1]["text"] == "为什么圆周率是算不尽的？"
    said = view["turns"][2]["text"]
    # 对的那句留着，错的那句不放出来。
    assert C1 in said and "祖冲之" not in said and "会不会出现循环" in said
    assert rules_of(app, child["id"]) == [
        ("标注员", ["topic_kps"]),
        ("推荐员", ["recommend_copied"]),
        ("教练", ["fact_wrong"]),
        ("验题员", []),
    ]

    # 接着聊：验题员拿不准的，那一句标上“待核实”，别的话不动。
    app.script(say(f"{C3}。在那个年代很了不起。", claims=[C3]), verdicts((C3, "unsure")))
    view = app.act(session["id"], action="say", text="那祖冲之算到了多少位？")
    assert view["turns"][-1]["text"] == f"{C3}（这一点待核实）。在那个年代很了不起。"

    # 聊完了：记兴趣、记小结，掌握度一个数都不动。
    app.script(
        js(
            {
                "summary": "聊了圆周率为什么算不尽。",
                "interests": [
                    "想弄明白为什么循环小数能化成分数，而 π（3.14159…）不能",
                    "想自己用正 96 边形算一算 π",
                    "圆周率掌握得不错，正确率 90%",
                ],
            }
        )
    )
    app.client.post(f"/api/sessions/{session['id']}/end")
    view = app.view(session["id"])
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "student"
    assert view["session"]["summary"]["stats"] == {
        "items": 0,
        "solved": 0,
        "explore": {"summary": "聊了圆周率为什么算不尽。", "interests": 2, "picks": 1, "opened": 0},
    }
    assert (view["turns"][-1]["speaker"], view["turns"][-1]["kind"]) == ("system", "note")
    with app.container.db.session() as db:
        liked = db.scalars(
            select(MemoryItem).where(
                MemoryItem.student_id == child["id"], MemoryItem.kind == MemoryKind.INTEREST
            )
        ).all()
        # 数字可以有（数学离不开数）；评掌握的那条不记。
        assert [item.text for item in liked] == [
            "想弄明白为什么循环小数能化成分数，而 π（3.14159…）不能",
            "想自己用正 96 边形算一算 π",
        ]
        assert liked[0].kp_ids == [KP]
        assert db.scalar(select(func.count()).select_from(StudentKpState)) == 0
        plan = db.scalars(select(DailyPlan).where(DailyPlan.student_id == child["id"])).one()
        done = [
            (entry["title"], entry["done"], entry.get("unplanned", False)) for entry in plan.entries
        ]
        assert done == [
            ("练方程", False, False),
            ("探索：为什么圆周率是算不尽的？", True, True),
        ]
    parent = app.client.get("/api/parent").json()["children"][0]
    assert parent["today"]["used"] == view["session"]["elapsed_seconds"]

    # 探索地图，和点开一条材料。
    topics = app.client.get(f"/api/students/{child['id']}/explore").json()
    assert [(row["question"], row["kp_names"], row["summary"]) for row in topics] == [
        ("为什么圆周率是算不尽的？", [KP_NAME], "聊了圆周率为什么算不尽。")
    ]
    # 页面点开材料时带着的是会话里那份的话题编号，和探索地图里的对得上。
    assert explore["id"] == topics[0]["id"]
    opened = app.client.post(f"/api/explore/{explore['id']}/open", json={"index": 0})
    assert opened.json() == {"url": "https://math.example/pi"}
    assert app.view(session["id"])["session"]["explore"]["picks"][0]["opened"] is True
    with app.container.db.session() as db:
        assert db.get(ExtensionItem, pick["id"]).times_opened == 1
    assert (
        app.client.post(f"/api/explore/{topics[0]['id']}/open", json={"index": 3}).status_code
        == 409
    )
    assert app.client.post("/api/explore/99/open", json={"index": 0}).status_code == 404


def test_exploring_counts_toward_the_day_and_is_not_stopped_by_the_clock(app, monkeypatch):
    child = app.child()
    app.script(
        js({"kp_ids": [], "confidence": 0}), say("先猜一猜：0.999… 无限写下去，会不会停下来？")
    )
    view = app.start(child["id"], explore=True, text="为什么 0.999… 等于 1？")
    session = view["session"]
    # 没挂上知识点、库里也没有合适的材料：不叫推荐员，教练手里没有材料。
    explore = view["session"]["explore"]
    assert explore["picks"] == [] and explore["plan_pending"] is False
    assert [role for role, _ in rules_of(app, child["id"])] == ["标注员", "教练"]
    # 练习页开着，报了十一分钟的“还在”（两声之间不超过十分钟才连得上）。
    clock = [utcnow()]
    monkeypatch.setattr(explore_active, "utcnow", lambda: clock[0])

    def still_here() -> None:
        said = app.client.post(f"/api/sessions/{session['id']}/presence", json={"active": True})
        assert said.status_code == 200, said.text

    still_here()
    for minutes in (5, 6):
        clock[0] += timedelta(minutes=minutes)
        still_here()

    # 过了学段原来定的 10 分钟：还开着，等孩子自己结束。
    assert app.view(session["id"])["session"]["status"] == "active"

    app.script(js({"summary": "聊了 0.999… 为什么等于 1。", "interests": []}))
    app.client.post(f"/api/sessions/{session['id']}/end")
    view = app.view(session["id"])
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "student"
    assert view["session"]["summary"]["stats"]["explore"]["interests"] == 0
    parent = app.client.get("/api/parent").json()["children"][0]
    assert parent["today"]["used"] >= 10 * 60  # 探索的时间算进今天练了多久


def test_links_outside_the_whitelist_never_reach_the_child(app):
    child = app.child()
    link = "https://evil.example/look"
    app.script(
        js({"kp_ids": [], "confidence": 0}),
        say(f"看这个 {link} 讲得很好。{C1}。你觉得呢？", claims=[C1]),
        "模型回了一句不是格式的话",
    )
    view = app.start(child["id"], explore=True, text="π 这个符号是谁先用的？")
    # 白名单外的链接，带着它的话不放出来；验题员没回上来，事实都按拿不准处理。
    assert view["turns"][-1]["text"] == f"{C1}（这一点待核实）。你觉得呢？"
    assert rules_of(app, child["id"])[-2:] == [
        ("教练", ["link_outside", "fact_unsure"]),
        ("验题员", ["fallback"]),
    ]


def test_the_coach_can_end_an_explore_and_other_actions_do_nothing(app):
    child = app.child()
    app.script(
        js({"kp_ids": [], "confidence": 0}),
        say("好，今天就聊到这。", action="end_session"),
        js({"summary": "聊了两句。", "interests": []}),
    )
    view = app.start(child["id"], explore=True, text="无穷大加一是多少？")
    assert view["session"]["status"] == "ended" and view["session"]["end_reason"] == "coach"
    # 探索里点不了提示、看不了解答、交不了作业。
    for action in (
        {"action": "hint", "level": 1},
        {"action": "view_solution"},
        {"action": "submit", "text": "1"},
    ):
        refused = app.client.post(f"/api/sessions/{view['session']['id']}/actions", json=action)
        assert refused.status_code == 409
    started = app.client.post(
        "/api/sessions", json={"student_id": child["id"], "explore": True, "text": " "}
    )
    assert started.status_code == 409 and "先说说" in started.json()["detail"]
    time.sleep(0.01)
