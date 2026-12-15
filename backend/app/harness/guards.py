# 作者: Niles Yang，商用必究
"""把关：模型说了不算，过了这里的才算。文件后面是兜底：拿不到模型结果时顶上去的东西。

把关全部是纯函数，只改写模型的提议、记下改动，自己不调用模型。
拿不准的地方不改成另一种猜法，而是交给人工确认（needs_confirmation）。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Container, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.agents.roles import normalise_grading
from app.agents.schemas import (
    AnswerCheck,
    CoachAction,
    CoachTurn,
    ConsolidationProposal,
    Diagnosis,
    DiagnosisFinding,
    DraftQuestion,
    ExploreNote,
    ExtensionDigest,
    FactCheck,
    FactVerdict,
    GradingResult,
    MemoryMerge,
    MonthlyLetter,
    PaperPage,
    QuestionTag,
    Recommendation,
    RecommendedItem,
    ReviewOrder,
    RubricGrade,
    RubricPoint,
    SessionSummary,
    SummaryError,
    SummaryNote,
    TranscribedQuestion,
    TranscribedWork,
    Verification,
)
from app.harness import qtypes
from app.harness.invoke import Change, Fallback
from app.harness.text import (
    answer_key,
    answer_parts,
    answers_agree,
    cued_answers,
    echoes_student,
    leaks_answer,
    literally_same,
    similarity,
    uncovered,
)
from app.llm.base import StructuredOutputError
from app.packs import SubjectPack

UNCLEAR_MARK = "[看不清]"

# 提示一共四级，第四级是完整解答；点了四级就等于同意看答案。
HINT_LEVELS = 4

# 泄露答案时换上的话。轮换着用，免得每次都一模一样。
TRY_AGAIN = (
    "答案先不急着看，再自己推一步试试。",
    "很接近了，再检查一下这一步。",
    "先把这一步自己写完，写完告诉我。",
)

# 评判学生本人的词。记忆里只留发生过的具体的事，不留标签。
# 说孩子不好的：否认这种说法的话（“不是笨”“别说自己懒”）是在接住孩子，不算评判。
LABELS = ("粗心", "马虎", "不认真", "不努力", "态度", "笨", "懒", "配合度", "不配合")
# 夸的词也是标签；反过来用（“不聪明”“没有天赋”）是在损人。两个方向都不留。
PRAISE = ("聪明", "天才", "天赋")
_DENIALS = ("不", "别", "并非", "没", "怎么会", "怎能", "难道", "哪")
_CLAUSE = re.compile(r"[，。；,;!！?？：:—…\n]+")
# 模型报出来的数字不采信：掌握度和正确率由代码算。
# 学生还没动过的题，教练想换时说这句话。
STAY = "这道题先不换。从你自己会的那一步开始试试。"
# 讲评试卷时：一上来就讲，换成先问思路；说的答案和参考解答对不上，那句话不放出来。
ASK_THOUGHT = "这道题你当时是怎么想的？说说你的思路，做到哪一步卡住了。"
WRONG_ANSWER = "刚才那段我讲得不对，先别记。这道题以核对过的参考解答为准，我把它贴出来。"
# 讲评试卷时学生说懂了、想跳过，教练还想接着讲：照学生的来。
SKIP_OK = "好，这一题过。"
# 他自己做对了较难的一题：先回顾一步再换题（见 check_coach_turn 的 reflect）。教练急着换题，题留着。
REFLECT_HOLD = "先别急着换题：回顾一下，刚才是哪个条件让你想到这样做的？"
# 盲测：题卡上不写考哪个知识点，教练也不许说。说了就换成这句。
BLIND_REPLY = "先自己做：看看条件，想想该用学过的哪一样。"

NUMBER_CLAIM = re.compile(r"\d+\s*%|百分之|掌握度|正确率")


@dataclass(frozen=True)
class CoachVerdict:
    """教练这一轮过关后的结果。"""

    turn: CoachTurn
    hint_level: int = 0  # 实际生效的提示等级，0 表示这一轮没有提示
    changes: list[Change] = field(default_factory=list)


@dataclass(frozen=True)
class GradingVerdict:
    """批改过关后的结果。needs_confirmation 为真时要请人确认后再用。"""

    result: GradingResult
    needs_confirmation: bool = False
    changes: list[Change] = field(default_factory=list)


@dataclass(frozen=True)
class QuestionVerdict:
    """一道新题能不能进题库。

    mismatch 为真：验题员判了合格、难度也对、知识点也都用上了，只有出题员和验题员的答案
    照写法比不出一致。这种可以请核对员再看一遍（见 pipelines._second_opinion）。
    by_rules 为真：收下了，可两边的答案不是一字不差，是这里的规则算出来“意思一样”的。
    规则也会看走眼，所以这种也请核对员判一遍；没接模型时就照规则的来。
    """

    accepted: bool
    reason: str
    changes: list[Change] = field(default_factory=list)
    mismatch: bool = False
    by_rules: bool = False


def check_coach_turn(
    proposal: CoachTurn,
    *,
    final_answer: str,
    solution_steps: Sequence[str] = (),
    requested_hint_level: int = 0,
    view_solution: bool = False,
    turn_index: int = 0,
    unattempted: bool = False,
    solved: bool = False,
    stay_text: str = STAY,
    reviewing: bool = False,
    explaining: bool = False,
    exploring: bool = False,
    skip_allowed: bool = False,
    student_skips: bool = False,
    variant_allowed: bool = False,
    stated_answer: str = "",
    recent: str = "",
    helping: bool = False,
    reflect: str = "",
    secrets: Sequence[str] = (),
) -> CoachVerdict:
    """教练的一轮提议。

    学生没有点“看解答”（也没有点四级提示），就不能出现答案，也不能讲解。
    学生自己已经做对了，就不一样了：这时可以和他讨论答案，追问他是怎么想的。
    提示等级不能超过学生这一轮点过的等级。
    学生还没交过的题，教练不能替他跳过：刚出的题、刚确认的题都算。
    stay_text 是拦下时对学生说的话；解题辅导里说的话不一样（那道题本来就是学生带来的）。

    reviewing 是在讲评试卷：学生还没说当时的思路就漏了答案，换成先问思路的一句话。
    讲评中（explaining）：可以讲，可以说答案，但说的最终答案要和核对过的参考解答对得上，
    对不上的那句不放出来。学生说懂了、想跳过（student_skips），教练照办。
    skip_allowed、variant_allowed 是讲评里才有的：没讲过的题也能过，讲过的题能做变式题。
    helping 是解题辅导（题是学生自己带来的）：学生刚说过的那一步，教练可以确认一句，不算漏答案。
    recent 是学生刚说的话：解题辅导里、学生给你看做到一半的过程时才给。
    给了，他写过的答案教练可以确认。

    reflect 是做对了较难的一题之后的回顾：ask 是刚做对、还没回顾——教练急着换题的，题留着
    （学生自己点“换一题”照样换，那是引擎的事）；wrap 是回顾过了，换下一题。
    secrets 是这一轮教练不许说出口的名字（盲测里的知识点）：说了，那句不放出来。
    """
    changes: list[Change] = []
    turn = proposal
    answer_allowed = view_solution or requested_hint_level >= HINT_LEVELS or solved or explaining
    leaked = leaks_answer(
        turn.reply, final_answer=final_answer, solution_steps=solution_steps
    ) and not (
        (helping or recent)
        and echoes_student(
            turn.reply,
            final_answer=final_answer,
            solution_steps=solution_steps,
            recent=recent,
        )
    )
    if not answer_allowed and (turn.next_action is CoachAction.EXPLAIN or leaked):
        changes.append(
            Change("answer_leak", "学生没有点“看解答”，模型给了答案或要讲解；改回让学生继续试")
        )
        turn = turn.model_copy(
            update={
                "next_action": CoachAction.CONTINUE_PROBLEM,
                "reply": ASK_THOUGHT if reviewing else TRY_AGAIN[turn_index % len(TRY_AGAIN)],
                "hint_level": None,
            }
        )

    if explaining and (
        wrong := answer_conflict(
            stated_answer, turn.reply, final_answer=final_answer, recent=recent
        )
    ):
        changes.append(
            Change(
                "answer_mismatch",
                f"讲评里说的最终答案“{wrong}”和核对过的参考解答“{final_answer}”对不上，"
                "这句话没有放出来",
            )
        )
        turn = turn.model_copy(update={"reply": WRONG_ANSWER, "stated_answer": ""})

    if (
        skip_allowed
        and student_skips
        and turn.next_action
        not in (
            CoachAction.NEXT_PROBLEM,
            CoachAction.END_SESSION,
            CoachAction.TRY_VARIANT,
        )
    ):
        changes.append(
            Change("student_skip", "学生说这道题懂了或者想跳过，模型还想接着讲；照学生的换下一题")
        )
        turn = turn.model_copy(
            update={"next_action": CoachAction.NEXT_PROBLEM, "reply": SKIP_OK, "hint_level": None}
        )

    if (
        unattempted
        and not skip_allowed
        and turn.next_action
        in (
            CoachAction.NEXT_PROBLEM,
            CoachAction.CHANGE_DIFFICULTY,
        )
    ):
        changes.append(
            Change("skip_unattempted", "学生还没交过这道题，模型就要换题；题留着，让学生先试")
        )
        turn = turn.model_copy(
            update={
                "next_action": CoachAction.CONTINUE_PROBLEM,
                "reply": stay_text,
                "target": "",
                "hint_level": None,
            }
        )

    if (explaining or exploring) and turn.next_action is CoachAction.GIVE_HINT:
        # 讲评里教练用“给提示”的形式指出错在哪：讲评本来就是讲，当作普通的话，不挂“提示”的牌子。
        changes.append(
            Change("review_hint", "讲评里教练按“提示”说话；讲评本来就是讲，当作普通的话")
        )
        turn = turn.model_copy(
            update={"next_action": CoachAction.CONTINUE_PROBLEM, "hint_level": None}
        )

    level = 0
    if turn.next_action is CoachAction.GIVE_HINT:
        level = turn.hint_level or 1
        if requested_hint_level <= 0:
            if level > 1:
                changes.append(
                    Change("unprompted_hint", "学生没有点提示，模型自己给了具体的提示；按一级记")
                )
            level = 1
        elif level > requested_hint_level:
            changes.append(
                Change("hint_level", f"提示等级超过了学生点的 {requested_hint_level} 级，已降回")
            )
            level = requested_hint_level
    elif turn.hint_level is not None:
        changes.append(Change("stray_hint_level", "这一轮不是给提示，却带了提示等级，已去掉"))

    if turn.next_action is CoachAction.TRY_VARIANT and not variant_allowed:
        changes.append(
            Change(
                "variant_refused",
                "这里做不了变式题（不在讲评试卷，或者这道题没有排着的复习）；接着讲",
            )
        )
        turn = turn.model_copy(update={"next_action": CoachAction.CONTINUE_PROBLEM})

    # stay 是教练觉得这次先不升：下一题留在这一档。
    if turn.next_action is CoachAction.CHANGE_DIFFICULTY and turn.target not in (
        "easier",
        "harder",
        "stay",
    ):
        changes.append(
            Change("difficulty_target", f"调整难度的方向“{turn.target}”无效，改为继续当前题目")
        )
        turn = turn.model_copy(update={"next_action": CoachAction.CONTINUE_PROBLEM, "target": ""})

    if (
        reflect == "ask"
        and not (skip_allowed and student_skips)  # 他自己说要下一题：照他，不留
        and (
            turn.next_action is CoachAction.NEXT_PROBLEM
            or (turn.next_action is CoachAction.CHANGE_DIFFICULTY and turn.target == "harder")
        )
    ):
        # 做对了较难的一题，最涨能力的是回头看一眼；教练夸一句就换题（或者说“下一题更难”），
        # 这一步就跳过去了。教练说要退一档的照它：那是它看着孩子累了，另有打算。
        changes.append(
            Change("reflect_hold", "学生独立做出了较难的一题，教练急着换题；题留着，先回顾一步")
        )
        turn = turn.model_copy(update={"next_action": CoachAction.CONTINUE_PROBLEM, "target": ""})

    said_secret = next((name for name in secrets if name and name in turn.reply), "")
    if said_secret:
        changes.append(Change("blind_leak", f"盲测里教练说出了“{said_secret}”；那句话没放出来"))
        turn = turn.model_copy(update={"reply": BLIND_REPLY, "hint_level": None})

    if not turn.reply.strip():
        changes.append(Change("empty_reply", "模型回了一句空话，换上固定的话"))
        turn = turn.model_copy(update={"reply": TRY_AGAIN[turn_index % len(TRY_AGAIN)]})

    if turn.hint_level != (level or None):
        turn = turn.model_copy(update={"hint_level": level or None})
    return CoachVerdict(turn, level, changes)


def answer_conflict(stated: str, reply: str, *, final_answer: str, recent: str = "") -> str:
    """讲评里说的最终答案和核对过的参考解答对不上时，返回对不上的那个；对得上返回空串。

    看两处：模型自己报的 stated（它说这道题的答案是什么），和话里明说“答案是……”的。
    话里明说的那个要是学生刚说过（教练追问一句、学生答了，教练说“对，答案是 10”），
    说的是追问的那道小题，不算。
    """
    if not final_answer:
        return ""
    heard = answer_key(recent)
    for at, value in enumerate((stated, *cued_answers(reply))):
        if not value or answers_agree(value, final_answer):
            continue
        # 第一个以外的是话里明说的：学生刚说过的不算。
        if at > 0 and answer_key(value) in heard:
            continue
        return value.strip()
    return ""


# 学生说这道题懂了、想跳过：这些说法算。
_SKIP_WORDS = re.compile(r"下一题|下一道|下一个|换下一|跳过|先跳|不想听|不讲了|别讲了|过吧|换一题")
_UNDERSTOOD = re.compile(r"懂了|懂啦|明白了|会了|理解了|听懂了|弄懂了|搞懂了|弄明白了")
_STILL_LOST = re.compile(r"[没不]|还是")
_BUT = re.compile(r"[，,\s]*(?:但是|但|不过|可是|然而|只是|除了|还有)")


_HINT_WORDS = re.compile(
    r"提示|点拨|没思路|不会|不懂|想不出|不知道(?:怎么|该)|怎么做|怎么办|卡住|帮我看|帮帮我"
)


def wants_hint(text: str) -> bool:
    """学生打字在要提示（“不会”“给点提示”“下一步怎么做”）。只认短句：长的多半是写的过程。"""
    said = text.strip()
    return len(said) <= 24 and bool(_HINT_WORDS.search(said)) and not wants_skip(said)


def wants_skip(text: str) -> bool:
    """学生这句话是不是在说：这道题懂了，或者想跳过。

    “还是没懂”“不太明白”不算；说了懂了后面又接“但是”，是另有问题，也不算。
    """
    text = text.strip()
    if _SKIP_WORDS.search(text):
        return True
    for match in _UNDERSTOOD.finditer(text):
        before = text[max(0, match.start() - 3) : match.start()]
        if _STILL_LOST.search(before) or _BUT.match(text, match.end()):
            continue
        return True
    return False


def check_review_order(
    proposal: ReviewOrder, *, numbers: Sequence[str]
) -> tuple[list[str], dict[str, str], list[Change]]:
    """教练给讲评清单定的次序。

    必须正好是清单里那些题号的一个排列：少了、多了、写错了，都仍按系统排的来。
    理由只留挪过位置的题的，评判学生的句子和报数字的句子不写。
    """
    changes: list[Change] = []
    order = [number.strip() for number in proposal.order]
    if not order or Counter(order) != Counter(numbers):
        if order:
            changes.append(
                Change("review_order", "教练调换了讲评次序，可是和清单对不上；仍按系统排的次序讲")
            )
        order = list(numbers)
    reasons: dict[str, str] = {}
    for entry in proposal.reasons:
        number = entry.number.strip()
        text, change = safe_sentence(entry.reason, "讲评顺序的理由")
        if change is not None:
            changes.append(change)
        if not text or number not in order or order.index(number) == list(numbers).index(number):
            continue
        reasons[number] = text
    return order, reasons, changes


def check_grading(
    proposal: GradingResult, pack: SubjectPack, *, kps: Sequence[str] = ()
) -> GradingVerdict:
    """批改员的提议。步骤序号、全对的判定、第一个错步都由代码理顺。

    kps 是这道题挂的几个知识点：批改员给每一步标的“用到哪一个”，只能从这里头选；
    选了别的、或者这道题只挂一个知识点的，那一栏抹掉（综合题按错步归因要用它，
    见 pipelines._attempts）。
    有看不清的字迹，或者一个步骤都没读出来，就不猜，转人工确认。
    """
    changes: list[Change] = []
    result = normalise_grading(proposal, pack)
    if len(kps) > 1:
        stray = [step.index for step in result.steps if step.kp_id and step.kp_id not in kps]
        if stray:
            changes.append(
                Change(
                    "step_kp", f"第 {'、'.join(map(str, stray))} 步标了这道题没挂的知识点，已去掉"
                )
            )
            result = result.model_copy(
                update={
                    "steps": [
                        step.model_copy(update={"kp_id": ""}) if step.index in stray else step
                        for step in result.steps
                    ]
                }
            )
    elif any(step.kp_id for step in result.steps):
        result = result.model_copy(
            update={"steps": [step.model_copy(update={"kp_id": ""}) for step in result.steps]}
        )
    # 全对的作答没有错因可言，模型随手填的不算越线。
    if result.error_type != proposal.error_type and not result.final_correct:
        changes.append(Change("error_type", "模型给的错因不在学科包的分类里，已归为其他"))

    steps = result.steps
    numbers = [step.index for step in steps]
    if numbers != list(range(1, len(steps) + 1)):
        changes.append(Change("step_numbers", "步骤序号不连续，已按书写顺序重排"))
        renumbered = {old: new for old, new in zip(numbers, range(1, len(steps) + 1), strict=True)}
        steps = [step.model_copy(update={"index": renumbered[step.index]}) for step in steps]
        result = result.model_copy(
            update={"steps": steps, "first_error_step": renumbered.get(result.first_error_step)}
        )

    wrong = [step.index for step in steps if not step.is_correct]
    if result.final_correct and wrong:
        result = result.model_copy(update={"final_correct": False})
        changes.append(
            Change(
                "wrong_step_in_correct_work", "模型说全对，但有步骤标了错；以逐步判定为准，记为有错"
            )
        )

    first = result.first_error_step
    if (wrong and first not in wrong) or (not wrong and first is not None):
        result = result.model_copy(update={"first_error_step": wrong[0] if wrong else None})
        changes.append(
            Change("first_error_step", "第一个错步没有指向标了错的步骤，已改为第一个标了错的步骤")
        )

    if UNCLEAR_MARK in result.comment:
        result = result.model_copy(
            update={"comment": result.comment.replace(UNCLEAR_MARK, "有看不清的地方")}
        )
    unclear = any(UNCLEAR_MARK in step.student_text for step in steps)
    return GradingVerdict(result, needs_confirmation=unclear or not steps, changes=changes)


def check_tagging(
    proposal: QuestionTag, known_kp_ids: Container[str]
) -> tuple[QuestionTag, list[Change]]:
    """标注员的提议。知识点编号不在知识库清单里的一律丢掉，最多留三个。"""
    kept: list[str] = []
    dropped: list[str] = []
    for kp_id in proposal.kp_ids:
        if kp_id in known_kp_ids and kp_id not in kept and len(kept) < 3:
            kept.append(kp_id)
        else:
            dropped.append(kp_id)
    if not dropped:
        return proposal, []
    note = f"知识点编号 {('、'.join(dropped))} 不在知识库清单里或超出三个，已丢弃"
    return proposal.model_copy(update={"kp_ids": kept}), [Change("unknown_kp", note)]


# 这些词出现，就是证明题或者要说理由的题。
PROOF_WORDS = ("证明", "说明理由")


def is_proof(stem: str) -> bool:
    """证明题或者要说理由的题。"""
    return any(word in stem for word in PROOF_WORDS)


def unused_kps(used: Sequence[str], required: Sequence[str]) -> list[str]:
    """组合题要用的知识点里，验题员的解答没有真正用上的那几个。

    验题员写的是名称。写得一样算用上了；写简称也算（“一次函数”对“一次函数的图象与性质”），
    宁可放过，不冤枉一道好题。
    """
    plain = [name.strip() for name in used if name and name.strip()]

    def covers(name: str) -> bool:
        return any(
            name == word or name in word or (len(word) >= 2 and word in name) for word in plain
        )

    return [
        name
        for name in required
        # 名称里带顿号的（“三角形、梯形的中位线”）是一个知识点讲了两样，验题员常拆开写：
        # 整个对上了算，其中一样对上了也算。
        if not (covers(name) or any(covers(part) for part in name.split("、") if part.strip()))
    ]


def check_new_question(
    draft: DraftQuestion,
    verification: Verification,
    required: Sequence[str] = (),
    check: str = qtypes.TEXT,
) -> QuestionVerdict:
    """出题员和验题员对上了，难度也名副其实，这道题才能进题库。

    required 是组合题要用到的知识点名称：验题员的解答没真正用上的，这道题不算组合题，打回重出。
    check 是题型说的答案怎么对（见 harness.qtypes）：选择题对字母，按小问作答的逐问对；
    阅读理解、作文这类答案不唯一的，验题员已经逐项核对过参考答案，这里只再对选择题小题的字母。
    """
    if verification.verdict != "pass":
        return QuestionVerdict(False, "；".join(verification.reasons) or "验题员判这道题不合格")
    missing = unused_kps(verification.kp_used, required)
    if missing:
        return QuestionVerdict(
            False,
            "这道题没有真正用上"
            + "、".join(f"「{name}」" for name in missing)
            + "：不知道它也做得出来，不算组合题",
        )
    if verification.difficulty_match == "too_easy":
        # 面向学有余力的学生，挂着高档位的简单题比没有题更糟：打回重出。
        return QuestionVerdict(
            False,
            "这道题比想要的难度简单"
            + (f"：{verification.difficulty_note}" if verification.difficulty_note else ""),
        )
    if verification.difficulty_match == "too_hard":
        return QuestionVerdict(
            False,
            "这道题比想要的难度难"
            + (f"：{verification.difficulty_note}" if verification.difficulty_note else ""),
        )
    if not draft.final_answer.strip():
        return QuestionVerdict(False, "出题员没有给出最终答案")
    if check != qtypes.TEXT:
        off = (
            qtypes.clash(draft.final_answer, verification.final_answer)
            if check == qtypes.REVIEW
            else qtypes.agree(check, draft.final_answer, verification.final_answer)
        )
        if off:
            return QuestionVerdict(
                False,
                f"出题员的答案“{draft.final_answer}”和验题员的答案"
                f"“{verification.final_answer}”对不上：{off}",
                mismatch=True,
            )
        # 阅读、作文这类验题员已经逐项核过参考答案，不再请核对员。
        alike = check != qtypes.REVIEW and qtypes.written_alike(
            check, draft.final_answer, verification.final_answer
        )
        return QuestionVerdict(True, "", by_rules=not alike)
    # 证明题没有统一的"最终答案"可对：验题员独立做过了、判了合格，就算对上了。
    # 分小问的题，只对不用证明的那几问。
    proving = {number for number, text in answer_parts(draft.stem) if is_proof(text)}
    if len(proving) < len(answer_parts(draft.stem)) and not answers_agree(
        draft.final_answer, verification.final_answer, skip=proving
    ):
        return QuestionVerdict(
            False,
            f"出题员的答案“{draft.final_answer}”和验题员的答案“{verification.final_answer}”不一致",
            mismatch=True,
        )
    return QuestionVerdict(
        True,
        "",
        by_rules=not literally_same(draft.final_answer, verification.final_answer, skip=proving),
    )


def check_answer_judge(
    proposal: AnswerCheck,
    *,
    mine: str,
    theirs: str,
    skip: Container[int] = (),
) -> tuple[bool, list[Change]]:
    """核对员对照题目判了“出题员和验题员的答案写法不同，可是同一个答案”：这个判断能不能用。

    它判“对不上”的照它的来，不改什么。它判“相同”的还得过一关：它从两边答案里抄下来的结论
    （mine、theirs）得盖住两边的答案（见 harness.text.uncovered）。漏看了的那个“相同”不采纳，
    这道题照旧算对不上。

    返回 (算不算对上, 记在核对员这一行上的改动)。
    """
    if not proposal.same:
        return False, []
    changes = []
    for who, answer, quotes in (
        ("出题员", mine, proposal.mine),
        ("验题员", theirs, proposal.theirs),
    ):
        missing = uncovered(answer, quotes, skip=skip)
        if missing:
            changes.append(
                Change(
                    "answer_check_incomplete",
                    f"核对员说两边的答案相同，可它从{who}的答案里抄的结论{missing}，没有采纳",
                )
            )
    return not changes, changes


# 记忆管理员没话找话时的说法：说的是“这次没看出来”，不是这个学生怎么样的规律。不写进记忆。
META_TALK = re.compile(
    "看不出|看不出来|无法判断|判断不了|无法确定|确定不了|说不清|暂无|未提交|没有提交|没提交"
    "|没有留下|没留下|没有记录|没有回应|没有口头|信息不足|没有足够|不足以|证据不足"
)


def empty_talk(text: str) -> bool:
    """这句话是不是在说“这次看不出来”：对以后的教学没有用，不写进记忆。"""
    return META_TALK.search(text) is not None


def check_summary(
    proposal: SessionSummary,
    *,
    kp_ids: Container[str],
    error_types: Container[str],
    error_kps: Container[str] | None = None,
    known: Container[int] | None = None,
) -> tuple[SessionSummary, list[Change]]:
    """记忆管理员的小结。

    错题记录里编号不在清单里的丢掉；评判学生的句子、模型报的数字、“这次看不出来”这类空话
    不写进记忆。

    error_kps 是这次确实出过错的知识点（最后没做对，或者第一次没做对后来改对了）。给了它，
    小结里的错题记录只能是这几个知识点的：没做完的题不是错，空着交的也不是，模型自己添的不算。
    known 是写小结前给他看的“已经知道的”那几条的编号（见 memory.known）：小结里说“和哪一条是
    同一件事”“哪一条已经好了”，只能指这几条。
    长期观察里填的知识点编号这里不对，写进记忆的时候由 memory.add_from_summary 对着知识库核：
    知识库里有的就留着。练这个知识点时发现他另一个知识点不稳，那条观察就该挂在那个知识点上，
    不能抹成“关于这个学生”的整体观察。
    """
    changes: list[Change] = []
    shown = set(known or ())

    kept_errors = [
        error
        for error in proposal.errors
        if (not error.kp_id or error.kp_id in kp_ids)
        and (not error.error_type or error.error_type in error_types)
    ]
    if len(kept_errors) != len(proposal.errors):
        changes.append(Change("unknown_code", "小结里有不在清单里的知识点或错因编号，已丢弃"))
    if any(not error.kp_id and not error.error_type for error in kept_errors):
        kept_errors = [error for error in kept_errors if error.kp_id or error.error_type]
        changes.append(Change("empty_code", "小结里有没填编号的错题记录，已丢弃"))
    if error_kps is not None:
        # 哪个知识点出了错，只有系统记的算：没做完的题不是“错因其他”，空着交的也不是。
        recorded = [
            error for error in kept_errors if not error.kp_id or error.kp_id in set(error_kps)
        ]
        if len(recorded) != len(kept_errors):
            changes.append(Change("model_error", "小结里给没出过错的知识点记了错因，没有写入"))
        kept_errors = recorded

    def clean(values: Sequence[Any], field_name: str, *, memory: bool = False) -> list[Any]:
        """去掉空句、带评判的句子和报数字的句子；写进记忆的几样还去掉“这次看不出来”的空话。"""
        kept = []
        for value in values:
            text = value if isinstance(value, str) else value.text
            if not text.strip():
                continue
            judgement = judging_word(text)
            if judgement:
                changes.append(
                    Change(
                        "judgement",
                        f"{field_name} 里有一句带着“{judgement}”这样的评判，没有写入：{text}",
                    )
                )
                continue
            if NUMBER_CLAIM.search(text):
                changes.append(
                    Change("model_number", f"{field_name} 里有一句报了数字，没有写入：{text}")
                )
                continue
            if memory and empty_talk(text):
                changes.append(
                    Change(
                        "empty_talk",
                        f"{field_name} 里有一句是“这次看不出来”这类空话，没有写入：{text}",
                    )
                )
                continue
            kept.append(value.strip() if isinstance(value, str) else value)
        return kept

    notes = clean(
        [item for item in proposal.memory_notes if isinstance(item, SummaryNote)],
        "长期观察",
        memory=True,
    )
    kept_notes = []
    dropped = False  # 指的编号里有不在给他看过的那几条里的
    tidied = False  # 挂的知识点理顺了：老写法另填的那个并进来，重复的去掉，最多三个
    for note in notes:
        # 一条观察可以挂在几个知识点上（组合题、先修关联的题），最多三个；老写法只有一个 kp_id。
        mine = list(dict.fromkeys(kp_id for kp_id in (*note.kp_ids, note.kp_id) if kp_id))[:3]
        same = list(dict.fromkeys(number for number in note.same_as if number in shown))
        # 老写法只填了 kp_id 的，和填进 kp_ids 是一个意思：不用改的原样留着，不算改写。
        had = list(note.kp_ids) or ([note.kp_id] if note.kp_id else [])
        if (mine, same) == (had, note.same_as):
            kept_notes.append(note)
            continue
        dropped = dropped or same != list(note.same_as)
        tidied = tidied or mine != had
        kept_notes.append(note.model_copy(update={"kp_ids": mine, "same_as": same}))
    # 两件事分开说：日志里的原因要和实际改的对得上。
    if dropped:
        changes.append(Change("not_known", "长期观察里指的编号不在“已经知道的”那几条里，已去掉"))
    if tidied:
        changes.append(
            Change("tidied_kps", "长期观察里挂的知识点理顺了：老写法另填的那个并了进来，重复的去掉")
        )
    resolved = list(
        dict.fromkeys(number for number in proposal.resolved_memory_ids if number in shown)
    )
    if resolved != proposal.resolved_memory_ids:
        changes.append(Change("not_known", "要收起的旧记录里有不是给他看过的，已忽略"))
    notes_out = {
        "errors": kept_errors,
        "what_practised": clean(proposal.what_practised, "练习内容"),
        "effective_explanations": clean(proposal.effective_explanations, "有效讲法", memory=True),
        "memory_notes": kept_notes,
        "resolved_memory_ids": resolved,
        "student_mood": " ".join(clean([proposal.student_mood], "状态")),
        "next_suggestion": " ".join(clean([proposal.next_suggestion], "下次建议")),
    }
    if all(getattr(proposal, name) == value for name, value in notes_out.items()):
        return proposal, changes
    return proposal.model_copy(update=notes_out), changes


# ---------- 试卷 ----------


def check_diagnosis(
    proposal: Diagnosis, *, covered: Container[str]
) -> tuple[Diagnosis, list[Change]]:
    """诊断员的提议。

    只依据这次作答覆盖到的知识点下结论：没覆盖到的丢掉，依据空着的也丢掉。
    建议先补的最多三个，而且只能是它判过"不稳"或"不会"的；它没给，由代码按"不会在前"补上。
    """
    changes: list[Change] = []
    kept: list[DiagnosisFinding] = []
    seen: set[str] = set()
    for finding in proposal.findings:
        evidence = finding.evidence.strip()
        if finding.kp_id not in covered or not evidence or finding.kp_id in seen:
            reason = "这次作答没覆盖到它" if finding.kp_id not in covered else "没写依据"
            changes.append(
                Change(
                    "diagnosis_finding",
                    f"关于 {finding.kp_id or '（没填编号）'} 的结论没有采纳：{reason}",
                )
            )
            continue
        seen.add(finding.kp_id)
        kept.append(
            finding
            if finding.evidence == evidence
            else finding.model_copy(update={"evidence": evidence})
        )
    weak = [finding.kp_id for finding in kept if finding.status != "mastered"]
    weak.sort(key=lambda kp_id: next(f.status for f in kept if f.kp_id == kp_id) != "missing")
    focus = [kp_id for kp_id in proposal.focus if kp_id in weak]
    focus = list(dict.fromkeys(focus)) or weak
    focus = focus[:3]
    if len(kept) != len(proposal.findings) or focus != proposal.focus:
        changes.append(
            Change("diagnosis", "诊断里不在这次作答范围内的结论已丢弃，重点按代码的规则理顺")
        )
    if not changes:
        return proposal, []
    return proposal.model_copy(update={"findings": kept, "focus": focus}), changes


def judging_word(text: str) -> str:
    """这句话有没有在给学生本人贴标签。有，返回那个词，没有返回空串。

    一个分句一个分句地看：标签前面有“不、别、没”这些否认的字，就是在否认这个标签，不算。
    夸的词不这样看：“不聪明”和“聪明”是一对标签，两个都不留。
    """
    for clause in _CLAUSE.split(text):
        for word in LABELS:
            at = clause.find(word)
            if at >= 0 and not any(mark in clause[:at] for mark in _DENIALS):
                return word
        praised = next((word for word in PRAISE if word in clause), "")
        if praised:
            return praised
    return ""


def safe_sentence(text: str, field_name: str = "") -> tuple[str, Change | None]:
    """一句话能不能照原样用：空的不用，评判学生本人的不用，报数字的不用。

    返回留下的话，和没留下时的说明（没有说明就是留下了，或者本来就是空的）。
    """
    text = text.strip()
    if not text:
        return "", None
    judgement = judging_word(text)
    if judgement:
        where = f"{field_name} 里" if field_name else "回复里"
        return "", Change("judgement", f"{where}有一句带着“{judgement}”这样的评判，没有用：{text}")
    if NUMBER_CLAIM.search(text):
        where = f"{field_name} 里" if field_name else "回复里"
        return "", Change("model_number", f"{where}有一句报了数字，没有用：{text}")
    return text, None


def check_consolidation(
    proposal: ConsolidationProposal,
    *,
    sources: Container[int],
    settled: Container[int],
    kp_ids: Container[str],
) -> tuple[ConsolidationProposal, list[Change]]:
    """记忆管理员一周一次的巩固。

    一条结论只能从还没合并的观察里来：sources 只认清单里的编号，一条都对不上就不写。
    能收回的旧结论只能是这个学生自己的。知识点编号不在清单里的不挂。
    评判学生的句子和模型报的数字不写进记忆。
    """
    changes: list[Change] = []
    kept: list[MemoryMerge] = []
    same = True
    for merge in proposal.conclusions:
        text, change = safe_sentence(merge.text, "长期结论")
        if change is not None:
            changes.append(change)
            same = False
            continue
        if not text:
            same = same and not merge.text
            continue
        used = list(dict.fromkeys(number for number in merge.sources if number in sources))
        if not used:
            changes.append(Change("no_source", f"这条结论在观察里找不到依据，没有写入：{text}"))
            same = False
            continue
        # 一条结论可以挂在几个知识点上（组合题、先修关联的题）：清单里的编号才认，最多三个。
        mine = list(dict.fromkeys(kp_id for kp_id in (*merge.kp_ids, merge.kp_id) if kp_id))[:3]
        kept_kps = [kp_id for kp_id in mine if kp_id in kp_ids]
        if kept_kps != mine:
            changes.append(Change("unknown_kp", "结论里填了不在清单里的知识点编号，那几个没有挂上"))
        if (text, used, kept_kps) != (merge.text, merge.sources, merge.kp_ids):
            merge = merge.model_copy(
                update={"text": text, "sources": used, "kp_ids": kept_kps, "kp_id": ""}
            )
            same = False
        kept.append(merge)
    gone = list(dict.fromkeys(number for number in proposal.settled if number in settled))
    if gone != proposal.settled:
        changes.append(Change("not_own", "要收回的结论里有不是这个学生的，已忽略"))
    note, change = safe_sentence(proposal.note, "小结")
    if change is not None:
        changes.append(change)
    if same and gone == proposal.settled and note == proposal.note:
        return proposal, changes
    return proposal.model_copy(update={"conclusions": kept, "settled": gone, "note": note}), changes


# 月报的信里，每一段最多几条、一条最多多长（见 check_letter）。
LETTER_MOST = {"proud": 4, "grew": 5, "still": 4, "curious": 3, "next_month": 3}
LETTER_WORDS = {
    "proud": "最值得说的",
    "grew": "长进的地方",
    "still": "还没拿下的",
    "curious": "问过的事",
    "next_month": "下个月想试的",
}
LETTER_LINE = 90
LETTER_SAYING = 160


def _own_number(text: str, known: Sequence[str]) -> bool:
    """这句话里的数字是不是它自己报的：知识点、问过的事原样去掉以后还剩数字，就是。"""
    rest = text
    for word in sorted(known, key=len, reverse=True):
        if word:
            rest = rest.replace(word, "")
    return bool(re.search(r"\d", rest))


def check_letter(
    proposal: MonthlyLetter,
    *,
    names: Mapping[str, str],
    wondered: Sequence[str] = (),
) -> tuple[MonthlyLetter, list[Change]]:
    """教练写的月报，一条一条地过。

    空的不留，评判孩子的不留，报数字的不留（数字在信前面的账里，由系统数）。每一条都得对得回
    账上的一件事：说得出账上哪个知识点、哪一次问过的事；对不上的不留，信里就不会出现账上没有
    的东西。开头、结尾照同样的规矩，留不下来的交给程序补一句（见 monthly.close_month）。
    """
    ledger: list[str] = [name for name in names.values() if name]
    ledger += wondered
    # 问过的事，前一半、后一半对上了也算：教练多半会照着问法引，不一定一字不差。
    ledger += [question[:8] for question in wondered if len(question) > 8]
    ledger += [question[-8:] for question in wondered if len(question) > 8]
    changes: list[Change] = []
    fields: dict[str, list[str]] = {}

    def taken(raw: str, where: str) -> str:
        text, change = safe_sentence(raw, where)
        if change is not None:
            changes.append(change)
            return ""
        if len(text) > LETTER_LINE:
            changes.append(Change("letter_long", f"{where}里有一条太长，截短了：{text}"))
            text = text[:LETTER_LINE] + "…"
        if _own_number(text, ledger):
            changes.append(Change("letter_number", f"{where}里有一条报了数字，没有用：{text}"))
            return ""
        return text

    for part, most in LETTER_MOST.items():
        kept: list[str] = []
        for raw in getattr(proposal, part):
            text = taken(raw, LETTER_WORDS[part])
            if not text or text in kept:
                continue
            if not any(word and word in text for word in ledger):
                changes.append(
                    Change(
                        "letter_unfounded", f"{LETTER_WORDS[part]}里有一条对不上账，没有用：{text}"
                    )
                )
                continue
            if len(kept) < most:
                kept.append(text)
            else:
                changes.append(
                    Change(
                        "letter_too_many", f"{LETTER_WORDS[part]}写多了，只留前 {most} 条：{text}"
                    )
                )
        fields[part] = kept
    sayings = {}
    for part in ("opening", "closing"):
        text = taken(getattr(proposal, part), "开头" if part == "opening" else "结尾")
        sayings[part] = text[:LETTER_SAYING]
    final = proposal.model_copy(update={**fields, **sayings})
    return (final, []) if not changes else (final, changes)


def valid_box(box: object) -> bool:
    """题目框是不是四个 0 到 1000 的整数，左上在右下之前。"""
    return (
        isinstance(box, list)
        and len(box) == 4
        and all(isinstance(number, int) for number in box)
        and 0 <= box[0] < box[2] <= 1000
        and 0 <= box[1] < box[3] <= 1000
    )


def teacher_mark(mark: str, *, score_full: float | None, score_got: float | None) -> str:
    """老师留在卷面上的记号和得分，读出来是哪一种对错。认不出来的返回 none，由人来看。"""
    text = mark.strip()
    if score_full is not None and score_got is not None and score_full > 0:
        if score_got >= score_full:
            return "correct"
        if score_got <= 0:
            return "wrong"
        return "partial"
    if any(word in text for word in ("✗", "×", "x", "X", "叉", "错")):
        return "wrong"
    if any(word in text for word in ("半", "部分")):
        return "partial"
    if any(word in text for word in ("✓", "√", "勾", "对", "满分")):
        return "correct"
    if any(word in text for word in ("空白", "没做", "未做", "未答")):
        return "blank"
    return "none"


def letter_run(text: str) -> frozenset[str]:
    """一段文字里最先出现的一组选项字母，例如“选 B”取 {B}、“AC”取 {A, C}。没有就返回空集。"""
    match = re.search(r"(?<![A-Za-z])([A-H]{1,4})(?![a-z])", text)
    return frozenset(match[1]) if match else frozenset()


def choice_verdict(student_answer: str, final_answer: str) -> str:
    """选择题，学生选的字母和参考答案的字母比。只报同一个字母或不是；读不出字母返回空。"""
    chosen, answer = letter_run(student_answer), letter_run(final_answer)
    if not chosen or not answer:
        return ""
    return "correct" if chosen == answer else "wrong"


# ---------- 课外探索 ----------

FACT_VERDICTS = ("ok", "wrong", "unsure")
# 兴趣和小结里不评掌握：正确率、得分、“掌握了”这类话不记。数字本身可以有，数学离不开数。
_RATING = re.compile(r"[%％‰]|正确率|准确率|做对率|掌握|得分|评分|学会了|听懂了|理解到位|已经会")
REASON_CHARS = 80  # 给孩子看的推荐理由最多这么长


def _clip_reason(reason: str) -> str:
    """推荐理由太长的，只留前面说得完的整句。孩子看的是一句话，不是一段。"""
    if len(reason) <= REASON_CHARS:
        return reason
    cut = max(reason.rfind(mark, 0, REASON_CHARS) for mark in "。！？；")
    if cut < 0:
        return reason[:REASON_CHARS].rstrip("，、；") + "……"
    return reason[:cut].rstrip("；;，、 ") + "。"


RECOMMEND_MAX = 3
DIGEST_KINDS = ("article", "video", "simulation")
_INTEREST_MAX = 4


def _same_claim(left: str, right: str) -> bool:
    """验题员照抄的那一句和原来的那一句是不是同一句：去掉空白和标点后比，差不多像也算。"""

    def plain(text: str) -> str:
        return re.sub(r"[\s，。、；：！？“”‘’（）()《》,.;:!?\"']+", "", text)

    mine, theirs = plain(left), plain(right)
    if not mine or not theirs:
        return False
    return mine == theirs or mine in theirs or theirs in mine or similarity(mine, theirs) >= 0.6


def check_facts(proposal: FactCheck, *, claims: Sequence[str]) -> tuple[FactCheck, list[Change]]:
    """验题员核对事实的提议。每一句都要有说法；没说的、说法不认识的，都按“拿不准”算，不猜。"""
    checks: list[FactVerdict] = []
    changes: list[Change] = []
    for claim in claims:
        found = next((row for row in proposal.checks if _same_claim(row.claim, claim)), None)
        verdict = found.verdict.strip().lower() if found is not None else ""
        if found is None:
            changes.append(
                Change("fact_unchecked", f"验题员没说“{claim[:30]}”这一条对不对；按拿不准算")
            )
            checks.append(FactVerdict(claim=claim, verdict="unsure"))
        elif verdict not in FACT_VERDICTS:
            changes.append(
                Change(
                    "fact_verdict",
                    f"验题员对“{claim[:30]}”的说法不认识（{verdict[:10]}）；按拿不准算",
                )
            )
            checks.append(FactVerdict(claim=claim, verdict="unsure", note=found.note[:200]))
        else:
            checks.append(FactVerdict(claim=claim, verdict=verdict, note=found.note[:200]))
    return FactCheck(checks=checks), changes


def check_recommendation(
    proposal: Recommendation, *, library: Sequence[Any]
) -> tuple[Recommendation, list[Change]]:
    """推荐员挑的东西只能是清单里有的。编号、链接、授权标签照库里的写，不信模型抄的。"""
    by_id = {row.id: row for row in library}
    changes: list[Change] = []
    kept: list[RecommendedItem] = []
    for item in proposal.items:
        row = by_id.get(item.id)
        if row is None and item.title.strip():
            # 没写编号或者写错了：标题正好对得上一条的，算它。
            same = [
                key for key, value in by_id.items() if value.title.strip() == item.title.strip()
            ]
            row = by_id[same[0]] if len(same) == 1 else None
        if row is None:
            changes.append(
                Change("recommend_unknown", f"推荐了清单里没有的“{item.title[:30]}”，没有给学生")
            )
            continue
        if any(existing.id == row.id for existing in kept):
            changes.append(Change("recommend_twice", f"《{row.title[:30]}》推荐了两遍，只留一条"))
            continue
        reason = item.reason.strip()
        if not reason:
            changes.append(
                Change("recommend_reason", f"推荐《{row.title[:30]}》没写理由，补了一句")
            )
            reason = "和你最近在聊、在练的有关"
        short = _clip_reason(reason)
        if short != reason:
            changes.append(
                Change(
                    "recommend_reason_long", f"《{row.title[:30]}》的推荐理由太长，只留了前面整句"
                )
            )
            reason = short
        fixed = RecommendedItem(
            id=row.id,
            title=row.title,
            url=row.url,
            reason=reason,
            kp_ids=list(row.kp_ids),
            license_tag=row.license_tag,
        )
        if fixed != item:
            changes.append(
                Change("recommend_copied", f"《{row.title[:30]}》的编号、链接、授权标签照库里的写")
            )
        kept.append(fixed)
    if len(kept) > RECOMMEND_MAX:
        changes.append(
            Change("recommend_too_many", f"推荐了 {len(kept)} 条，最多 {RECOMMEND_MAX} 条")
        )
        kept = kept[:RECOMMEND_MAX]
    return Recommendation(items=kept, note=proposal.note.strip()[:300]), changes


def check_extension_digest(
    proposal: ExtensionDigest, *, kp_ids: Container[str]
) -> tuple[ExtensionDigest, list[Change]]:
    """一条材料的摘要：知识点只认清单里有的，最多 3 个；年级只认 6 到 12；类型只认三种。"""
    changes: list[Change] = []
    known = [kp_id for kp_id in dict.fromkeys(proposal.kp_ids) if kp_id in kp_ids][:3]
    if known != proposal.kp_ids:
        changes.append(Change("digest_kps", "摘要里挂的知识点有清单里没有的或者多了，去掉了"))
    grades = sorted({grade for grade in proposal.suitable_grades if grade in range(6, 13)})
    if grades != proposal.suitable_grades:
        changes.append(Change("digest_grades", "适合的年级里有不对的，去掉了"))
    kind = proposal.kind.strip().lower()
    if kind not in DIGEST_KINDS:
        if kind:
            changes.append(Change("digest_kind", f"材料的类型“{kind[:10]}”不认识，按文章算"))
        kind = "article"
    return ExtensionDigest(
        summary=proposal.summary.strip()[:300], kp_ids=known, suitable_grades=grades, kind=kind
    ), changes


def check_explore_note(proposal: ExploreNote) -> tuple[ExploreNote, list[Change]]:
    """探索聊完记的东西：不评掌握（正确率、得分、“掌握了”），最多四条兴趣，每条一句话。"""
    changes: list[Change] = []
    interests: list[str] = []
    for note in proposal.interests:
        text = " ".join(note.split())[:120]
        if not text or text in interests:
            continue
        if _RATING.search(text):
            changes.append(
                Change("interest_rating", "兴趣里在评掌握（正确率、得分、掌握了）；这一条不记")
            )
            continue
        interests.append(text)
    if len(interests) > _INTEREST_MAX:
        changes.append(
            Change("interest_too_many", f"兴趣写了 {len(interests)} 条，最多记 {_INTEREST_MAX} 条")
        )
        interests = interests[:_INTEREST_MAX]
    summary = " ".join(proposal.summary.split())[:300]
    if _RATING.search(summary):
        changes.append(
            Change("interest_summary_rating", "小结里在评掌握；这段不记，换成一句中性的话")
        )
        summary = "聊了聊他提出的这个问题。"
    return ExploreNote(summary=summary, interests=interests), changes


# ---------- 兜底 ----------
# 兜底：每个角色拿不到模型结果时，确定要顶上去的东西。全是写死的，不靠模型。
# 兜底不是"假装成功"。每一样都带着明确的失败标记，让流程知道该转人工、该作废，还是该跳过。

COACH_FALLBACK_REPLY = "我这边卡了一下。你先按自己的思路往下做一步，做完告诉我。"
READ_FAILED = "模型没能读出这张图"
GRADE_FAILED = "模型没能完成批改"
RUBRIC_FAILED = "模型没能按采分点批出来"


@dataclass(frozen=True)
class RubricVerdict:
    """采分点批改过关后的结果。"""

    result: RubricGrade
    changes: list[Change] = field(default_factory=list)


def check_rubric(proposal: RubricGrade, full_score: float) -> RubricVerdict:
    """按采分点批改的提议。

    采分点的文字空的、重复的去掉。每条值几分是批改员分的，可加起来得是满分：没给、加起来不对的，
    程序折算成满分。总分不采信它报的那个数，照拿到的采分点加出来——两条都对不上时记一笔。
    """
    changes: list[Change] = []
    result = proposal
    points = [point for point in result.points if point.point.strip()]
    seen: set[str] = set()
    kept = []
    for point in points:
        words = point.point.strip()
        if words in seen:
            continue
        seen.add(words)
        kept.append(point.model_copy(update={"point": words, "note": point.note.strip()}))
    if len(kept) != len(result.points):
        changes.append(Change("rubric_points", "有空白的、重复的采分点，已去掉"))
        result = result.model_copy(update={"points": kept})
    if not kept:
        # 一个采分点都没列出来：这次批改不算数，交回去请人给分。
        return RubricVerdict(
            result.model_copy(
                update={
                    "points": [RubricPoint(point="没有列出采分点", got=False)],
                    "score_got": 0.0,
                }
            ),
            changes,
        )
    values = [point.value for point in kept]
    total = sum(values)
    if total <= 0:
        # 没给分值：每条一样重。
        values = [full_score / len(kept)] * len(kept)
    elif abs(total - full_score) > 0.01:
        values = [value * full_score / total for value in values]
        changes.append(Change("rubric_values", "采分点的分值加起来不是满分，已按比例折算"))
    fresh = [
        point.model_copy(update={"value": round(value, 1)})
        for point, value in zip(kept, values, strict=True)
    ]
    changed = any(
        abs(after.value - before.value) > 0.05 for before, after in zip(kept, fresh, strict=True)
    )
    if changed:
        kept = fresh
        result = result.model_copy(update={"points": kept})
    score = min(
        max(round(sum(point.value for point in kept if point.got) * 2) / 2, 0.0), full_score
    )
    if abs(score - result.score_got) > 0.01:
        changes.append(
            Change(
                "rubric_score",
                f"报的分和采分点对不上（报了 {result.score_got:g}），照拿到的采分点重算",
            )
        )
        result = result.model_copy(update={"score_got": score})
    return RubricVerdict(result, changes)


def rubric_fallback() -> Fallback[RubricGrade]:
    """没能按采分点批：不给分，标成没批出来，请家长给个分。"""
    return Fallback(
        RubricGrade(points=[RubricPoint(point="没能按采分点批改", got=False)], score_got=0.0),
        RUBRIC_FAILED,
    )


VERIFY_FAILED = "验题员没能解出这道题"
# 出题员连着失败两次后对学生说的话。没有哪道题能适合所有知识点，所以不硬塞。
SETTER_GAVE_UP = "我一时想不出合适的题。你可以拍一道自己想练的题，我们来练它。"


def coach_fallback() -> Fallback[CoachTurn]:
    """教练没回话：用一句固定的鼓励顶上，下一步仍然是继续当前题目。"""
    return Fallback(
        CoachTurn(
            reply=COACH_FALLBACK_REPLY,
            next_action=CoachAction.CONTINUE_PROBLEM,
            reason="模型没有回话，用固定的话顶上",
        ),
        "教练没有回话",
    )


# 下一步的说法是流程里的叫法，换成教练的决定。
_DEFAULT_ACTIONS = {
    "step_up": CoachAction.NEXT_PROBLEM,
    "next_problem": CoachAction.NEXT_PROBLEM,
    "give_hint": CoachAction.GIVE_HINT,
}


def salvage_reply(failure: Exception, *, default_next: str) -> CoachTurn | None:
    """教练没写成 JSON，但好好说了一段话：话照用，下一步用代码给的默认决定。

    下一步本来就该由代码定，所以丢不了什么。回的是空话、或者回的是一段写坏的 JSON，就不救：
    那种话不能直接给孩子看。
    """
    if not isinstance(failure, StructuredOutputError):
        return None
    words = failure.raw.strip()
    if not words or len(words) > 400 or words.startswith(("{", "[", "```")):
        return None
    return CoachTurn(
        reply=words,
        next_action=_DEFAULT_ACTIONS.get(default_next, CoachAction.CONTINUE_PROBLEM),
        reason="模型没有写成 JSON，只说了话；下一步用了系统的默认决定",
    )


def work_reading_fallback() -> Fallback[TranscribedWork]:
    """没读出手写作答：一行都不给，标上看不清，由流程请学生自己检查或打字。"""
    return Fallback(TranscribedWork(lines=[], unclear=[READ_FAILED]), READ_FAILED)


def question_reading_fallback() -> Fallback[TranscribedQuestion]:
    """没读出题目：题干留空，由流程请学生打字或换一张照片。"""
    return Fallback(TranscribedQuestion(stem="", unclear=[READ_FAILED]), READ_FAILED)


def paper_reading_fallback() -> Fallback[PaperPage]:
    """没读出这一页试卷：一道题都不给，标上看不清。整份卷子一题都没读出来时，流程请家长换照片或重读。"""
    return Fallback(PaperPage(questions=[], unclear=[READ_FAILED]), READ_FAILED)


def tagging_fallback(tier: int) -> Fallback[QuestionTag]:
    """没标出知识点：留空、把握为 0，流程会把它记成"待补"。档位用代码按学生定的那个。"""
    return Fallback(
        QuestionTag(kp_ids=[], difficulty_tier=tier, question_type="解答题", confidence=0.0),
        "模型没有标出知识点，留空待补",
    )


def grading_fallback() -> Fallback[GradingResult]:
    """没能批改：一个步骤都不给。批改把关看到空步骤会转人工，不会把"没批"当成"做错"。"""
    return Fallback(
        GradingResult(final_correct=False, first_error_step=None, error_type="other", steps=[]),
        GRADE_FAILED,
    )


def verification_fallback() -> Fallback[Verification]:
    """验题员没解出来：按不合格处理，这道题作废。宁可不出，也不出没验过的题。"""
    return Fallback(Verification(verdict="fail", reasons=[VERIFY_FAILED]), VERIFY_FAILED)


def summary_fallback(
    *, what_practised: Sequence[str], errors: Sequence[tuple[str, str]] = ()
) -> Fallback[SessionSummary]:
    """记忆管理员没写小结：用代码已经记下的事实拼一份，不加任何推测。

    errors 是 (知识点编号, 错因编号)。这里出现的全部是流程里真实发生过的。
    """
    summary = SessionSummary(
        what_practised=list(what_practised),
        errors=[SummaryError(kp_id=kp_id, error_type=error_type) for kp_id, error_type in errors],
        next_suggestion="这次的小结没能写成。",
    )
    return Fallback(summary, "记忆管理员没有写小结，用代码记下的事实顶上")
