# 作者: Niles Yang，商用必究
"""录试卷：读卷、备题、家长核对、入库、诊断和起点报告，一条条走一遍。模型按剧本来。"""

from __future__ import annotations

import io
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select

from app import dates
from app.agents.schemas import Diagnosis, DiagnosisFinding
from app.db.models import (
    Artifact,
    ArtifactKind,
    KnowledgePoint,
    KpGradeRequirement,
    MemoryKind,
    Mistake,
    Paper,
    PaperItem,
    PipelineRun,
    PracticeSession,
    Question,
    Report,
    Review,
    RunStatus,
    Student,
    StudentKpState,
)
from app.db.models import Diagnosis as DiagnosisRow
from app.harness import crops, exams, guards, memory, mistakes, papers, pipelines
from app.harness.invoke import InMemoryDecisionLog, Runtime
from app.harness.sessions import (
    INTAKE_FAILED,
    INTERRUPTED,
    READ_FAILED,
    REPORT_PENDING,
    Engine,
    EngineError,
    recover_interrupted,
)
from app.harness.store import add_artifact, fail_run, start_run
from app.llm.scripted import ScriptedProvider
from app.llm.types import LLMError
from tests.test_api_practice import App
from tests.test_engine import grading_json, js

KP, KP_NAME = "M6-01", "一元一次方程"
KP2, KP2_NAME = "M6-02", "分数运算"


def page(*questions: dict, title: str = "六年级数学期中卷") -> str:
    return js({"title": title, "questions": list(questions), "unclear": []})


def question(
    number: str,
    box: list[int],
    *,
    stem: str = "解方程 $3x+1=7$",
    answer: str = "",
    mark: str = "",
    kind: str = "solve",
    continued: bool = False,
) -> dict:
    return {
        "number": number,
        "box": box,
        "continued": continued,
        "stem": stem,
        "options": [],
        "kind": kind,
        "figure_note": "",
        "student_answer": answer,
        "teacher_mark": mark,
        "score_full": None,
        "score_got": None,
        "unclear": [],
    }


def locate(top: int, bottom: int) -> str:
    return js({"top": top, "bottom": bottom, "found": "yes"})


def tag(kp: str = KP, tier: int = 3) -> str:
    return js(
        {"kp_ids": [kp], "difficulty_tier": tier, "question_type": "解答题", "confidence": 0.9}
    )


def verify(answer: str = "x=2") -> str:
    return js(
        {
            "verdict": "pass",
            "reasons": [],
            "solution_steps": ["移项，得 $3x=6$", "系数化为 1，得 $x=2$"],
            "final_answer": answer,
            "key_idea": "先移项",
        }
    )


WRONG = grading_json(final_correct=False)
DIAGNOSIS = js(
    {
        "findings": [{"kp_id": KP, "status": "shaky", "evidence": "第 1 题对、第 2 题错"}],
        "focus": [KP],
    }
)

# 卷子入库以后，记忆管理员看一眼整份卷子，写一两条跨题的观察。
INSIGHT = js(
    {
        "what_practised": [],
        "errors": [],
        "effective_explanations": [],
        "student_mood": "",
        "next_suggestion": "",
        "memory_notes": [{"text": "解方程写到移项那一步就停了，卷面上没写下去", "kp_id": KP}],
    }
)

BOX1, BOX2 = [60, 100, 950, 200], [60, 200, 950, 320]
STEM2 = "解方程 $5x-2=8$"


def sheet(width: int = 640, height: int = 900, rows: int = 14) -> bytes:
    """一页假的试卷：白纸上一行行的字，行与行之间有空隙。"""
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for row in range(rows):
        top = 80 + row * 55
        draw.text((60, top), f"{row + 1}. 解方程 3x + 1 = 7，求 x 的值。", fill="black")
        draw.line([(60, top + 22), (width - 60, top + 22)], fill="black", width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


async def no_wait(seconds: float) -> None:
    return None


class Rig:
    """一台装好的引擎，加上剧本模型和内存日志。"""

    def __init__(self, container, replies: list[str], errors: list | None = None) -> None:
        self.provider = ScriptedProvider(replies, errors=errors)
        self.log = InMemoryDecisionLog()
        self.engine = Engine(
            Runtime(
                provider=self.provider,
                db=container.db.session_factory,
                log=self.log,
                data_dir=Path(container.settings.data_dir),
                sleep=no_wait,
                judge_answers=False,
            ),
            stock_next=False,
        )

    @property
    def seen(self):
        return self.provider.seen

    def roles(self) -> list[str]:
        return [entry.role for entry in self.log.entries]

    def page(self, student_id: int, data: bytes | None = None) -> int:
        relative = Path("uploads") / f"{uuid4().hex}.jpg"
        full = Path(self.engine.runtime.data_dir) / relative
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data or sheet())
        with self.engine.runtime.db() as db:
            return add_artifact(
                db,
                kind=ArtifactKind.PAPER_PAGE,
                student_id=student_id,
                path=str(relative),
                media_type="image/jpeg",
            ).id


@pytest.fixture
def family(container):
    with container.db.session() as db:
        elder, younger = (
            Student(name="陈舟", nickname="小舟", grade=6),
            Student(name="陈溪", grade=6),
        )
        db.add_all(
            [
                elder,
                younger,
                KnowledgePoint(id=KP, grade=6, name=KP_NAME, position=1),
                KnowledgePoint(id=KP2, grade=6, name=KP2_NAME, position=2),
                KpGradeRequirement(kp_id=KP, grade=6, requirement="掌握", tier_cap=4),
            ]
        )
        db.commit()
        return elder.id, younger.id


# 剧本：读一页两道题。第 1 题学生答 x=2（代码直接比对），第 2 题答 x=5（交给批改员）。
PAGE = page(question("1", BOX1, answer="x=2"), question("2", BOX2, stem=STEM2, answer="x=5"))
TWO_QUESTIONS = [PAGE, locate(96, 204), tag(), verify(), locate(198, 322), tag(), verify(), WRONG]


def draft_items(view: dict, **extra) -> list[dict]:
    return [{**item, **extra} for item in view["draft"]["items"]]


async def enter(rig: Rig, container, student_id: int, *, pages: int = 1) -> tuple[int, dict]:
    """导入一份卷子并走到等核对那一步。"""
    paper_id = rig.engine.start_paper(
        student_id=student_id, artifact_ids=[rig.page(student_id) for _ in range(pages)]
    )
    await rig.engine.intake(paper_id)
    return paper_id, rig.engine.paper_view(paper_id)


# ---------- 读卷和备题 ----------


