# 作者: Niles Yang，商用必究
from __future__ import annotations

import pytest

from app.agents.roles import (
    DEFAULT_THINKING,
    DIAGNOSER,
    DRAFT,
    DRAFTSMAN,
    GRADER,
    GUIDE,
    JUDGE,
    MEMORY_KEEPER,
    READER,
    RECOMMENDER,
    ROLES,
    SETTER,
    TAGGER,
    THINKING_BY_ROLE,
    THINKING_BY_TASK,
    TUTOR,
    VERIFIER,
    RoleRequest,
    RoleSpec,
    answer_check_request,
    call_role,
    coach_request,
    diagnosis_request,
    draft_request,
    draftsman_request,
    figure_check_request,
    grading_request,
    guide_request,
    normalise_grading,
    question_reading_request,
    recommendation_request,
    review_request,
    summary_request,
    tagging_request,
    text_grading_request,
    thinking_for,
    tutor_system_prompt,
    verification_request,
    work_reading_request,
)
from app.agents.schemas import GradingResult
from app.figures import Figure
from app.figures.examples import GEOMETRY
from app.grades import grade_label
from app.harness import qtypes
from app.harness.qtypes import Form
from app.llm.images import image_part
from app.llm.mock import MockProvider
from app.llm.scripted import ScriptedProvider
from app.llm.types import Thinking
from app.llm.usage import InMemoryRecorder, LoggingProvider
from app.packs import load_subject_pack, prompt_keys, stage_for_grade

PACK = load_subject_pack("math")
SIXTH = grade_label(6)
IMAGE = image_part(b"not-really-a-jpeg")


def every_request() -> list[tuple[str, RoleRequest]]:
    """每个角色在这一轮会发出的每一种请求。"""
    return [
        (
            TUTOR,
            coach_request(
                PACK,
                stage_for_grade(6),
                coach_name="阿基米德",
                student_name="小舟",
                grade_label=SIXTH,
                context="## 学习卡\n喜欢足球",
            ),
        ),
        (READER, question_reading_request(PACK, images=[IMAGE])),
        (READER, work_reading_request(PACK, images=[IMAGE])),
        (
            TAGGER,
            tagging_request(
                PACK,
                question_text="求直线 $y=2x+1$ 的斜率",
                knowledge_points=[("M8-03", "一次函数")],
            ),
        ),
        (SETTER, draft_request(PACK, knowledge_point="一元一次方程", grade_label=SIXTH, tier=2)),
        (VERIFIER, verification_request(PACK, stem="解方程 $x+1=2$", grade_label=SIXTH)),
        (DRAFTSMAN, draftsman_request(PACK, stem="如图，AB=AC", solution="作高", need="both")),
        (
            VERIFIER,
            review_request(
                PACK,
                stem="阅读下面的文章",
                answer="最终答案：(1) B\n\n解答：\n- 在第一段",
                grade_label=SIXTH,
                tier=4,
            ),
        ),
        (
            JUDGE,
            answer_check_request(PACK, stem="求速度", mine="5 m/s", theirs="5 米/秒"),
        ),
        (GRADER, grading_request(PACK, question="q", reference_solution="a", images=[IMAGE])),
        (
            GRADER,
            text_grading_request(PACK, question="q", reference_solution="a", steps_text="x+1=2"),
        ),
        (MEMORY_KEEPER, summary_request(PACK, transcript="做了两题")),
        (DIAGNOSER, diagnosis_request(PACK, answer_log="做了一题")),
        (RECOMMENDER, recommendation_request(PACK, student_notes="喜欢足球", catalogue="（空）")),
        (
            GUIDE,
            guide_request(
                PACK,
                contents=[("setup", "开始之前")],
                status=["模型：已经接上"],
                passages=[("setup", "开始之前 › 接上模型", "存密钥。设置页的“密钥”一栏")],
                asked=[],
                question="密钥在哪里填",
            ),
        ),
    ]


def user_text(request: RoleRequest) -> str:
    parts: list[str] = []
    for message in request.messages[1:]:
        content = message["content"]
        if isinstance(content, str):
            parts.append(content)
        else:
            parts.extend(part["text"] for part in content if part.get("type") == "text")
    return "\n".join(parts)


@pytest.mark.parametrize(("role", "sent"), every_request(), ids=lambda value: str(value))
def test_every_request_opens_with_that_roles_own_prompt(role, sent):
    assert sent.spec.name == role
    assert sent.spec.prompt in prompt_keys() or sent.spec.prompt in PACK.prompts
    assert sent.messages[0]["role"] == "system"
    assert role in sent.system
    assert sent.messages[-1]["role"] == "user"


