# 作者: Niles Yang，商用必究
"""解题辅导和 PDF：拍一道题、从 PDF 的一页上挑题、把题目打进来。

没有参考解答也接着辅导；没做出来进错题本。模型按剧本来，知识库用真实的数据文件。
"""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select, update

from app import dates
from app.agents.schemas import GradingResult
from app.db.models import (
    Artifact,
    ArtifactKind,
    Mistake,
    Paper,
    Review,
    SessionItem,
)
from app.harness import coach, pipelines
from app.harness.pipelines import result_line
from app.harness.store import create_session, sweep_orphan_uploads
from app.llm.images import MAX_SIDE
from app.llm.usage import utcnow
from app.packs import load_subject_pack
from app.uploads import UploadError, is_pdf, save_pages
from tests.test_api_practice import HELLO, KEEP_GOING, SUMMARY, TAG, App, read_stem
from tests.test_engine import DRAFT, VERIFY, grading_json, js, text_of
from tests.test_papers import PAGE, WRONG, locate, sheet, tag, verify

KP = "M6-0302"
GAVE_UP = js(
    {
        "verdict": "fail",
        "reasons": ["题目条件不全：没有给出各选项的图形"],
        "solution_steps": [],
        "final_answer": "",
        "key_idea": "",
    }
)
EXPLAIN = js({"reply": "两边同除以 2，得 $x=3$。", "next_action": "explain"})
SWITCH = js({"reply": "我们换一题吧。", "next_action": "next_problem"})


def pdf_bytes(pages: int = 2, size: tuple[int, int] = (1240, 1754)) -> bytes:
    """一份几页的 PDF：每页一张白纸，写着页码。"""
    # 每一页都是一张有字的“试卷”。
    with Image.open(io.BytesIO(sheet())) as paper:
        images = [paper.convert("RGB").resize(size) for _ in range(pages)]
    buffer = io.BytesIO()
    images[0].save(buffer, format="PDF", save_all=True, append_images=images[1:])
    return buffer.getvalue()


def page_json(*questions: tuple[str, list[int], str]) -> str:
    return js(
        {
            "title": "",
            "questions": [
                {
                    "number": number,
                    "box": box,
                    "stem": stem,
                    "options": [],
                    "kind": "solve",
                    "continued": False,
                }
                for number, box, stem in questions
            ],
            "unclear": [],
        }
    )


@pytest.fixture
def app(tmp_path):
    application = App(tmp_path)
    yield application
    application.close()


def upload_pages(app: App, student_id: int, kind: str, data: bytes, name: str) -> dict:
    return app.client.post(
        "/api/files/pages",
        data={"student_id": str(student_id), "kind": kind},
        files={"file": (name, data, "application/octet-stream")},
    )


def source_page(app: App, student_id: int) -> dict:
    """传来挑题的一页（一张有字的图）。"""
    response = upload_pages(app, student_id, "source_page", sheet(), "page.jpg")
    assert response.status_code == 200, response.text
    return response.json()["pages"][0]


def uploaded_files(app: App) -> list[str]:
    folder = Path(app.container.settings.data_dir) / "uploads"
    return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


def systems(app: App) -> list[str]:
    """每次模型调用拿到的岗位说明。"""
    return [str(messages[0]["content"]) for messages in app.provider.seen]


# ---------- PDF ----------


def test_a_pdf_is_recognised_and_split_into_one_image_per_page(tmp_path: Path):
    data = pdf_bytes(3)
    assert is_pdf(data) and not is_pdf(b"\xff\xd8\xff\xe0 rest of a jpeg")
    saved = save_pages(data, tmp_path, max_pages=16)
    assert len(saved) == 3
    for relative, media_type in saved:
        with Image.open(tmp_path / relative) as image:
            assert image.format == "JPEG" and max(image.size) <= MAX_SIDE
        assert media_type == "image/jpeg"
    # 图片不拆，就是一页。
    image = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(image, format="PNG")
    assert len(save_pages(image.getvalue(), tmp_path, max_pages=16)) == 1


def test_a_pdf_with_too_many_pages_or_broken_is_refused_and_nothing_is_saved(tmp_path: Path):
    with pytest.raises(UploadError, match="17 页"):
        save_pages(pdf_bytes(17, size=(300, 400)), tmp_path, max_pages=16)
    with pytest.raises(UploadError, match="打不开"):
        save_pages(b"%PDF-1.7 not really a pdf", tmp_path, max_pages=16)
    with pytest.raises(UploadError, match="没有收到文件"):
        save_pages(b"", tmp_path, max_pages=16)
    assert list(tmp_path.iterdir()) == []