async def test_a_paper_is_read_prepared_and_then_waits_for_the_parent(container, family):
    elder, _ = family
    rig = Rig(container, TWO_QUESTIONS)
    paper_id, view = await enter(rig, container, elder)

    assert view["paper"]["status"] == "confirming" and view["busy"] is False
    assert view["paper"]["title"] == "六年级数学期中卷"  # 卷首读出来的标题
    assert view["stage"] == "confirm" and view["stage_word"] == "等你核对"
    first, second = view["draft"]["items"]
    assert [item["number"] for item in (first, second)] == ["1", "2"]
    assert first["kp_names"] == [KP_NAME] and first["tier"] == 3
    assert first["solution_steps"][0] == "移项，得 $3x=6$" and first["final_answer"] == "x=2"
    # 题目框用的是细定位之后的上下沿。对错：一题是代码直接比出来的，一题是批改员判的。
    assert first["boxes"] == [[1, [60, 96, 950, 204]]] and first["located"] is True
    assert (first["mark"], first["mark_source"], first["must_check"]) == ("correct", "code", False)
    assert (second["mark"], second["mark_source"]) == ("wrong", "system")
    assert second["error_type"] == "operation" and second["first_error_step"] == 2
    assert view["confirmation"] is not None
    assert rig.roles() == [
        "录入员",
        "录入员",
        "标注员",
        "验题员",
        "录入员",
        "标注员",
        "验题员",
        "批改员",
    ]
    # 读卷时：岗位说明里讲了刻度，发出去的图带着题目框要照着读的说明。
    assert "刻度" in rig.seen[0][0]["content"]
    assert "这是试卷的第 1 页" in rig.seen[0][-1]["content"][0]["text"]
    assert all(entry.status == "accepted" for entry in rig.log.entries)
    # 试卷页最上面的汇总提醒家长：这份卷子等着核对。
    assert rig.engine.paper_overview(elder)["attention"] == [
        {
            "paper_id": paper_id,
            "title": "六年级数学期中卷",
            "subject": "math",
            "what": "confirming",
            "word": "等你核对",
        }
    ]


async def test_a_question_the_teacher_marked_has_to_be_checked_one_by_one(container, family):
    elder, _ = family
    script = [
        page(question("1", BOX1, answer="x=5", mark="✓ 8分"), question("2", BOX2, stem=STEM2)),
        locate(96, 204),
        tag(),
        verify(),
        locate(198, 322),
        tag(),
        verify(),
        DIAGNOSIS,
    ]
    rig = Rig(container, script)
    paper_id, view = await enter(rig, container, elder)
    first, second = view["draft"]["items"]
    # 老师画了勾：以卷面为准。记号读不准，必须由人核对。没写答案也没有记号的题算没做，可以一键全收。
    assert (first["mark"], first["mark_source"], first["must_check"]) == (
        "correct",
        "teacher",
        True,
    )
    assert (second["mark"], second["mark_source"], second["must_check"]) == ("blank", "code", False)
    with pytest.raises(EngineError, match="还有 1 道没核对"):
        await rig.engine.confirm_paper(
            paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
        )
    # 第二题被删掉了，不用核对；第一题核对过就行。
    items = [{**first, "mark_checked": True}]
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=items
    )
    assert rig.engine.paper_view(paper_id)["paper"]["status"] == "ready"


async def test_choices_are_compared_by_the_code_and_the_grader_is_not_called(container, family):
    elder, _ = family
    rig = Rig(
        container,
        [
            page(
                question("1", BOX1, stem="下列说法正确的是", answer="B", kind="choice"),
                question("2", BOX2, stem="下列说法正确的是", answer="A", kind="choice"),
            ),
            locate(96, 204),
            tag(),
            verify(answer="B"),
            locate(198, 322),
            tag(),
            verify(answer="B"),
        ],
    )
    _, view = await enter(rig, container, elder)
    first, second = view["draft"]["items"]
    assert (first["mark"], first["mark_source"]) == ("correct", "code")
    assert (second["mark"], second["mark_source"]) == ("wrong", "code")
    assert "批改员" not in rig.roles()


async def test_the_located_box_is_only_trusted_inside_the_zoomed_strip(container, family):
    elder, _ = family
    rig = Rig(
        container,
        [page(question("1", BOX1, answer="x=2")), locate(900, 990), tag(), verify()],
    )
    _, view = await enter(rig, container, elder)
    item = view["draft"]["items"][0]
    assert item["boxes"] == [[1, BOX1]] and not item.get("located")


async def test_a_question_the_verifier_gave_up_on_still_shows_every_field(container, family):
    elder, _ = family
    gave_up = js(
        {
            "verdict": "fail",
            "reasons": ["题目条件不全"],
            "solution_steps": [],
            "final_answer": "",
            "key_idea": "",
        }
    )
    rig = Rig(
        container,
        [
            page(question("1", BOX1, stem="看图填空：$x=$____", answer="x=2")),
            locate(96, 204),
            tag(),
            gave_up,
            DIAGNOSIS,
        ],
    )
    paper_id, view = await enter(rig, container, elder)
    item = view["draft"]["items"][0]
    # 没有参考解答的题，解答和选项这几个字段照样在，界面不用判空。
    assert item["solution_steps"] == [] and item["final_answer"] == item["key_idea"] == ""
    assert item["options"] == [] and item["kind"] == "fill"
    assert "条件不全" in item["solution_missing"]
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
    )
    assert rig.engine.paper_view(paper_id)["paper"]["status"] == "ready"


async def test_a_blank_paper_only_collects_its_questions(container, family):
    elder, _ = family
    # 一份空白的电子版卷子：题号旁印着满分，但没有孩子的作答，老师也没批过。
    blank = page(
        question("16", BOX1, stem="求 $S_1$") | {"score_full": 15},
        question("17", BOX2, stem=STEM2) | {"score_full": 17},
    )
    rig = Rig(
        container, [blank, locate(96, 204), tag(), verify(), locate(198, 322), tag(), verify()]
    )
    paper_id, view = await enter(rig, container, elder)
    items = view["draft"]["items"]
    # 印着的满分不是老师的批改，不用一题一题核对。
    assert [(item["must_check"], item["mark"], item["mark_source"]) for item in items] == [
        (False, "blank", "code")
    ] * 2
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
    )
    view = rig.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "ready" and "没有作答" in view["paper"]["note"]
    assert view["report"] is None
    with container.db.session() as db:
        # 题目进了题库；没做过的题不算错题，学生模型不动，也不算“录过卷子”。
        assert len(db.scalars(select(Question).where(Question.source == "paper")).all()) == 2
        assert db.scalars(select(Mistake)).all() == []
        assert db.scalars(select(StudentKpState)).all() == []
        assert db.get(Student, elder).onboarding_state == "created"


async def test_a_blank_paper_with_a_few_unreadable_marks_is_still_a_blank_paper(container, family):
    """空白卷上印着的横线被当成笔迹、读成“[看不清]”：这还是一份没做过的卷子，
    不能记成一场“全都没做”的考试（那是几十道错题、掌握度全跌、还占掉起点报告）。"""
    elder, _ = family
    unclear = grading_json(steps=(("横线上[看不清]", False, "看不清"),))
    blank = page(
        question("16", BOX1, stem="求 $S_1$"),
        question("17", BOX2, stem=STEM2, answer="[看不清]"),
        question("18", BOX1, stem="解方程 $x=1$", answer="[看不清]"),
    )
    rig = Rig(
        container,
        [
            blank,
            locate(96, 204),
            tag(),
            verify(),
            locate(198, 322),
            tag(),
            verify(),
            unclear,
            locate(96, 204),
            tag(),
            verify(),
            unclear,
        ],
    )
    paper_id, view = await enter(rig, container, elder)
    assert [item["mark"] for item in view["draft"]["items"]] == ["blank", "none", "none"]
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
    )

    view = rig.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "ready" and view["report"] is None
    note = view["paper"]["note"]
    assert "没有作答" in note and "第 17、18 题的笔迹没读出来，按没做算了" in note
    assert [item["mark"] for item in view["items"]] == ["blank"] * 3
    assert [item["student_answer"] for item in view["items"]] == ["", "", ""]
    with container.db.session() as db:
        assert db.scalars(select(Mistake)).all() == []
        assert db.scalars(select(StudentKpState)).all() == []
        # 汇总里也不把它算成一次考试。
        assert exams.entered(db, elder) == []
    assert rig.engine.paper_overview(elder)["subjects"] == []