def test_every_role_with_a_thinking_level_sends_a_request():
    # 画图员不在 ROLES 里：它只有一种事，和“解题员”那些一样单独列着。
    assert set(THINKING_BY_ROLE) == {spec.name for spec in ROLES.values()} | {DRAFT.name}
    assert set(THINKING_BY_ROLE) == {role for role, _ in every_request()}


@pytest.mark.parametrize(("role", "sent"), every_request(), ids=lambda value: str(value))
async def test_every_role_is_called_with_its_own_thinking_level_and_logged_under_its_name(
    role, sent
):
    recorder = InMemoryRecorder()
    provider = LoggingProvider(ThinkingSpy(), recorder)
    value = await call_role(provider, sent, student_id=3)
    assert isinstance(value, sent.spec.schema)
    assert provider.thinking_seen == [thinking_for(role, sent.spec.id)]
    context = recorder.records[0].context
    assert (context.purpose, context.role, context.student_id) == (sent.spec.purpose, role, 3)


def test_each_role_gets_its_own_thinking_effort():
    # 教练每轮都要回话，用中档；录入员是认字，用低档。
    assert thinking_for(TUTOR) == Thinking(enabled=True, effort="medium")
    assert thinking_for(READER) == Thinking(enabled=True, effort="low")
    assert thinking_for(RECOMMENDER) == Thinking(enabled=True, effort="medium")
    # 向导答的是“这个怎么用”：答错了家长白忙一场，也要准。
    for precise in (TAGGER, GRADER, MEMORY_KEEPER, DIAGNOSER, GUIDE, VERIFIER):
        assert thinking_for(precise) == Thinking(enabled=True, effort="high")
    # 没有单独配置的角色用默认强度。
    assert thinking_for("旁白") == DEFAULT_THINKING


def test_drafting_and_checking_drafts_think_less_but_solving_the_childs_own_question_does_not():
    """出题这条线（出题、给出题员的题把关）降到中档，省 token；孩子拍来的题照旧用最高档。"""
    medium = Thinking(enabled=True, effort="medium")
    high = Thinking(enabled=True, effort="high")
    assert thinking_for(SETTER, "setter") == medium
    assert thinking_for(VERIFIER, "verifier") == medium
    assert thinking_for(VERIFIER, "review") == medium
    # 验题员是同一个岗位：解学生拍来的题、核对教练说的事实，想的一样深，没有跟着降。
    assert thinking_for(VERIFIER, "solver") == high
    assert thinking_for(VERIFIER, "fact_check") == high
    # 读题、挂知识点、批改也没有跟着降。
    assert thinking_for(READER, "reader") == Thinking(enabled=True, effort="low")
    for role, task in ((TAGGER, "tagger"), (GRADER, "grader")):
        assert thinking_for(role, task) == high


def test_only_tasks_that_exist_can_have_their_own_thinking_level():
    """按事配的强度要是写错了编号，就永远不会生效，也没人发现：编号必须是真有的事。"""
    import app.agents.roles as module

    known = {spec.id for spec in ROLES.values()}
    known |= {spec.id for spec in vars(module).values() if isinstance(spec, RoleSpec)}
    assert set(THINKING_BY_TASK) <= known


def test_grader_sees_the_work_but_not_the_student_profile():
    request = grading_request(
        PACK,
        question="解方程 $x^2-4=0$",
        reference_solution="$x=\\pm 2$",
        images=[image_part(b"not-really-a-jpeg")],
    )
    assert "批改员" in request.system and "运算失误" in request.system
    assert "不要猜测学生的水平" in request.system
    # 消息里只有题目、参考解答和作答图片，没有学生档案。
    assert [message["role"] for message in request.messages] == ["system", "user"]
    content = request.messages[1]["content"]
    assert content[0]["text"].count("##") == 2
    assert content[1]["type"] == "image_url"


def test_grading_without_an_image_is_rejected():
    with pytest.raises(ValueError):
        grading_request(PACK, question="q", reference_solution="a", images=[])


def test_tagger_gets_the_tiers_and_the_knowledge_point_list():
    request = tagging_request(
        PACK, question_text="求直线 $y=2x+1$ 的斜率", knowledge_points=[("M8-03", "一次函数")]
    )
    assert "标注员" in request.system
    assert "M8-03：一次函数" in request.system
    assert "3：综合应用" in request.system