def test_pages_are_uploaded_through_the_api(app: App):
    child = app.child()
    response = upload_pages(app, child["id"], "paper_page", pdf_bytes(2), "卷子.pdf")
    assert response.status_code == 200, response.text
    pages = response.json()["pages"]
    assert [page["page"] for page in pages] == [1, 2]
    assert [page["kind"] for page in pages] == ["paper_page"] * 2
    for page in pages:
        picture = app.client.get(page["url"])
        assert picture.status_code == 200
        with Image.open(io.BytesIO(picture.content)) as image:
            assert image.format == "JPEG" and max(image.size) <= MAX_SIDE
    assert len(uploaded_files(app)) == 2
    # 这一行线给界面拖框吸附用。
    guides = app.client.get(f"/api/files/{pages[0]['id']}/guides")
    assert guides.status_code == 200 and isinstance(guides.json()["columns"], list)

    too_long = upload_pages(app, child["id"], "paper_page", pdf_bytes(17, (300, 400)), "长.pdf")
    assert too_long.status_code == 415 and "17 页" in too_long.json()["detail"]
    broken = upload_pages(app, child["id"], "paper_page", b"%PDF-1.7 nope", "坏.pdf")
    assert broken.status_code == 415 and "打不开" in broken.json()["detail"]
    # 作答照片不按页传。
    wrong = upload_pages(app, child["id"], "work_photo", sheet(), "作答.jpg")
    assert wrong.status_code == 422
    # 老的单张接口不收 PDF，话里指路。
    single = app.client.post(
        "/api/files",
        data={"student_id": str(child["id"]), "kind": "paper_page"},
        files={"file": ("卷子.pdf", pdf_bytes(1), "application/pdf")},
    )
    assert single.status_code == 415 and "按页上传" in single.json()["detail"]
    assert len(uploaded_files(app)) == 2  # 被拒的那几次一个文件都没留下


def test_uploads_that_were_never_used_are_swept_at_startup(app: App):
    child = app.child()["id"]
    loose, attached, in_paper, fresh = [
        upload_pages(app, child, "source_page", sheet(), "page.jpg").json()["pages"][0]
        for _ in range(4)
    ]
    with app.container.db.session_factory() as db:
        practice = create_session(db, student_id=child, mode="photo")
        db.execute(
            update(Artifact).where(Artifact.id == attached["id"]).values(session_id=practice.id)
        )
        db.add(Paper(student_id=child, pages=[in_paper["id"]], title="卷子"))
        db.execute(
            update(Artifact)
            .where(Artifact.id != fresh["id"])
            .values(created_at=utcnow() - timedelta(days=2))
        )
        db.commit()
        assert sweep_orphan_uploads(db, app.container.settings.data_dir) == 1
        left = set(db.scalars(select(Artifact.id)).all())
    # 挂在会话上的、卷子指着的、刚传上来的都留着；谁也没指着的连文件一起没了。
    assert left == {attached["id"], in_paper["id"], fresh["id"]}
    assert app.client.get(f"/api/files/{loose['id']}").status_code == 404
    assert len(uploaded_files(app)) == 3
    with app.container.db.session_factory() as db:
        assert sweep_orphan_uploads(db, app.container.settings.data_dir) == 0


def test_a_half_finished_question_is_not_reported_as_a_mistake():
    grading = GradingResult.model_validate(
        {
            "final_correct": False,
            "first_error_step": 2,
            "error_type": "other",
            "steps": [
                {"index": 1, "student_text": "当 $a\\le0$ 时 $f(x)$ 单调递减", "is_correct": True},
                {
                    "index": 2,
                    "student_text": "第(2)问未作答。",
                    "is_correct": False,
                    "issue": "缺少第(2)问的解答",
                },
            ],
        }
    )
    pack = load_subject_pack("math")
    assert result_line(grading, pack) == "做过的部分都对，还没做完：缺少第(2)问的解答。接着往下做。"
    # 作答是空的也一样；批语太长会讲到怎么做，就不带出来。
    empty = grading.model_copy(deep=True)
    empty.steps[1] = empty.steps[1].model_copy(
        update={"student_text": "", "issue": "第(2)问没有写。"}
    )
    assert result_line(empty, pack) == "做过的部分都对，还没做完：第(2)问没有写。接着往下做。"
    long_note = empty.steps[1].model_copy(
        update={
            "student_text": "（空白）",
            "issue": "这一问没有做。应先由 tanα=sinα/cosα 与平方关系求出绝对值，再定符号。",
        }
    )
    assert result_line(empty.model_copy(update={"steps": [empty.steps[0], long_note]}), pack) == (
        "做过的部分都对，还没做完。接着往下做。"
    )
    # 真做错了的不走这句。
    grading.steps[1] = grading.steps[1].model_copy(
        update={"student_text": "在 $(0,\\frac1a)$ 上递增", "issue": "把增减写反了"}
    )
    assert result_line(grading, pack) == "没有全对，第 2 步先出了点问题（其他）。再试试。"
    # 批语里说“缺少推导过程”“没做分类讨论”，是在说做错了，不是没做（实测批改员这么写过）。
    written = grading.model_copy(deep=True)
    written.steps[1] = written.steps[1].model_copy(
        update={
            "student_text": "所以 sinα=√3/2，cosα=1/2。",
            "issue": "缺少推导过程，直接写出结果；没有利用 α 是第二象限角判断符号，没做分类。",
        }
    )
    assert result_line(written, pack) == "没有全对，第 2 步先出了点问题（其他）。再试试。"
    # 写出来的每一步都对，只是没做到底：不说哪一步出了问题。一次就定的时候（补漏诊断）不劝再试。
    stopped = grading.model_copy(
        update={
            "first_error_step": None,
            "steps": [grading.steps[0], grading.steps[0].model_copy(update={"index": 2})],
        }
    )
    assert result_line(stopped, pack) == "写出来的步骤都对，还没有做完。接着往下做。"
    assert result_line(stopped, pack, once=True) == "写出来的步骤都对，还没有做完。"
    assert result_line(written, pack, once=True) == "没有全对，第 2 步先出了点问题（其他）。"