async def test_an_unclear_answer_is_left_for_a_person_to_judge(container, family):
    elder, _ = family
    unclear = grading_json(steps=(("3×4=1[看不清]", False, "看不清"),))
    rig = Rig(
        container,
        [
            page(question("1", BOX1, stem=STEM2, answer="移项，得 5x=10\nx=2")),
            locate(96, 204),
            tag(),
            verify("x=2"),
            unclear,
        ],
    )
    _, view = await enter(rig, container, elder)
    item = view["draft"]["items"][0]
    assert (item["mark"], item["mark_source"]) == ("none", "none")
    assert "看不清" in item["mark_note"]


# ---------- 核对之后 ----------


async def test_confirming_stores_the_paper_mistakes_and_a_baseline_report(container, family):
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
    paper_id, view = await enter(rig, container, elder)
    items = draft_items(view)
    items[0]["number"] = "1"  # 原样交回
    await rig.engine.confirm_paper(
        paper_id,
        view["confirmation"]["id"],
        status="accepted",
        items=items,
        title="六年级数学期中卷",
        exam_date="2026-11-20",
        total_score=100,
        score=90,
    )

    view = rig.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "ready" and view["error"] == ""
    assert (view["paper"]["total_score"], view["paper"]["score"]) == (100, 90)
    assert view["confirmation"] is None and view["draft"] is None
    stored = view["items"]
    assert [(item["number"], item["mark"], item["kp_names"]) for item in stored] == [
        ("1", "correct", [KP_NAME]),
        ("2", "wrong", [KP_NAME]),
    ]
    # 每道题都从卷面上裁了一张图，文件真的在。
    for item in stored:
        assert item["crop_url"].startswith("/api/files/")
        assert _crop_path(rig, item["id"]).is_file()
    # 整份卷子上看得出来的观察记进了这一科的记忆，挂着卷面上的知识点。
    with container.db.session() as db:
        notes = memory.visible(db, student_id=elder, kinds=[MemoryKind.OBSERVATION])
        assert [(note.text, note.kp_ids) for note in notes] == [
            ("解方程写到移项那一步就停了，卷面上没写下去", [KP])
        ]
    # 题目进了公共题库，另一个孩子也看得到；学生的作答和名字没有跟着进去。
    with container.db.session() as db:
        bank = db.scalars(select(Question)).all()
        assert len(bank) == 2 and {question.kp_ids[0] for question in bank} == {KP}
        assert all(
            question.source == "paper"
            and question.origin.startswith("卷子《六年级数学期中卷》")
            and question.tags == ["期中"]
            for question in bank
        )
        assert all(
            "x=5" not in question.stem and "小舟" not in question.origin for question in bank
        )
        # 做错的题进了错题本。错因是运算失误（手误一类的）：只排两轮轻量复核，1、10 天后
        # （没学会一类的才排五轮，见 tests/test_reviews.py）。
        mistake = db.scalars(select(Mistake).where(Mistake.student_id == elder)).one()
        assert mistake.kp_ids == [KP] and mistake.error_type == "operation"
        assert mistake.lane == "slip" and mistake.origin == "卷子《六年级数学期中卷》第 2 题"
        reviews = db.scalars(
            select(Review).where(Review.mistake_id == mistake.id).order_by(Review.sequence)
        ).all()
        today = dates.today()
        assert [review.due_day for review in reviews] == [
            dates.add_days(today, days).isoformat() for days in (1, 10)
        ]
        # 学生模型：这个知识点做了两题，对了一题。
        state = db.scalars(select(StudentKpState).where(StudentKpState.kp_id == KP)).one()
        assert (state.attempts, state.correct, state.student_id) == (2, 1, elder)
        # 起点报告：数字是代码算的，结论带着指向原题的证据。
        report = db.scalars(select(Report)).one()
        assert report.kind == "baseline" and report.source_id == paper_id
        assert report.numbers["items"] == 2
        assert report.numbers["correct"] == 1 and report.numbers["wrong"] == 1
        assert report.numbers["top_correct_tier"] == 3
        conclusion = report.conclusions[0]
        assert conclusion["kp_id"] == KP and conclusion["focus"] is True
        assert [proof["id"] for proof in conclusion["evidence"]] == [stored[1]["id"]]
        assert db.scalars(select(DiagnosisRow)).one().focus == [KP]
        assert db.get(Student, elder).onboarding_state == "calibrated"
    # 诊断写完报告，记忆管理员看一眼整份卷子。
    assert rig.roles()[-2:] == ["诊断员", "记忆管理员"]
    with pytest.raises(EngineError, match="已经入库"):
        await rig.engine.intake(paper_id)


def _crop_path(rig: Rig, item_id: int) -> Path:
    with rig.engine.runtime.db() as db:
        row = db.get(PaperItem, item_id)
        return Path(rig.engine.runtime.data_dir) / db.get(Artifact, row.answer_artifact_id).path


async def test_the_second_paper_of_a_child_becomes_an_exam_review(container, family):
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT, *TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
    for _ in range(2):
        paper_id, view = await enter(rig, container, elder)
        await rig.engine.confirm_paper(
            paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
        )
    with container.db.session() as db:
        kinds = [report.kind for report in db.scalars(select(Report).order_by(Report.id)).all()]
        assert kinds == ["baseline", "exam"]
        assert [
            row.kind for row in db.scalars(select(DiagnosisRow).order_by(DiagnosisRow.id)).all()
        ] == [
            "baseline",
            "exam",
        ]


async def test_a_child_who_does_not_share_keeps_the_questions_to_themself(container, family):
    """录进来的题归录它的那个孩子。他不开“题目贡献到公共库”，另一个孩子就取不到。"""
    elder, younger = family
    with container.db.session() as db:
        db.get(Student, elder).share_questions = False
        db.commit()
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
    paper_id, view = await enter(rig, container, elder)
    assert view["student"]["share_questions"] is False
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
    )
    with container.db.session() as db:
        banked = db.scalars(select(Question)).all()
        assert {question.owner_id for question in banked} == {elder}
        assert len(banked) == 2
        assert len(db.scalars(select(PaperItem)).all()) == 2

        own = PracticeSession(student_id=elder, status="active", focus_kp_id=KP)
        sibling = PracticeSession(student_id=younger, status="active", focus_kp_id=KP)
        db.add_all([own, sibling])
        db.flush()
        mine = pipelines.unseen_question(db, own, kp_ids=[KP], tier=3)
        assert mine is not None and mine.owner_id == elder
        assert pipelines.unseen_question(db, sibling, kp_ids=[KP], tier=3) is None

        # 开关是当场看的：他一打开，另一个孩子马上能练到；关上就又只剩他自己。
        db.get(Student, elder).share_questions = True
        db.flush()
        assert pipelines.unseen_question(db, sibling, kp_ids=[KP], tier=3) == mine
        db.get(Student, elder).share_questions = False
        db.flush()
        assert pipelines.unseen_question(db, sibling, kp_ids=[KP], tier=3) is None


