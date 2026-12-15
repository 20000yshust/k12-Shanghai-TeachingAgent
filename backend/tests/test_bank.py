# 作者: Niles Yang，商用必究
"""题库：公共的、贡献出来的、只留在自己题库里的；标签、筛选和总览。模型按剧本来。"""

from __future__ import annotations

from app.db.models import Question
from tests import test_api_practice as api_tests
from tests.test_engine import DRAFT, HELLO, VERIFY

app = api_tests.app


def test_the_bank_separates_what_everyone_can_use_from_what_stays_with_one_child(app):
    elder = app.child("陈舟")
    younger = app.child("陈溪")
    app.client.patch(f"/api/students/{elder['id']}", json={"share_questions": False})
    for child in (elder, younger):
        app.script(DRAFT, VERIFY, HELLO)
        app.start(child["id"])

    page = app.client.get("/api/questions").json()
    assert page["total"] == 2
    mine, theirs = sorted(page["rows"], key=lambda row: row["owner"]["id"])
    assert mine["owner"] == {"id": elder["id"], "name": "陈舟"}
    assert theirs["owner"] == {"id": younger["id"], "name": "陈溪"}
    assert (mine["shared"], theirs["shared"]) == (False, True)  # 哥哥没开开关
    assert (mine["source"], mine["origin"], mine["created_at"]) == ("coach", "", mine["created_at"])

    def ids(**params) -> list[int]:
        return [row["id"] for row in app.client.get("/api/questions", params=params).json()["rows"]]

    assert ids(scope="public") == [theirs["id"]]
    assert ids(scope="private") == [mine["id"]]
    assert ids(student_id=elder["id"]) == [mine["id"]]
    assert ids(tier=3) == [theirs["id"], mine["id"]]
    assert ids(tier=4) == [] and ids(source="paper") == []
    assert app.client.get("/api/questions", params={"scope": "everyone"}).status_code == 422

    overview = app.client.get("/api/questions/overview").json()
    assert (overview["public"], overview["shared"], overview["private"]) == (0, 1, 1)
    assert overview["sources"] == {"coach": 2} and overview["tags"] == []
    assert overview["owners"] == [
        {"id": elder["id"], "name": "陈舟", "share_questions": False, "shared": 0, "private": 1},
        {"id": younger["id"], "name": "陈溪", "share_questions": True, "shared": 1, "private": 0},
    ]

    # 开关是当场看的：哥哥一打开，他的题马上算进公共库，弟弟就能练到。
    app.client.patch(f"/api/students/{elder['id']}", json={"share_questions": True})
    assert ids(scope="private") == []
    overview = app.client.get("/api/questions/overview").json()
    assert (overview["shared"], overview["private"]) == (2, 0)
    assert app.client.get("/api/questions").json()["rows"][0]["shared"] is True


def test_the_bank_says_which_subject_each_question_is_for(app):
    """题库里五科的题混在一起：每道题带着是哪一科的，也能只看一科。"""
    child = app.child()
    app.script(DRAFT, VERIFY, HELLO)
    app.start(child["id"])
    maths = app.client.get("/api/questions").json()["rows"][0]
    assert (maths["subject"], maths["subject_name"]) == ("math", "数学")
    with app.container.db.session() as db:
        db.add(
            Question(
                subject="physics",
                source="paper",
                stem="声音是怎样产生的",
                final_answer="振动",
                grade=8,
            )
        )
        db.commit()
    assert app.client.get("/api/questions").json()["total"] == 2
    only = app.client.get("/api/questions", params={"subject": "physics"}).json()
    assert [row["subject_name"] for row in only["rows"]] == ["物理"]
    assert app.client.get("/api/questions", params={"subject": "math"}).json()["total"] == 1
    assert app.client.get("/api/questions", params={"subject": "chemistry"}).json()["total"] == 0


def test_tags_can_be_changed_and_filtered_by(app):
    child = app.child()
    app.script(DRAFT, VERIFY, HELLO)
    app.start(child["id"])
    question = app.client.get("/api/questions").json()["rows"][0]
    assert question["tags"] == []  # 教练出的题本来不带标签
    where = f"/api/questions/{question['id']}"

    changed = app.client.patch(where, json={"tags": [" 期中 ", "期中", "", "2025", "期中"]}).json()
    assert changed["tags"] == ["期中", "2025"]  # 首尾空白去掉，重复的只留一个
    # 再读一遍还在：这种列要整个换掉才记得住改动。
    assert app.client.get("/api/questions").json()["rows"][0]["tags"] == ["期中", "2025"]
    assert app.client.get("/api/questions/tags").json() == [
        {"tag": "期中", "count": 1},
        {"tag": "2025", "count": 1},
    ]
    assert app.client.get("/api/questions", params={"tag": "期中"}).json()["total"] == 1
    assert app.client.get("/api/questions", params={"tag": "期末"}).json()["total"] == 0

    too_many = app.client.patch(where, json={"tags": [f"标签{index}" for index in range(9)]})
    assert too_many.status_code == 422 and "最多 8 个" in too_many.json()["detail"]
    too_long = app.client.patch(where, json={"tags": ["一" * 21]})
    assert too_long.status_code == 422 and "不超过 20 个字" in too_long.json()["detail"]
    assert app.client.get("/api/questions").json()["rows"][0]["tags"] == ["期中", "2025"]
    assert app.client.patch("/api/questions/99", json={"tags": []}).status_code == 404
    assert app.client.patch(where, json={"tags": []}).json()["tags"] == []
    assert app.client.get("/api/questions/tags").json() == []

    # 下架的题不算在总览里。
    app.client.patch(where, json={"tags": ["期中"]})
    app.client.post(f"{where}/retire", json={"reason": "超出进度"})
    assert app.client.get("/api/questions/overview").json()["tags"] == []
    assert app.client.get("/api/questions", params={"tag": "期中"}).json()["total"] == 1
    assert (
        app.client.get("/api/questions", params={"tag": "期中", "status": "active"}).json()["total"]
        == 0
    )