def test_a_paper_can_be_entered_from_the_pages_of_a_pdf(app: App):
    elder = app.child("陈舟")["id"]
    app.script(PAGE, locate(96, 204), tag(), verify(), locate(198, 322), tag(), verify(), WRONG)
    page = upload_pages(app, elder, "paper_page", pdf_bytes(1), "卷子.pdf").json()["pages"][0]
    response = app.client.post(
        "/api/papers", json={"student_id": elder, "artifact_ids": [page["id"]], "title": "卷子"}
    )
    assert response.status_code == 202, response.text
    view = response.json()
    assert view["paper"]["status"] == "confirming"
    assert [item["number"] for item in view["draft"]["items"]] == ["1", "2"]
    # 家长核对入库后，每道题从这一页上裁出一张图：是页上一块有字的地方，比整页小。
    items = [{**item} for item in view["draft"]["items"]]
    response = app.client.post(
        f"/api/confirmations/{view['confirmation']['id']}",
        json={"status": "accepted", "items": items},
    )
    assert response.status_code == 202, response.text
    assert response.json()["paper"]["status"] == "ready"
    with app.container.db.session() as db:
        crops = db.scalars(select(Artifact).where(Artifact.kind == ArtifactKind.PAPER_ITEM)).all()
        assert len(crops) == 2
        for crop in crops:
            with Image.open(Path(app.container.settings.data_dir) / crop.path) as image:
                assert 0 < image.height < 1600


# ---------- 从一页上挑题 ----------


def test_a_page_is_read_into_the_questions_on_it(app: App):
    elder, younger = app.child("陈舟")["id"], app.child("陈溪")["id"]
    page = source_page(app, elder)
    long_stem = "已知 " + "条件 " * 40 + "求 x 的值"
    app.script(
        page_json(("1", [60, 100, 950, 200], "解方程"), ("2", [60, 210, 950, 320], long_stem))
    )
    response = app.client.post(
        "/api/help/read", json={"student_id": elder, "artifact_id": page["id"]}
    )
    assert response.status_code == 200, response.text
    found = response.json()
    assert [question["number"] for question in found["questions"]] == ["1", "2"]
    assert found["questions"][1]["head"] == long_stem[:60]
    assert found["questions"][0]["box"] == [60, 100, 950, 200]
    assert found["notes"] == [] and found["read_failed"] is False
    # 录入员读的是画了方格的图。只读不存：还没有会话。
    message = app.provider.seen[-1]
    assert "第 1 页" in text_of(message[-1])
    assert any(part.get("type") == "image_url" for part in message[-1]["content"])
    assert app.client.get("/api/sessions", params={"student_id": elder}).json() == []
    # 别人的页等于不存在。
    stranger = app.client.post(
        "/api/help/read", json={"student_id": younger, "artifact_id": page["id"]}
    )
    assert stranger.status_code == 404


def test_a_page_nobody_could_read_says_so_instead_of_making_questions_up(app: App):
    elder = app.child()["id"]
    page = source_page(app, elder)
    app.provider.replies = ["我读不出来。"]
    found = app.client.post(
        "/api/help/read", json={"student_id": elder, "artifact_id": page["id"]}
    ).json()
    assert found == {"questions": [], "notes": ["模型没能读出这张图"], "read_failed": True}


def test_the_chosen_question_is_cut_out_of_the_page_and_coaching_begins(app: App):
    elder = app.child()["id"]
    first, second = source_page(app, elder), source_page(app, elder)
    # 录入员读出来的题：先放大定位一遍，再读裁下来的题。
    app.script(locate(104, 318), read_stem("解方程 $2x=3$"), TAG, VERIFY, HELLO)
    response = app.client.post(
        "/api/help/start",
        json={
            "student_id": elder,
            "artifact_id": first["id"],
            "box": [60, 100, 950, 320],
            "number": "1",
            "head": "解方程 $2x=3$",
            "uploaded": [first["id"], second["id"]],
        },
    )
    assert response.status_code == 202, response.text
    view = response.json()
    assert view["session"]["mode"] == "photo" and view["session"]["status"] == "waiting"
    assert view["confirmation"]["kind"] == "question_read"
    assert view["confirmation"]["payload"]["stem"] == "解方程 $2x=3$"
    # 界面照这个把“我重新拍”换成“回去重新挑”。
    assert view["item"]["from_page"] is True
    # 第一件事是把这道题定位准：录入员拿到的是带刻度的放大图。
    locating = text_of(app.provider.seen[0][-1])
    assert "找第 1 题" in locating and "题干开头：解方程 $2x=3$" in locating

    folder = Path(app.container.settings.data_dir)
    with app.container.db.session() as db:
        photo = db.get(Artifact, view["confirmation"]["payload"]["artifact_id"])
        page_row = db.get(Artifact, first["id"])
        assert photo.kind == ArtifactKind.QUESTION_PHOTO
        assert photo.session_id == view["session"]["id"]
        # 选中的这一页留作出处；同一批没用上的那一页，记录和文件都删了。
        assert page_row.session_id == view["session"]["id"]
        pages = db.scalars(select(Artifact).where(Artifact.kind == ArtifactKind.SOURCE_PAGE)).all()
        assert [row.id for row in pages] == [first["id"]]
        crop_path, page_path = folder / photo.path, folder / page_row.path
    assert crop_path.exists() and page_path.exists()
    assert len(uploaded_files(app)) == 2  # 裁出来的题 + 留下的那一页
    with Image.open(crop_path) as crop, Image.open(page_path) as page_image:
        assert crop.height < page_image.height and crop.width <= page_image.width
    # 孩子确认读得对，接着走下去。
    view = app.act(
        view["session"]["id"],
        action="confirm",
        confirmation_id=view["confirmation"]["id"],
        status="accepted",
    )
    assert view["item"]["status"] == "ready" and view["item"]["solution_ready"] is True
    # 解题员解题时看到了这道题的样子（连同配图）。
    at = systems(app).index(next(head for head in systems(app) if "你是解题员" in head))
    request = app.provider.seen[at][-1]["content"]
    assert any(part.get("type") == "image_url" for part in request)