async def test_the_same_paper_entered_for_both_children_shares_the_bank_question(container, family):
    """两个孩子录了同一份卷子：先录的那个开着开关，同一道题只放一次，两个人都能用。"""
    elder, younger = family
    for child in (elder, younger):
        rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
        paper_id, view = await enter(rig, container, child)
        await rig.engine.confirm_paper(
            paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
        )
    with container.db.session() as db:
        banked = db.scalars(select(Question)).all()
        assert len(banked) == 2  # 同一道题只放一次
        assert {question.owner_id for question in banked} == {elder}
        assert len(db.scalars(select(PaperItem)).all()) == 4
        assert {mistake.student_id for mistake in db.scalars(select(Mistake)).all()} == {
            elder,
            younger,
        }


async def test_the_same_paper_is_banked_twice_when_it_is_not_shared(container, family):
    """先录的那个没开开关：后录的孩子用不上他的题，各放各的，互不串。"""
    elder, younger = family
    with container.db.session() as db:
        db.get(Student, elder).share_questions = False
        db.commit()
    for child in (elder, younger):
        rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
        paper_id, view = await enter(rig, container, child)
        await rig.engine.confirm_paper(
            paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
        )
    with container.db.session() as db:
        banked = db.scalars(select(Question).order_by(Question.id)).all()
        assert [(question.stem, question.owner_id) for question in banked] == [
            ("解方程 $3x+1=7$", elder),
            (STEM2, elder),
            ("解方程 $3x+1=7$", younger),
            (STEM2, younger),
        ]
        assert len(db.scalars(select(PaperItem)).all()) == 4
        assert {mistake.student_id for mistake in db.scalars(select(Mistake)).all()} == {
            elder,
            younger,
        }


async def test_rejecting_the_reading_discards_the_paper(container, family):
    elder, _ = family
    rig = Rig(container, TWO_QUESTIONS)
    paper_id, view = await enter(rig, container, elder)
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="rejected", items=draft_items(view)
    )
    view = rig.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "failed" and view["paper"]["note"] == "读得不对，没有入库"
    assert view["confirmation"] is None and view["items"] == []
    # 没入库的卷子可以扔掉：确认卡、流水线、页面照片一起清掉。
    with container.db.session() as db:
        photo = db.scalars(select(Artifact).where(Artifact.kind == ArtifactKind.PAPER_PAGE)).one()
        photo_path = Path(rig.engine.runtime.data_dir) / photo.path
    rig.engine.discard_paper(paper_id)
    assert rig.engine.paper_list(elder) == [] and not photo_path.exists()
    with container.db.session() as db:
        assert db.scalars(select(PaperItem)).all() == []
        assert db.scalars(select(PipelineRun)).all() == []


async def test_bad_items_are_refused_with_a_plain_message(container, family):
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
    paper_id, view = await enter(rig, container, elder)
    items = draft_items(view)
    items[1]["mark"] = "sort of"
    with pytest.raises(EngineError, match="第 2 题有地方填得不对"):
        await rig.engine.confirm_paper(
            paper_id, view["confirmation"]["id"], status="accepted", items=items
        )
    with pytest.raises(EngineError, match="至少留一道题"):
        await rig.engine.confirm_paper(
            paper_id,
            view["confirmation"]["id"],
            status="accepted",
            items=[{"stem": "", "number": "1"}],
        )
    # 没交成就不算处理过：确认卡还在，改好还能再交。
    assert rig.engine.paper_view(paper_id)["confirmation"] is not None


async def test_an_edited_draft_is_recorded_as_edited(container, family):
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
    paper_id, view = await enter(rig, container, elder)
    items = draft_items(view)
    items[0]["kp_ids"] = [KP2]
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=items
    )
    with container.db.session() as db:
        from app.db.models import Confirmation

        card = db.scalars(select(Confirmation).where(Confirmation.paper_id == paper_id)).one()
        assert card.status == "edited"
        assert card.resolution["items"][0]["kp_ids"] == [KP2]


# ---------- 读不出来、中断 ----------


async def test_pages_nobody_could_read_fail_the_paper_and_it_can_be_read_again(container, family):
    elder, _ = family
    rig = Rig(container, [], errors=[LLMError("接口不通")])
    paper_id, view = await enter(rig, container, elder)

    assert view["paper"]["status"] == "failed" and view["error"] == READ_FAILED
    assert view["can_reread"] is True and view["can_resume"] is False
    assert view["confirmation"] is None and view["draft"] is None
    assert rig.log.entries[0].status == "fallback"

    again = Rig(container, TWO_QUESTIONS)
    await again.engine.intake(paper_id, fresh=True)
    view = again.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "confirming"
    assert [run["status"] for run in view["runs"]] == ["failed", "waiting"]  # 另起了一条重读


async def test_a_crash_during_prepare_can_be_resumed_without_reading_the_pages_again(
    container, family, monkeypatch
):
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
    original = papers._prepare

    async def boom(*args, **kwargs):
        raise RuntimeError("磁盘满了")

    monkeypatch.setattr(papers, "_prepare", boom)
    paper_id, view = await enter(rig, container, elder)
    assert view["error"] == INTAKE_FAILED and view["can_resume"] is True
    assert len(rig.seen) == 1  # 只读了卷，没有往下走

    monkeypatch.setattr(papers, "_prepare", original)
    await rig.engine.intake(paper_id)
    assert len(rig.seen) == 1 + 7  # 没有重读卷面，直接从备题接着来
    view = rig.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "confirming" and len(view["runs"]) == 1


async def test_closing_the_app_midway_leaves_a_paper_that_can_be_continued(container, family):
    elder, _ = family
    rig = Rig(container, TWO_QUESTIONS)
    paper_id = rig.engine.start_paper(student_id=elder, artifact_ids=[rig.page(elder)])
    # 关应用的时候一条流水线正在跑。
    with container.db.session() as db:
        run = start_run(
            db, kind="intake_paper", steps=papers.INTAKE_STEPS, student_id=elder, paper_id=paper_id
        )
        assert run.status == RunStatus.RUNNING
    assert recover_interrupted(container.db.session_factory) == []
    view = rig.engine.paper_view(paper_id)
    assert view["busy"] is False and view["can_resume"] is True and view["error"] == INTAKE_FAILED
    # 列表里和汇总里都得叫人回来接着录，不能一直写着“录入中”。
    row = rig.engine.paper_list(elder)[0]
    assert (row["status"], row["stalled"], row["report_pending"]) == ("importing", True, False)
    assert rig.engine.paper_overview(elder)["attention"] == [
        {
            "paper_id": paper_id,
            "title": row["title"],
            "subject": "math",
            "what": "stalled",
            "word": "录到一半断了，接着录",
        }
    ]
    # 点"继续"：从这条流水线接着跑。
    await rig.engine.intake(paper_id)
    assert rig.engine.paper_view(paper_id)["paper"]["status"] == "confirming"