def test_error_type_from_the_pack_is_kept():
    grading = GradingResult(
        final_correct=False, first_error_step=1, error_type="operation", steps=[]
    )
    assert normalise_grading(grading, PACK) is grading


async def test_unknown_error_type_is_sorted_into_other_with_a_note():
    result = await call_role(
        MockProvider(), grading_request(PACK, question="q", reference_solution="a", images=[IMAGE])
    )
    # 模拟模型给出的错因不在分类里，被归到 other 并留下说明。
    result = normalise_grading(result, PACK)
    assert result.error_type == "other"
    assert "不在分类里" in result.comment


def test_coach_gets_the_history_between_the_system_prompt_and_the_current_context():
    history = [
        {"role": "user", "content": "这题我不会"},
        {"role": "assistant", "content": "先看看已知条件有哪些"},
    ]
    request = coach_request(
        PACK,
        stage_for_grade(6),
        coach_name="阿基米德",
        student_name="小舟",
        grade_label=SIXTH,
        context="## 学习卡\n喜欢足球\n\n## 默认下一步\ncontinue_problem",
        history=history,
    )
    assert request.messages == [
        request.messages[0],
        *history,
        {"role": "user", "content": request.messages[-1]["content"]},
    ]
    # 学生的情况放在这一轮的局面里，不写进岗位说明。
    assert "喜欢足球" not in request.system
    assert "喜欢足球" in request.messages[-1]["content"]


def test_text_grading_sends_the_work_as_plain_text():
    request = text_grading_request(PACK, question="q", reference_solution="a", steps_text="x+1=2")
    assert isinstance(request.messages[1]["content"], str)
    assert "## 学生作答（文字）\nx+1=2" in request.messages[1]["content"]
    assert "转写成文字" in request.system


def test_the_two_readers_ask_for_different_things_and_formats():
    question = question_reading_request(PACK, images=[IMAGE])
    work = work_reading_request(PACK, images=[IMAGE])
    assert question.spec.schema is not work.spec.schema
    assert question.spec.name == work.spec.name == READER
    assert "读出这张图里的题目" in user_text(question)
    assert "手写作答" in user_text(work)


def test_the_verifier_never_sees_the_setters_solution():
    request = verification_request(PACK, stem="解方程 $x+1=2$", grade_label=SIXTH)
    assert len(request.messages) == 2
    text = user_text(request)
    assert "解方程 $x+1=2$" in text and SIXTH in text
    assert "参考解答" not in text and "solution" not in text


def test_the_setter_is_told_the_tier_and_what_not_to_repeat():
    request = draft_request(
        PACK,
        knowledge_point="一元一次方程",
        grade_label=SIXTH,
        tier=2,
        variant_of="解方程 $x+1=2$",
        avoid=["解方程 $x-3=0$"],
    )
    text = user_text(request)
    assert "一元一次方程" in text and "2：直接应用" in text
    assert "变式题" in text and "解方程 $x+1=2$" in text
    assert "- 解方程 $x-3=0$" in text


def test_the_setter_is_told_what_the_child_likes_only_to_pick_a_setting():
    """他喜欢的球队、感兴趣的事给出题员看，只管题目的情境和选材；没有就不出这一段。"""
    plain = user_text(
        draft_request(PACK, knowledge_point="一元一次方程", grade_label=SIXTH, tier=2)
    )
    assert "这个孩子感兴趣的" not in plain
    liked = user_text(
        draft_request(
            PACK,
            knowledge_point="一元一次方程",
            grade_label=SIXTH,
            tier=2,
            flavour="喜欢足球，支持申花",
        )
    )
    assert "## 这个孩子感兴趣的（只用来说定题目的情境和选材，不管考什么、出多难）" in liked
    assert "喜欢足球，支持申花" in liked and "用不上不勉强" in liked