def test_a_page_question_the_child_says_was_misread_sends_them_back_to_pick_again(app: App):
    elder = app.child()["id"]
    page = source_page(app, elder)
    app.script(locate(104, 318), read_stem("解方程 $2x=3$"), TAG)
    view = app.client.post(
        "/api/help/start",
        json={
            "student_id": elder,
            "artifact_id": page["id"],
            "box": [60, 100, 950, 320],
            "number": "1",
            "head": "解方程 $2x=3$",
            "uploaded": [page["id"]],
        },
    ).json()
    view = app.act(
        view["session"]["id"],
        action="confirm",
        confirmation_id=view["confirmation"]["id"],
        status="rejected",
    )
    # 这道题是从一页上挑的：话里让孩子回去重新挑，不是重新拍。
    assert view["turns"][-1]["text"] == "好，回解题辅导重新挑一道，或者把题目打出来。"
    assert view["item"] is None


def test_a_page_that_is_not_yours_or_a_box_that_makes_no_sense_opens_nothing(app: App):
    elder, younger = app.child("陈舟")["id"], app.child("陈溪")["id"]
    page = source_page(app, elder)
    stranger = app.client.post(
        "/api/help/start",
        json={"student_id": younger, "artifact_id": page["id"], "box": [60, 100, 950, 320]},
    )
    assert stranger.status_code == 409 and stranger.json()["detail"] == "这张照片不是这个学生的"
    upside_down = app.client.post(
        "/api/help/start",
        json={"student_id": elder, "artifact_id": page["id"], "box": [60, 300, 950, 100]},
    )
    assert upside_down.status_code == 409 and "框不对" in upside_down.json()["detail"]
    assert app.client.get("/api/sessions", params={"student_id": elder}).json() == []


def test_a_box_the_child_drew_themself_is_cut_out_as_it_is(app: App):
    elder = app.child()["id"]
    page = source_page(app, elder)
    app.script(read_stem("解方程 $2x=3$"), TAG, VERIFY, HELLO)
    response = app.client.post(
        "/api/help/start",
        json={"student_id": elder, "artifact_id": page["id"], "box": [60, 100, 950, 320]},
    )
    assert response.status_code == 202, response.text
    # 自己框的题不再定位：第一个模型调用就是读裁下来的这道题。
    assert "读出这张图里的题目" in text_of(app.provider.seen[0][-1])
    assert response.json()["confirmation"]["kind"] == "question_read"


def test_a_box_dragged_on_the_page_comes_with_decimals_and_is_still_taken(app: App):
    elder = app.child()["id"]
    page = source_page(app, elder)
    app.script(read_stem("解方程 $2x=3$"), TAG, VERIFY, HELLO)
    # 页面拿鼠标位置换算千分比，拖出来的框带着小数。以前这里被挡回去（要整数），页面上是一段报错。
    response = app.client.post(
        "/api/help/start",
        json={
            "student_id": elder,
            "artifact_id": page["id"],
            "box": [60.4, 99.6, 949.7, 945.9076433121019],
        },
    )
    assert response.status_code == 202, response.text
    # 不是数字的照旧挡回去。
    junk = app.client.post(
        "/api/help/start",
        json={"student_id": elder, "artifact_id": page["id"], "box": [60, "上面", 950, 320]},
    )
    assert junk.status_code == 422


def test_a_locating_that_points_outside_the_zoomed_strip_is_ignored(app: App):
    elder = app.child()["id"]
    page = source_page(app, elder)
    # 放大图是整页的第 30 到 390 千分比，这两个读数落在它外面，不采信，沿用原来的框。
    app.script(locate(10, 20), read_stem("解方程 $2x=3$"), TAG, VERIFY, HELLO)
    response = app.client.post(
        "/api/help/start",
        json={
            "student_id": elder,
            "artifact_id": page["id"],
            "box": [60, 100, 950, 320],
            "number": "1",
            "head": "解方程 $2x=3$",
        },
    )
    assert response.status_code == 202, response.text
    assert response.json()["confirmation"]["payload"]["stem"] == "解方程 $2x=3$"