async def test_a_paper_stored_before_its_report_was_written_can_have_it_written(
    container, family, monkeypatch
):
    """卷子入库了，写报告那一步出了错（或者关了应用）：卷子在、题都在，报告要补得上，别的东西不能入两遍。"""
    elder, _ = family
    rig = Rig(container, [*TWO_QUESTIONS, DIAGNOSIS, INSIGHT])
    paper_id, view = await enter(rig, container, elder)
    original = papers._diagnose

    async def boom(*args, **kwargs):
        raise RuntimeError("模型接口不通")

    monkeypatch.setattr(papers, "_diagnose", boom)
    await rig.engine.confirm_paper(
        paper_id, view["confirmation"]["id"], status="accepted", items=draft_items(view)
    )

    view = rig.engine.paper_view(paper_id)
    assert view["paper"]["status"] == "ready" and len(view["items"]) == 2
    assert view["report"] is None and view["busy"] is False
    assert (view["can_resume"], view["can_reread"]) == (True, False)
    assert (view["stage"], view["error"]) == ("diagnose", REPORT_PENDING)
    row = rig.engine.paper_list(elder)[0]
    assert (row["report_pending"], row["stalled"]) == (True, False)
    assert rig.engine.paper_overview(elder)["attention"][-1]["what"] == "report_pending"
    rig.engine.check_paper(paper_id, "intake")  # 接口上的“接着写报告”不会被挡回去

    # 关应用打断的（启动时记成“应用关闭时中断”）也一样。
    with container.db.session() as db:
        fail_run(db, papers.latest_run(db, db.get(Paper, paper_id)), INTERRUPTED)
    assert rig.engine.paper_view(paper_id)["can_resume"] is True

    monkeypatch.setattr(papers, "_diagnose", original)
    await rig.engine.intake(paper_id)
    view = rig.engine.paper_view(paper_id)
    assert view["report"]["kind"] == "baseline" and view["error"] == ""
    assert (view["can_resume"], view["can_reread"], view["busy"]) == (False, False, False)
    row = rig.engine.paper_list(elder)[0]
    assert (row["report_pending"], row["stalled"], row["report_id"]) == (
        False,
        False,
        view["report"]["id"],
    )
    assert rig.engine.paper_overview(elder)["attention"] == []
    # 题目、错题、题库里的题、诊断都没有入两遍；卷面没有重读。
    with container.db.session() as db:
        assert len(papers.items_of_paper(db, db.get(Paper, paper_id))) == 2
        assert len(db.scalars(select(Mistake)).all()) == 1
        assert len(db.scalars(select(Question)).all()) == 2
        assert len(db.scalars(select(DiagnosisRow)).all()) == 1
    assert rig.roles().count("诊断员") == 1
    with pytest.raises(EngineError, match="已经入库"):
        await rig.engine.intake(paper_id)
    with pytest.raises(EngineError, match="已经入库"):
        rig.engine.check_paper(paper_id, "intake")


# ---------- 没有模型也能定的部分 ----------


def test_choices_and_marks_are_read_by_the_code():
    assert guards.choice_verdict("B", "B") == "correct"
    assert guards.choice_verdict("选 B", "（B）") == "correct"
    assert guards.choice_verdict("AC", "CA") == "correct"
    assert guards.choice_verdict("A", "B") == "wrong"
    assert guards.choice_verdict("x=2", "B") == ""  # 读不出选项字母就不判
    assert guards.teacher_mark("", score_full=None, score_got=None) == "none"
    assert guards.teacher_mark("✓", score_full=None, score_got=None) == "correct"
    assert guards.teacher_mark("✗ -2", score_full=None, score_got=None) == "wrong"
    assert guards.teacher_mark("半勾", score_full=None, score_got=None) == "partial"
    assert guards.teacher_mark("", score_full=10, score_got=6) == "partial"
    assert guards.teacher_mark("", score_full=10, score_got=10) == "correct"
    assert guards.teacher_mark("看不清的记号", score_full=None, score_got=None) == "none"


def test_diagnosis_only_covers_what_the_paper_touched():
    proposal = Diagnosis(
        findings=[
            DiagnosisFinding(kp_id=KP, status="shaky", evidence=" 第 2 题做错 "),
            DiagnosisFinding(kp_id="M9-99", status="missing", evidence="编的"),
            DiagnosisFinding(kp_id=KP2, status="mastered", evidence="  "),
        ],
        focus=["M9-99", KP, KP2],
    )
    checked, changes = guards.check_diagnosis(proposal, covered={KP, KP2})
    assert [finding.kp_id for finding in checked.findings] == [KP]
    assert checked.findings[0].evidence == "第 2 题做错" and checked.focus == [KP]
    assert {change.rule for change in changes} == {"diagnosis_finding", "diagnosis"}
    # 模型没给重点：代码按"不会在前"补上，最多三个。
    filled, changes = guards.check_diagnosis(
        proposal.model_copy(update={"focus": []}), covered={KP, KP2}
    )
    assert filled.focus == [KP]
    clean = Diagnosis(
        findings=[DiagnosisFinding(kp_id=KP, status="shaky", evidence="第 2 题做错")], focus=[KP]
    )
    assert guards.check_diagnosis(clean, covered={KP}) == (clean, [])


def test_a_question_continued_on_the_next_page_is_merged_back():
    readings = {
        "1": {"title": "卷子", "questions": [question("17", [0, 700, 1000, 990])]},
        "2": {"questions": [question("17", [0, 0, 1000, 120], answer="所以 x=2", continued=True)]},
        "3": {"failed": True, "questions": []},
    }
    title, items, notes = papers.assemble(readings)
    assert title == "卷子" and notes == ["第 3 页没能读出来"]
    assert len(items) == 1 and items[0]["student_answer"] == "所以 x=2"
    assert items[0]["boxes"] == [[1, [0, 700, 1000, 990]], [2, [0, 0, 1000, 120]]]


def test_a_question_with_a_blank_and_no_options_is_a_fill_in_question():
    blank = "若 $2x-3=5$，则 $x=$____"
    readings = {
        "1": {
            "questions": [
                # 录入员把填空题报成了选择题：没有选项、题干里有横线，由代码改回来。
                question("12", [0, 100, 1000, 160], stem=blank, kind="choice"),
                # 有选项的仍是选择题；没有横线的解答题不受影响。
                question(
                    "1",
                    [0, 200, 1000, 300],
                    stem=blank,
                    kind="choice",
                )
                | {"options": ["1", "2", "3", "4"]},
                question("15", [0, 400, 1000, 600], kind="fill"),
            ]
        }
    }
    _, items, _ = papers.assemble(readings)
    assert [item["kind"] for item in items] == ["fill", "choice", "fill"]