def test_short_answer_types_are_told_what_a_hard_question_means_for_them():
    """真实模型试出来的：不说清楚，第 5 档的选择、填空会被验题员嫌“没分小问”而打回。"""
    asked = user_text(
        draft_request(
            PACK,
            knowledge_point="一元一次方程",
            grade_label=SIXTH,
            tier=5,
            form=Form(qtype=qtypes.CHOICE),
        )
    )
    assert "这一道是选择题，只答一个短答案，不分小问" in asked
    checked = user_text(
        verification_request(
            PACK, stem="下列说法正确的是（　）", grade_label=SIXTH, tier=5, qtype=qtypes.FILL
        )
    )
    assert "这一道是填空题，只答一个短答案" in checked and "“多个小问”对它不适用" in checked
    # 解答题可以分小问，用不着另说。
    solve = user_text(
        draft_request(
            PACK,
            knowledge_point="一元一次方程",
            grade_label=SIXTH,
            tier=5,
            form=Form(qtype=qtypes.SOLVE),
        )
    )
    assert "不分小问" not in solve
    assert "不分小问" not in user_text(
        verification_request(PACK, stem="解方程", grade_label=SIXTH, tier=5, qtype=qtypes.SOLVE)
    )
    # 没说档位（不出题、只解题的时候）就不提档位怎么对照。
    assert "不分小问" not in user_text(
        verification_request(PACK, stem="解方程", grade_label=SIXTH, qtype=qtypes.CHOICE)
    )


async def test_a_broken_model_reply_surfaces_as_an_error_to_the_caller():
    provider = ScriptedProvider(["我不知道"])
    with pytest.raises(Exception, match="GradingResult"):
        await call_role(
            provider, grading_request(PACK, question="q", reference_solution="a", images=[IMAGE])
        )


def test_tutor_prompt_names_the_role_and_the_hard_rules():
    prompt = tutor_system_prompt(
        PACK,
        stage_for_grade(6),
        coach_name="阿基米德",
        student_name="小舟",
        grade_label=SIXTH,
    )
    assert prompt.startswith("你是阿基米德")
    assert "教练" in ROLES["tutor"].name


class ThinkingSpy(MockProvider):
    """记下每次调用传进来的思考参数。"""

    def __init__(self) -> None:
        super().__init__()
        self.thinking_seen: list = []

    async def chat(
        self, messages, *, temperature=None, max_tokens=None, json_format=None, thinking=None
    ):
        self.thinking_seen.append(thinking)
        return await super().chat(
            messages, temperature=temperature, max_tokens=max_tokens, json_format=json_format
        )


def test_locating_a_question_on_a_paper_does_not_think():
    """录卷时定题框是照着刻度读数，不用想。真实模型对照过：不思考输出少五十多倍，还更准
    （见 THINKING_BY_TASK 里的注）。整页读卷照旧要想一想版面。"""
    assert thinking_for(READER, "paper_locator") == Thinking(enabled=False, effort="low")
    assert thinking_for(READER, "paper_reader") == Thinking(enabled=True, effort="low")


def test_everything_about_figures_thinks_carefully():
    """跟画图有关的一律高档（用户定的：正确性第一，速度第二）：出题流程、解题辅导里的画图员，
    解题辅导里核对图的验题员。出题时验题员顺便核对图，照旧是中档。"""
    high = Thinking(enabled=True, effort="high")
    assert thinking_for(DRAFTSMAN, DRAFT.id) == high
    sent = draftsman_request(PACK, stem="如图，AB=AC", solution="作高", need="both")
    assert sent.spec == DRAFT
    check = figure_check_request(PACK, stem="如图，AB=AC", figure_note="", figure="画的清单")
    assert (check.spec.id, check.spec.name) == ("figure_check", VERIFIER)
    assert thinking_for(VERIFIER, check.spec.id) == high
    assert thinking_for(VERIFIER, "verifier") == Thinking(enabled=True, effort="medium")


def test_the_draftsman_is_shown_its_last_draft_when_asked_to_fix_it():
    """被打回的只改不重画（用户定的）：上一稿的画法和毛病一起给它，叫它只改说错的那一处；
    照上一稿改的时候不再给例子，免得引着它另画一张。"""
    fresh = draftsman_request(PACK, stem="如图，AB=AC", solution="作高", need="both")
    fixed = draftsman_request(
        PACK,
        stem="如图，AB=AC",
        solution="作高",
        need="both",
        feedback="验题员说图和题目对不上：AB 和 AC 画得不一样长",
        previous=Figure(**GEOMETRY),
    )
    text = fixed.messages[-1]["content"]
    assert "## 上一稿的画法" in text and '"pts": ["A", "D"]' in text  # 它上一稿，整份
    assert "验题员说图和题目对不上：AB 和 AC 画得不一样长" in text
    assert "照上一稿改，不要从头另画" in text and "交出改好的整份画法" in text
    assert "## 例子" not in text and "## 例子" in fresh.messages[-1]["content"]
    # 只带毛病、不带上一稿的（第一稿就被程序退回去的），照旧给例子。
    assert fixed.spec == fresh.spec == DRAFT