# ---------- 把题目打进来 ----------


def test_a_typed_question_needs_no_reading_and_no_confirmation(app: App):
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO)
    view = app.start(child, kp_id="", text="  解方程 $2x=3$  ")
    assert view["session"]["mode"] == "photo" and view["confirmation"] is None
    assert view["item"]["stem"] == "解方程 $2x=3$"
    assert view["item"]["status"] == "ready"
    assert view["item"]["kp_names"] == ["一元一次方程及其解法"]
    # 没有读图，也没有确认卡：只有标注员、解题员、教练三个角色。
    heads = systems(app)
    assert len(heads) == 3
    assert "你是标注员" in heads[0] and "你是解题员" in heads[1] and "教练" in heads[2]
    # 教练知道这是孩子带来求助的题。
    assert "学生带了一道自己不会做的题来问你" in text_of(app.provider.seen[-1][-1])


def test_a_second_question_can_be_typed_in_too(app: App):
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, TAG, VERIFY, HELLO)
    practice_id = app.start(child, kp_id="", text="解方程 $2x=3$")["session"]["id"]
    app.act(practice_id, action="next_question")
    view = app.act(practice_id, action="add_own_question", text="解方程 $5x=1$")
    assert view["item"]["position"] == 2 and view["item"]["stem"] == "解方程 $5x=1$"
    assert view["item"]["status"] == "ready"
    # 手上这道题还没做完，不能再加；做完了但什么都没给，也不行。
    busy = app.act(practice_id, expected=409, action="add_own_question", text="再出一道")
    assert busy["detail"] == "先把手上这道题做完"
    app.act(practice_id, action="next_question")
    empty = app.act(practice_id, expected=409, action="add_own_question")
    assert empty["detail"] == "拍一张照片，或者把题目打出来"


def test_the_coach_cannot_put_aside_a_question_the_child_brought(app: App):
    child = app.child()["id"]
    app.script(TAG, VERIFY, SWITCH)
    view = app.start(child, kp_id="", text="解方程 $2x=3$")
    assert view["turns"][-1]["text"] == coach.STAY_HELPING


# ---------- 没有参考解答也接着辅导 ----------


def test_coaching_goes_on_when_the_verifier_cannot_solve_the_question_first(app: App):
    child = app.child()["id"]
    app.script(TAG, GAVE_UP, HELLO, EXPLAIN, grading_json(), KEEP_GOING, SUMMARY)
    view = app.start(child, kp_id="", text="看图填空：$x=$____")
    practice_id, item = view["session"]["id"], view["item"]
    assert item["status"] == "ready" and item["solution_ready"] is False
    assert "教练没能先解出来（题目条件不全：没有给出各选项的图形）" in view["turns"][0]["text"]
    # 教练被告知：没有核对过的参考解答，没点“看解答”就别说答案。
    assert "验题员没能先解出这道题" in text_of(app.provider.seen[2][-1])

    # 点“看解答”：先说明没有核对过，再由教练讲它自己的解法。
    view = app.act(practice_id, action="view_solution")
    assert view["turns"][-2]["kind"] == "note" and "没有核对过" in view["turns"][-2]["text"]
    assert view["turns"][-1]["speaker"] == "coach" and "$x=3$" in view["turns"][-1]["text"]
    assert view["item"]["solution_steps"] == [] and view["item"]["viewed_solution"] is True

    # 交上来的作答照常批改，批改员知道没有参考解答。
    view = app.act(practice_id, action="submit", text="x=1")
    assert view["item"]["grading"]["final_correct"] is False
    at = [index for index, head in enumerate(systems(app)) if "你是批改员" in head]
    assert len(at) == 1
    assert "没有核对过的参考解答" in text_of(app.provider.seen[at[0]][-1])

    # 结束：这道题进错题本，排好五次复习。
    response = app.client.post(f"/api/sessions/{practice_id}/end")
    assert response.status_code == 202, response.text
    view = app.view(practice_id)
    assert view["session"]["summary"]["stats"]["mistakes"] == 1
    with app.container.db.session() as db:
        mistake = db.scalars(select(Mistake).where(Mistake.student_id == child)).one()
        assert mistake.source == "session_item" and mistake.origin == "解题辅导第 1 题"
        assert mistake.stem == "看图填空：$x=$____" and mistake.student_answer == "x=1"
        assert mistake.error_type == "operation" and mistake.solution_steps == []
        assert len(db.scalars(select(Review).where(Review.mistake_id == mistake.id)).all()) == 5


def test_a_question_the_child_solved_alone_stays_out_of_the_mistake_book(app: App):
    child = app.child()["id"]
    solved = grading_json(final_correct=True, first=None, steps=(("x=3/2", True, ""),))
    app.script(TAG, VERIFY, HELLO, solved, KEEP_GOING, SUMMARY)
    view = app.start(child, kp_id="", text="解方程 $2x=3$")
    practice_id = view["session"]["id"]
    app.act(practice_id, action="submit", text="x=3/2")
    app.client.post(f"/api/sessions/{practice_id}/end")
    view = app.view(practice_id)
    assert view["session"]["summary"]["stats"]["mistakes"] == 0
    with app.container.db.session() as db:
        assert db.scalars(select(Mistake)).all() == []