def test_cleaning_the_parents_items_keeps_only_what_is_sound():
    entries = [
        {
            "key": "1-0",
            "number": " 1 ",
            "stem": "解方程",
            "boxes": [[1, BOX1], [2, [5, 5, 5, 5]]],
            "kp_ids": [KP, "M9-99", KP],
            "tier": 9,
            "mark": "wrong",
            "score_full": None,
        },
        {"key": "1-1", "stem": "", "student_answer": ""},  # 家长删掉的题
        "不是一道题",
    ]
    cleaned = papers.clean_items(entries, {KP})
    assert len(cleaned) == 1
    entry = cleaned[0]
    assert entry["kp_ids"] == [KP] and entry["tier"] == 6 and entry["mark"] == "wrong"
    assert entry["boxes"] == [[1, BOX1]] and entry["number"] == "1"
    draft = [{"key": "1-0", "number": "1", "mark_source": "teacher"}]
    assert papers.unchecked(draft, [{"key": "1-0", "number": "1", "mark_checked": True}]) == []
    assert papers.unchecked(draft, [{"key": "1-0", "number": "1"}]) == ["1"]
    assert papers.unchecked(draft, []) == []  # 题被删了，不用核对
    with pytest.raises(ValueError, match="第 3 题有地方填得不对"):
        papers.clean_items([{"number": "3", "stem": "x", "score_full": 0}], {KP})


# ---------- 裁图 ----------


def test_a_crop_spans_the_whole_column_and_snaps_to_the_gap_between_lines():
    blank = crops.Page(Image.new("RGB", (640, 900), "white"))
    assert blank.columns == [(0, 640)]  # 没有墨迹的页按整页算

    page = crops.Page(Image.open(io.BytesIO(sheet())))
    ((left, right),) = page.columns
    assert left <= 60 and right >= 578
    # 上沿估在第 1 行的字下面一点（106‰ ≈ 95 像素，字在 82–89 像素）。
    # 离它最近的是第 1 行：上沿挪到这一行的上沿。
    # 下沿估在行间空白里（128‰ ≈ 115 像素）：离它最近的是字下面那条答题横线，下沿挪到横线的下沿。
    frame = page.frame([60, 106, 950, 128])
    assert 76 <= frame[1] <= 80 and 104 <= frame[3] <= 110
    assert frame[0] == 55 and frame[2] == 587  # 左右按整栏宽，两边各留 8‰
    piece = page.crop([60, 100, 950, 150])
    other = page.frame([60, 100, 950, 150])
    assert piece is not None and piece.size == (other[2] - other[0], other[3] - other[1])
    # 给模型细定位的放大图是 JPEG，范围比题目框上下各多 70‰。
    data, top, bottom = page.strip([60, 100, 950, 200])
    assert (top, bottom) == (30, 270) and data[:2] == b"\xff\xd8"
    guides = page.guides()
    assert len(guides) == 1 and len(guides[0]["gaps"]) >= 10