def test_a_question_solved_only_after_hints_goes_into_the_mistake_book(app: App):
    child = app.child()["id"]
    hint = js({"reply": "先把含 x 的项移到一边。", "next_action": "give_hint", "hint_level": 1})
    solved = grading_json(final_correct=True, first=None, steps=(("x=3/2", True, ""),))
    app.script(TAG, VERIFY, HELLO, hint, solved, KEEP_GOING, SUMMARY)
    view = app.start(child, kp_id="", text="解方程 $2x=3$")
    practice_id = view["session"]["id"]
    app.act(practice_id, action="hint", level=1)
    app.act(practice_id, action="submit", text="x=3/2")
    app.client.post(f"/api/sessions/{practice_id}/end")
    assert app.view(practice_id)["session"]["summary"]["stats"]["mistakes"] == 1


# ---------- 问完一道题之后：去处、再练一道类似的（点了才出题） ----------

NEXT_ONE = js({"reply": "好，这道题就到这里。", "next_action": "next_problem"})
PROPOSE = js({"reply": "趁热做一道变式题试一试。", "next_action": "try_variant"})
SOLVED = grading_json(final_correct=True, first=None, steps=(("x=3/2", True, ""),))


def bring(app: App, child: int, text: str = "解方程 $2x=3$") -> dict:
    """打字带一道题来。"""
    return app.start(child, kp_id="", text=text)


def setter_calls(app: App) -> int:
    return sum(1 for head in systems(app) if "你是出题员" in head)


def test_a_question_is_finished_once_the_child_has_seen_the_solution(app: App):
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, EXPLAIN, NEXT_ONE)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    # 还在问：不算问完，没有去处，也做不了类似的题。
    assert (view["item"]["finished"], view["item"]["variant_allowed"]) == (False, False)
    assert view["session"]["next"] is None

    view = app.act(practice_id, action="view_solution")
    item = view["item"]
    assert (item["finished"], item["variant_allowed"], item["solved_alone"]) == (True, True, False)
    # 记错题不等收尾：现在就在错题本里，排好了五次复习。这一步不调模型。
    with app.container.db.session() as db:
        mistake = db.scalars(select(Mistake).where(Mistake.student_id == child)).one()
        assert mistake.origin == "解题辅导第 1 题"
        assert len(db.scalars(select(Review).where(Review.mistake_id == mistake.id)).all()) == 5
    assert setter_calls(app) == 0

    # 问完了，去处跟着来：把这个知识点练熟，再往后学一个要用到它的。没有不稳的先修，就不说先补。
    steps = view["session"]["next"]
    assert steps[0] == {
        "kind": "practise",
        "kp_id": KP,
        "name": "一元一次方程及其解法",
        "why": "这道题考的就是它。还没练过，做几道就熟了",
        "to": "practice",
    }
    assert len(steps) == 2 and (steps[1]["kind"], steps[1]["to"]) == ("later", "map")

    # 学生没点“再练一道类似的”，就不出题：后台没在备题。
    assert app.container.get_engine()._stock == {}
    assert setter_calls(app) == 0
    # 看解答之后的这一轮，教练是讲给他听；讲完他再开口，默认下一步才是“问完了”的说法，
    # 不是练习里“做对了，下一题升一档”。
    assert "give_hint" in text_of(app.provider.seen[-1][-1])
    view = app.act(practice_id, action="say", text="懂了")
    told = text_of(app.provider.seen[-1][-1])
    assert "这道题问完了" in told and "下一题调难一档" not in told

    # 收尾：错题只有这一道，不重复记。
    app.script(SUMMARY)
    app.client.post(f"/api/sessions/{practice_id}/end")
    assert app.view(practice_id)["session"]["summary"]["stats"]["mistakes"] == 1
    with app.container.db.session() as db:
        assert len(db.scalars(select(Mistake).where(Mistake.student_id == child)).all()) == 1


def test_a_similar_question_is_made_only_when_the_child_clicks_for_it(app: App):
    child = app.child()["id"]
    done = grading_json(final_correct=True, first=None, steps=(("x=2", True, ""),))
    app.script(TAG, VERIFY, HELLO, EXPLAIN, DRAFT, VERIFY, HELLO, done, KEEP_GOING, SUMMARY)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    app.act(practice_id, action="view_solution")
    assert setter_calls(app) == 0

    # 点了才出。出的就是这道错题排着的第一次复习，挪到现在做。
    view = app.act(practice_id, action="variant")
    assert setter_calls(app) == 1
    assert view["item"]["source"] == "review" and view["item"]["status"] == "ready"
    assert view["item"]["stem"] == "解方程 $3x+1=7$"
    assert view["item"]["review"]["origin"] == "解题辅导第 1 题"
    assert view["turns"][-2]["text"] == pipelines.HELP_VARIANT_NOTE
    # 教练看到的不是“错题复习”，是刚讲过的那道题的变式题：请他自己做，不讲。
    context = text_of(app.provider.seen[-1][-1])
    assert "刚讲过的那道题的变式题" in context and "## 这是一道错题复习" not in context
    assert "请他自己做完、交上来" in context

    # 做出来了：这道类似的题算过关，说的话也不是“复习”的说法。
    view = app.act(practice_id, action="submit", text="x=2")
    assert (view["item"]["review"]["passed"], view["item"]["finished"]) == (True, True)
    assert view["turns"][-2]["text"] == pipelines.HELP_VARIANT_PASSED_NOTE
    assert "这道类似的题做完了" in text_of(app.provider.seen[-1][-1])

    # 收尾时结算：第一次复习做过了，后面的几次不跟着提前；变式题不再记成一道新错题。
    app.client.post(f"/api/sessions/{practice_id}/end")
    stats = app.view(practice_id)["session"]["summary"]["stats"]
    assert stats["reviews"] == {"passed": 1, "failed": 0} and stats["mistakes"] == 1
    # 小结里“几道题”说的是他带来问的题：类似的题另算，不混进来。
    assert (stats["items"], stats["solved"]) == (1, 0)
    with app.container.db.session() as db:
        mistake = db.scalars(select(Mistake).where(Mistake.student_id == child)).one()
        reviews = db.scalars(
            select(Review).where(Review.mistake_id == mistake.id).order_by(Review.sequence)
        ).all()
    assert [row.status for row in reviews] == ["done", "pending", "pending", "pending", "pending"]
    assert reviews[1].due_day == dates.add_days(dates.today(), 3).isoformat()


def test_when_no_similar_question_can_be_made_the_child_redoes_the_original(app: App):
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, EXPLAIN, DRAFT, GAVE_UP, DRAFT, GAVE_UP, HELLO)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    app.act(practice_id, action="view_solution")
    view = app.act(practice_id, action="variant")
    assert setter_calls(app) == 2  # 出不成，重出一回；再不成就不出了
    assert view["item"]["source"] == "review" and view["item"]["stem"] == "解方程 $2x=3$"
    assert view["turns"][-2]["text"] == pipelines.HELP_AGAIN_NOTE


def test_the_coach_cannot_decide_for_the_child_to_practise_a_similar_question(app: App):
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, EXPLAIN, PROPOSE)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    app.act(practice_id, action="view_solution")
    # 学生说懂了，教练自作主张要他做变式题：拦下。做不做由学生自己在页面上点。
    view = app.act(practice_id, action="say", text="懂了，谢谢")
    assert (view["item"]["source"], view["item"]["position"]) == ("photo", 1)
    assert "variant_refused" in view["turns"][-1]["meta"]["changed"]
    assert setter_calls(app) == 0
    assert "你不用替他定" in text_of(app.provider.seen[-1][-1])


def test_a_question_solved_after_a_hint_can_be_practised_again_and_a_clean_one_cannot(app: App):
    hint = js({"reply": "先把含 x 的项移到一边。", "next_action": "give_hint", "hint_level": 1})
    helped = app.child("陈舟")["id"]
    app.script(TAG, VERIFY, HELLO, hint, SOLVED, KEEP_GOING)
    view = bring(app, helped)
    practice_id = view["session"]["id"]
    app.act(practice_id, action="hint", level=1)
    view = app.act(practice_id, action="submit", text="x=3/2")
    item = view["item"]
    assert (item["finished"], item["variant_allowed"], item["solved_alone"]) == (True, True, False)
    # 批改一出来说话就不一样了：“问完了”，不是“下一题升一档”。
    assert "这道题问完了" in text_of(app.provider.seen[-1][-1])
    with app.container.db.session() as db:
        mistake = db.scalars(select(Mistake).where(Mistake.student_id == helped)).one()
        assert mistake.student_answer == "x=3/2" and mistake.error_type == "operation"

    # 自己做出来的：问是问完了，可它不在错题本里，也就没有“再练一道”。
    alone = app.child("陈溪")["id"]
    app.script(TAG, VERIFY, HELLO, SOLVED, KEEP_GOING)
    view = bring(app, alone)
    practice_id = view["session"]["id"]
    view = app.act(practice_id, action="submit", text="x=3/2")
    item = view["item"]
    assert (item["finished"], item["variant_allowed"], item["solved_alone"]) == (True, False, True)
    with app.container.db.session() as db:
        assert db.scalars(select(Mistake).where(Mistake.student_id == alone)).all() == []


def test_once_the_solution_is_seen_the_key_step_can_be_heard_again(app: App):
    """问完了还能请教练把关键一步再讲一遍：看过解答，提示就不用再一级一级解锁。"""
    child = app.child()["id"]
    again = js({"reply": "关键是两边同除以 2。", "next_action": "give_hint", "hint_level": 3})
    app.script(TAG, VERIFY, HELLO, EXPLAIN, again)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    assert app.act(practice_id, action="view_solution")["item"]["max_hint_level"] == 0
    view = app.act(practice_id, action="hint", level=3)
    item = view["item"]
    # 直接就是三级，不用先点一、二级；这道题还是问完了的样子。
    assert (item["max_hint_level"], item["finished"], item["variant_allowed"]) == (3, True, True)
    assert view["turns"][-2]["text"] == "（你想把关键一步再听一遍）"
    assert view["turns"][-1]["meta"]["hint_level"] == 3
    assert "学生点过的提示等级：3" in text_of(app.provider.seen[-1][-1])