def test_two_columns_are_told_apart():
    font = ImageFont.load_default(size=20)
    image = Image.new("RGB", (1000, 600), "white")
    draw = ImageDraw.Draw(image)
    for row in range(8):
        draw.text((60, 40 + row * 60), "1. left column question text", fill="black", font=font)
        draw.text((560, 40 + row * 60), "2. right column question text", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    page = crops.Page(Image.open(buffer))
    assert len(page.columns) == 2
    left, right = page.columns
    assert left[0] < 100 and 300 < left[1] < 520 and 500 < right[0] < 600 and right[1] > 800
    # 框的中心落在右栏，就只裁右栏。
    frame = page.frame([560, 30, 760, 100])
    assert (frame[0], frame[2]) == (right[0] - 8, right[1] + 8)
    assert [column["x0"] for column in page.guides()] == [left[0], right[0]]


def test_pieces_of_a_question_across_pages_are_stacked():
    top = Image.new("RGB", (400, 100), "white")
    bottom = Image.new("RGB", (200, 50), "black")
    stacked = crops.stack([top, bottom])
    assert stacked.size == (400, 100 + crops.GAP + 100)
    assert stacked.getpixel((10, 50)) == (255, 255, 255) and stacked.getpixel((10, 130)) == (
        0,
        0,
        0,
    )


# ---------- 错题和复习 ----------


def test_a_mistake_gets_five_reviews_and_passing_them_all_masters_it(container, family):
    elder, _ = family
    with container.db.session() as db:
        first = mistakes.add(
            db,
            student_id=elder,
            source="session_item",
            source_id=7,
            origin="练习第 1 题",
            stem="解方程",
            kp_ids=[KP],
            tier=3,
            today=dates.parse("2026-12-12"),
        )
        again = mistakes.add(
            db,
            student_id=elder,
            source="session_item",
            source_id=7,
            origin="练习第 1 题",
            stem="解方程",
        )
        db.commit()
        assert again.id == first.id  # 同一道题只记一次
        empty = mistakes.add(db, student_id=elder, source="x", source_id=8, origin="x", stem="  ")
        assert empty is None  # 题干是空的不记
        reviews = db.scalars(
            select(Review).where(Review.mistake_id == first.id).order_by(Review.sequence)
        ).all()
        assert [review.interval_days for review in reviews] == [1, 3, 7, 15, 30]
        assert [review.due_day for review in reviews][:2] == ["2026-12-13", "2026-12-15"]
        for review in reviews:
            mistakes.settle(db, review, correct=True)
        db.commit()
        assert first.status == "mastered" and first.times_correct == 5


def test_failing_a_review_skips_the_rest_and_starts_a_new_cycle(container, family):
    elder, _ = family
    with container.db.session() as db:
        mistake = mistakes.add(
            db,
            student_id=elder,
            source="session_item",
            source_id=1,
            origin="x",
            stem="解方程",
            today=dates.parse("2026-12-12"),
        )
        db.commit()
        second = db.scalars(
            select(Review).where(Review.mistake_id == mistake.id, Review.sequence == 2)
        ).one()
        second.due_day = "2000-01-01"
        db.commit()
        assert [review.id for review in mistakes.due(db, elder)] == [second.id]
        mistakes.settle(db, second, correct=False)
        db.commit()
        statuses = {
            review.sequence: review.status
            for review in db.scalars(
                select(Review).where(Review.mistake_id == mistake.id, Review.cycle == 1)
            )
        }
        assert statuses == {number: "skipped" for number in range(1, 6)}  # 这一轮全部作废
        fresh = db.scalars(
            select(Review).where(Review.mistake_id == mistake.id, Review.cycle == 2)
        ).all()
        assert len(fresh) == 5 and all(review.status == "pending" for review in fresh)
        assert mistakes.due(db, elder) == []  # 新一轮明天才到期


# ---------- 接口 ----------

REAL_KP = "M6-0302"  # 真实知识库里的"一元一次方程及其解法"


@pytest.fixture
def app(tmp_path):
    """一台测试应用，知识库是真实的数据文件。剧本：读一页两道题，批改一次，诊断一次。"""
    application = App(tmp_path)
    real_tag = tag(REAL_KP)
    real_diagnosis = js(
        {
            "findings": [{"kp_id": REAL_KP, "status": "shaky", "evidence": "第 1 题对、第 2 题错"}],
            "focus": [REAL_KP],
        }
    )
    one_paper = [
        PAGE,
        locate(96, 204),
        real_tag,
        verify(),
        locate(198, 322),
        real_tag,
        verify(),
        WRONG,
        real_diagnosis,
    ]
    application.script(*one_paper, *one_paper)
    yield application
    application.close()


def upload_page(app, student_id: int) -> int:
    """上传一页有字的试卷照片。"""
    response = app.client.post(
        "/api/files",
        data={"student_id": str(student_id), "kind": "paper_page"},
        files={"file": ("page.jpg", sheet(), "image/jpeg")},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_a_paper_goes_in_through_the_api_and_ends_with_a_report(app):
    elder = app.child("陈舟")["id"]
    younger = app.child("陈溪")["id"]
    page_id = upload_page(app, elder)
    response = app.client.post(
        "/api/papers", json={"student_id": elder, "artifact_ids": [page_id], "title": "期中卷"}
    )
    assert response.status_code == 202, response.text
    view = response.json()
    assert view["paper"]["status"] == "confirming" and len(view["draft"]["items"]) == 2
    assert view["pages"][0]["url"].endswith(f"/api/files/{page_id}")

    listed = app.client.get("/api/papers", params={"student_id": elder}).json()
    assert listed[0]["title"] == "期中卷" and listed[0]["items"] == 0
    # 别的孩子看不到这份卷子。
    assert app.client.get("/api/papers", params={"student_id": younger}).json() == []

    confirmation_id = view["confirmation"]["id"]
    items = [{**item} for item in view["draft"]["items"]]
    response = app.client.post(
        f"/api/confirmations/{confirmation_id}",
        json={"status": "accepted", "items": items, "total_score": 100, "score": 90},
    )
    assert response.status_code == 202, response.text
    view = response.json()
    assert view["paper"]["status"] == "ready" and view["items"][0]["mark"] == "correct"
    report = app.client.get(f"/api/reports/{view['report']['id']}").json()
    assert report["kind"] == "baseline" and report["numbers"]["correct"] == 1
    proof = report["conclusions"][0]["evidence"][0]
    assert proof["paper_id"] == view["paper"]["id"] and proof["url"].startswith("/api/files/")
    assert (
        app.client.get("/api/reports", params={"student_id": elder}).json()[0]["id"] == report["id"]
    )

    # 再交一次：这张卡已经处理过了。
    again = app.client.post(f"/api/confirmations/{confirmation_id}", json={"status": "accepted"})
    assert again.status_code == 409
    # 入库的卷子改个分数可以，删不行。
    assert (
        app.client.patch(f"/api/papers/{view['paper']['id']}", json={"score": 95}).json()["paper"][
            "score"
        ]
        == 95
    )
    assert app.client.delete(f"/api/papers/{view['paper']['id']}").status_code == 409


def test_a_report_that_did_not_get_written_can_be_finished_through_the_api(app, monkeypatch):
    elder = app.child("陈舟")["id"]
    page_id = upload_page(app, elder)
    paper_id = app.client.post(
        "/api/papers", json={"student_id": elder, "artifact_ids": [page_id], "title": "月考卷"}
    ).json()["paper"]["id"]
    view = app.client.get(f"/api/papers/{paper_id}").json()
    items = [{**item} for item in view["draft"]["items"]]
    original = papers._diagnose

    async def boom(*args, **kwargs):
        raise RuntimeError("模型接口不通")

    monkeypatch.setattr(papers, "_diagnose", boom)
    response = app.client.post(
        f"/api/confirmations/{view['confirmation']['id']}",
        json={"status": "accepted", "items": items, "total_score": 100, "score": 90},
    )
    assert response.status_code == 202, response.text
    view = response.json()
    # 卷子入库了、题都在，只是报告没写出来：界面上看得出，也补得上。
    assert view["paper"]["status"] == "ready" and len(view["items"]) == 2
    assert view["report"] is None and view["can_resume"] is True
    assert view["error"] == REPORT_PENDING
    listed = app.client.get("/api/papers", params={"student_id": elder}).json()[0]
    assert (listed["report_pending"], listed["stalled"]) == (True, False)
    overview = app.client.get("/api/papers/overview", params={"student_id": elder}).json()
    assert [(row["paper_id"], row["what"], row["word"]) for row in overview["attention"]] == [
        (paper_id, "report_pending", "入库了，报告没写完")
    ]

    monkeypatch.setattr(papers, "_diagnose", original)
    response = app.client.post(f"/api/papers/{paper_id}/intake", json={})
    assert response.status_code == 202, response.text
    view = response.json()
    assert view["report"]["kind"] == "baseline" and view["can_resume"] is False
    assert (
        app.client.get("/api/papers/overview", params={"student_id": elder}).json()["attention"]
        == []
    )
    # 补完以后就是一份入库了的卷子。
    assert app.client.post(f"/api/papers/{paper_id}/intake", json={}).status_code == 409


def test_a_check_that_leaves_out_the_exam_day_keeps_the_one_given_when_the_paper_was_entered(
    app,
):
    elder = app.child("陈舟")["id"]
    entered = []
    for _ in range(2):
        page_id = upload_page(app, elder)
        response = app.client.post(
            "/api/papers",
            json={
                "student_id": elder,
                "artifact_ids": [page_id],
                "title": "月考卷",
                "exam_date": "2026-11-20",
            },
        )
        assert response.status_code == 202, response.text
        view = response.json()
        entered.append((view["confirmation"]["id"], draft_items(view)))

    # 没提考试日期：界面上的核对卡每次都带着，接口和脚本不一定。建档那天填的留着。
    confirmation_id, items = entered[0]
    response = app.client.post(
        f"/api/confirmations/{confirmation_id}", json={"status": "accepted", "items": items}
    )
    assert response.status_code == 202, response.text
    assert response.json()["paper"]["exam_date"] == "2026-11-20"
    # 交回来一个空的日期：家长在核对卡上把它去掉了，以他为准。
    confirmation_id, items = entered[1]
    response = app.client.post(
        f"/api/confirmations/{confirmation_id}",
        json={"status": "accepted", "items": items, "exam_date": ""},
    )
    assert response.status_code == 202, response.text
    assert response.json()["paper"]["exam_date"] == ""


def test_paper_page_guides_come_back_in_permille(app):
    elder = app.child()["id"]
    page_id = upload_page(app, elder)
    response = app.client.post("/api/papers", json={"student_id": elder, "artifact_ids": [page_id]})
    assert response.status_code == 202, response.text
    paper_id = response.json()["paper"]["id"]
    guides = app.client.get(f"/api/papers/{paper_id}/pages/1/guides")
    assert guides.status_code == 200 and guides.json()["page"] == 1
    assert len(guides.json()["columns"][0]["gaps"]) >= 10
    assert app.client.get(f"/api/papers/{paper_id}/pages/2/guides").status_code == 404


def test_a_paper_that_is_not_yours_is_not_found(app):
    elder, younger = app.child("陈舟")["id"], app.child("陈溪")["id"]
    page_id = app.photo(elder, kind="paper_page")["id"]
    paper_id = app.client.post(
        "/api/papers", json={"student_id": elder, "artifact_ids": [page_id]}
    ).json()["paper"]["id"]
    # 另一个孩子的页面照片不能拿去建这个孩子的卷子。
    other_page = app.photo(younger, kind="paper_page")["id"]
    refused = app.client.post(
        "/api/papers", json={"student_id": elder, "artifact_ids": [other_page]}
    )
    assert refused.status_code == 409
    assert app.client.delete(f"/api/papers/{paper_id}").status_code == 204
    assert app.client.get(f"/api/papers/{paper_id}").status_code == 404


# ---------- 老师判对的题先不解 ----------


async def test_a_question_the_teacher_marked_right_is_not_solved_until_it_is_needed(
    container, family
):
    """老师判对的题先不解：讲评只讲没拿到分的，参考解答用不上，而逐题先解占录卷开销的四成。"""
    elder, _ = family
    rig = Rig(
        container,
        [
            page(
                question("1", BOX1, answer="x=5", mark="✓ 10分"),
                question("2", BOX2, stem=STEM2, mark="✗"),
            ),
            locate(96, 204),
            tag(),
            locate(198, 322),
            tag(),
            verify(),  # 只解第 2 题
            DIAGNOSIS,
        ],
    )
    paper_id, view = await enter(rig, container, elder)
    first, second = view["draft"]["items"]
    assert first["solution_deferred"] is True and first["solution_steps"] == []
    assert not first.get("solution_missing") and (first["mark"], first["mark_source"]) == (
        "correct",
        "teacher",
    )
    assert second["solution_deferred"] is False and second["solution_steps"][0] == "移项，得 $3x=6$"
    assert len(rig.provider.seen) == 6

    # 核对时照老师判的对错收下：第一题还是不用解。
    await rig.engine.confirm_paper(
        paper_id,
        view["confirmation"]["id"],
        status="accepted",
        items=[{**first, "mark_checked": True}, {**second, "mark_checked": True}],
    )
    stored = rig.engine.paper_view(paper_id)["items"]
    assert rig.engine.paper_view(paper_id)["paper"]["status"] == "ready"
    assert (stored[0]["mark"], stored[0]["solution_steps"], stored[0]["question_id"]) == (
        "correct",
        [],
        None,
    )
    assert stored[1]["solution_steps"] and stored[1]["question_id"]


async def test_a_marked_right_question_changed_by_the_parent_is_solved_before_it_is_stored(
    container, family
):
    """核对时家长把老师判对的题改成了错：讲评和错题本要用参考解答，入库前把这一道补解了。"""
    elder, _ = family
    rig = Rig(
        container,
        [
            page(question("1", BOX1, answer="x=5", mark="✓ 10分")),
            locate(96, 204),
            tag(),
            verify(),  # 入库前补解
            DIAGNOSIS,
        ],
    )
    paper_id, view = await enter(rig, container, elder)
    first = view["draft"]["items"][0]
    assert first["solution_deferred"] is True and len(rig.provider.seen) == 3
    await rig.engine.confirm_paper(
        paper_id,
        view["confirmation"]["id"],
        status="accepted",
        # 家长顺手把题干改了：按改过的解。
        items=[{**first, "mark": "wrong", "mark_checked": True, "stem": "解方程 $3x+1=7$"}],
    )
    stored = rig.engine.paper_view(paper_id)["items"][0]
    assert (stored["mark"], stored["stem"]) == ("wrong", "解方程 $3x+1=7$")
    assert stored["solution_steps"] == ["移项，得 $3x=6$", "系数化为 1，得 $x=2$"]
    assert stored["question_id"] and len(rig.provider.seen) == 5
    with container.db.session() as db:
        mistake = db.scalar(
            select(Mistake).where(Mistake.source == "paper_item", Mistake.source_id == stored["id"])
        )
        assert mistake is not None and mistake.solution_steps == stored["solution_steps"]


async def test_the_solution_of_a_marked_right_question_can_be_asked_for_later(container, family):
    """入库以后想看老师判对那道题的解答：点一下再解。解不出来原话告诉家长，解出来也进题库。"""
    elder, _ = family
    gave_up = js(
        {
            "verdict": "fail",
            "reasons": ["题目条件不全"],
            "solution_steps": [],
            "final_answer": "",
            "key_idea": "",
        }
    )
    rig = Rig(
        container,
        [
            page(question("1", BOX1, answer="x=5", mark="✓ 10分")),
            locate(96, 204),
            tag(),
            DIAGNOSIS,
            gave_up,
            verify(),
        ],
    )
    paper_id, view = await enter(rig, container, elder)
    first = view["draft"]["items"][0]
    await rig.engine.confirm_paper(
        paper_id,
        view["confirmation"]["id"],
        status="accepted",
        items=[{**first, "mark_checked": True}],
    )
    stored = rig.engine.paper_view(paper_id)["items"][0]
    assert (stored["solution_steps"], stored["question_id"]) == ([], None)
    seen = len(rig.provider.seen)

    with pytest.raises(EngineError, match="验题员没能解出这道题：题目条件不全"):
        await rig.engine.solve_paper_item(paper_id, stored["id"])
    assert rig.engine.paper_view(paper_id)["items"][0]["solution_steps"] == []
    assert len(rig.provider.seen) == seen + 1

    solved = (await rig.engine.solve_paper_item(paper_id, stored["id"]))["items"][0]
    assert solved["solution_steps"] == ["移项，得 $3x=6$", "系数化为 1，得 $x=2$"]
    assert solved["final_answer"] == "x=2" and solved["question_id"]
    # 已经解好了：再点不多花调用。
    again = (await rig.engine.solve_paper_item(paper_id, stored["id"]))["items"][0]
    assert (
        again["solution_steps"] == solved["solution_steps"] and len(rig.provider.seen) == seen + 2
    )

    with pytest.raises(EngineError, match="这份卷子上没有这道题"):
        await rig.engine.solve_paper_item(paper_id, stored["id"] + 100)


def test_the_solution_of_a_marked_right_question_can_be_asked_for_through_the_api(tmp_path):
    """老师判对的题录卷时先不解；入库以后想看，卷子页上点“解出来”。"""
    application = App(tmp_path)
    application.script(
        page(question("1", BOX1, answer="x=5", mark="✓ 10分")),
        locate(96, 204),
        tag(REAL_KP),
        js(
            {
                "findings": [{"kp_id": REAL_KP, "status": "solid", "evidence": "第 1 题对"}],
                "focus": [],
            }
        ),
        verify(),
    )
    try:
        elder = application.child("陈舟")["id"]
        page_id = upload_page(application, elder)
        view = application.client.post(
            "/api/papers", json={"student_id": elder, "artifact_ids": [page_id]}
        ).json()
        item = view["draft"]["items"][0]
        assert item["solution_deferred"] is True and item["solution_steps"] == []
        view = application.client.post(
            f"/api/confirmations/{view['confirmation']['id']}",
            json={"status": "accepted", "items": [{**item, "mark_checked": True}]},
        ).json()
        stored = view["items"][0]
        assert (stored["mark"], stored["solution_steps"], stored["question_id"]) == (
            "correct",
            [],
            None,
        )
        # 入库以后点“解出来”：解出来，也进了题库。
        response = application.client.post(
            f"/api/papers/{view['paper']['id']}/items/{stored['id']}/solve"
        )
        assert response.status_code == 202, response.text
        solved = response.json()["items"][0]
        assert solved["solution_steps"][0] == "移项，得 $3x=6$" and solved["question_id"]
        assert (
            application.client.post(
                f"/api/papers/{view['paper']['id']}/items/{stored['id'] + 1}/solve"
            ).status_code
            == 409
        )
    finally:
        application.close()