def test_a_finished_question_can_still_be_done_again_and_handed_in(app: App):
    """问完了（看过解答）还能把原题自己做一遍交上去：批改照常，错题本里那道补上这一遍的作答。"""
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, EXPLAIN, SOLVED, KEEP_GOING)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    app.act(practice_id, action="view_solution")
    view = app.act(practice_id, action="submit", text="x=3/2")
    item = view["item"]
    assert (item["status"], item["grading"]["final_correct"]) == ("graded", True)
    # 看了解答以后做对的，不算自己独立做出来：错题还在错题本里，过几天换个样子再练一遍。
    assert (item["finished"], item["solved_alone"], item["variant_allowed"]) == (True, False, True)
    with app.container.db.session() as db:
        mistake = db.scalars(select(Mistake).where(Mistake.student_id == child)).one()
        assert (mistake.student_answer, mistake.error_type) == ("x=3/2", "operation")
        assert len(db.scalars(select(Review).where(Review.mistake_id == mistake.id)).all()) == 5
    # 收尾时这一道只算一条错题。
    app.script(SUMMARY)
    app.client.post(f"/api/sessions/{practice_id}/end")
    assert app.view(practice_id)["session"]["summary"]["stats"]["mistakes"] == 1


def test_after_an_answer_is_marked_the_question_stays_and_another_one_can_be_asked(app: App):
    child = app.child()["id"]
    app.script(TAG, VERIFY, HELLO, grading_json(), KEEP_GOING, TAG, VERIFY, HELLO)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    view = app.act(practice_id, action="submit", text="x=1")
    # 批改完题目还在（对错、逐步判定都要看得到）。这道题还没问完：没做对，也没看解答。
    assert (view["item"]["status"], view["item"]["finished"]) == ("graded", False)
    view = app.act(practice_id, action="next_question")
    assert (view["item"]["status"], view["item"]["position"]) == ("graded", 1)
    view = app.act(practice_id, action="add_own_question", text="解方程 $5x=1$")
    assert (view["item"]["status"], view["item"]["position"]) == ("ready", 2)


def test_the_coach_is_told_why_the_verifier_could_not_solve_the_question_first(app: App):
    child = app.child()["id"]
    app.script(TAG, GAVE_UP, HELLO, EXPLAIN)
    view = bring(app, child, "看图填空：$x=$____")
    practice_id = view["session"]["id"]
    told = "验题员说的是：题目条件不全：没有给出各选项的图形"
    assert told in text_of(app.provider.seen[2][-1])
    # 之后每一轮都带着：教练才好问学生把缺的条件补上，而不是硬讲。
    app.act(practice_id, action="view_solution")
    assert told in text_of(app.provider.seen[-1][-1])


def test_the_keeper_is_told_it_was_homework_help_and_how_each_question_ended(app: App):
    child = app.child()["id"]
    hint = js({"reply": "两边同除以 2。", "next_action": "give_hint", "hint_level": 1})
    app.script(TAG, VERIFY, HELLO, hint, EXPLAIN, SUMMARY)
    view = bring(app, child)
    practice_id = view["session"]["id"]
    app.act(practice_id, action="hint", level=1)
    app.act(practice_id, action="view_solution")
    app.client.post(f"/api/sessions/{practice_id}/end")
    at = [index for index, head in enumerate(systems(app)) if "你是记忆管理员" in head]
    transcript = text_of(app.provider.seen[at[0]][-1])
    assert "这是一次解题辅导" in transcript and "effective_explanations 是这里的重点" in transcript
    assert "没有提交，点了 1 级提示，最后看了解答" in transcript


def test_how_a_similar_question_turned_out_is_said_without_saying_review():
    """解题辅导里趁热做的那道题：做出来没有，一句话说清，不说“复习过关”，也不重复“还没做出来”。"""
    made_it = SessionItem(grading={"result": {"final_correct": True}, "score": 1.0})
    wrong = SessionItem(grading={"result": {"final_correct": False}, "score": 0.0})
    copied = SessionItem(
        grading={"result": {"final_correct": True}, "score": 0.2}, viewed_solution=True
    )
    hinted = SessionItem(
        grading={"result": {"final_correct": True}, "score": 0.6}, max_hint_level=2
    )
    assert pipelines.review_note(None, made_it, helping=True) == pipelines.HELP_VARIANT_PASSED_NOTE
    assert pipelines.review_note(None, wrong, helping=True) == pipelines.HELP_VARIANT_FAILED_NOTE
    assert (
        pipelines.review_note(None, copied, helping=True)
        == "这道类似的题是看着解答做出来的，还不算会了：明天换个样子再来一遍。"
    )
    assert (
        pipelines.review_note(None, hinted, helping=True)
        == "这道类似的题是靠提示做出来的，还不算会了：明天换个样子再来一遍。"
    )
