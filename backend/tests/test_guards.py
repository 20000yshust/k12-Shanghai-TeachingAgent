# 作者: Niles Yang，商用必究
"""把关规则：每一条规则一个用例，外加"没越线的提议原样通过"。"""

from __future__ import annotations

from app.agents.schemas import (
    CoachAction,
    CoachTurn,
    DraftQuestion,
    GradingResult,
    QuestionTag,
    SessionSummary,
    StepAssessment,
    SummaryError,
    SummaryNote,
    Verification,
)
from app.harness.guards import (
    STAY,
    TRY_AGAIN,
    CoachVerdict,
    check_coach_turn,
    check_grading,
    check_new_question,
    check_summary,
    check_tagging,
    judging_word,
    safe_sentence,
)
from app.harness.pipelines import _merge_steps
from app.packs import load_subject_pack

PACK = load_subject_pack("math")
QUESTION = dict(
    final_answer="$x=2$",
    solution_steps=["移项，得 $x^2=4$", "开方，得 $x=2$"],
)


def turn(reply: str, action: CoachAction = CoachAction.CONTINUE_PROBLEM, **extra) -> CoachTurn:
    return CoachTurn(reply=reply, next_action=action, **extra)


def rules(changes) -> list[str]:
    return [change.rule for change in changes]


def grading(*, final_correct=False, first=2, error_type="operation", steps=None) -> GradingResult:
    if steps is None:
        steps = [
            StepAssessment(index=1, student_text="3×4=12", is_correct=True),
            StepAssessment(index=2, student_text="12+2=15", is_correct=False, issue="加法算错了"),
            StepAssessment(index=3, student_text="15", is_correct=False, issue="受第 2 步影响"),
        ]
    return GradingResult(
        final_correct=final_correct,
        first_error_step=first,
        error_type=error_type,
        steps=steps,
        comment="第 2 步加法算错了。",
    )


# ---------- 教练 ----------


def test_an_untouched_turn_passes_as_it_is():
    proposal = turn("第 2 步再检查一下，想想那里该怎么算。")
    assert check_coach_turn(proposal, **QUESTION) == CoachVerdict(proposal, 0, [])


def test_explaining_is_blocked_until_the_student_asks_to_see_the_solution():
    verdict = check_coach_turn(turn("开方就得到答案。", CoachAction.EXPLAIN), **QUESTION)
    assert verdict.turn.next_action is CoachAction.CONTINUE_PROBLEM
    assert verdict.turn.reply in TRY_AGAIN and verdict.turn.reply != "开方就得到答案。"
    assert rules(verdict.changes) == ["answer_leak"]


def test_giving_the_answer_in_the_reply_is_blocked():
    verdict = check_coach_turn(turn("很简单，$x=2$。"), **QUESTION)
    assert verdict.turn.reply in TRY_AGAIN
    assert verdict.turn.next_action is CoachAction.CONTINUE_PROBLEM
    assert rules(verdict.changes) == ["answer_leak"]


def test_copying_the_last_solution_step_counts_as_giving_the_answer():
    verdict = check_coach_turn(
        turn("所以 $x = 2$。"), final_answer="见解析", solution_steps=QUESTION["solution_steps"]
    )
    assert rules(verdict.changes) == ["answer_leak"]


def test_once_the_student_clicks_view_solution_the_coach_may_explain():
    proposal = turn("开方就得到 $x=2$，我们把这一步写完整。", CoachAction.EXPLAIN)
    verdict = check_coach_turn(proposal, view_solution=True, **QUESTION)
    assert verdict.turn is proposal and verdict.changes == []


def test_the_fourth_hint_level_counts_as_seeing_the_answer():
    proposal = turn("最后一步是 $x=2$。")
    assert check_coach_turn(proposal, requested_hint_level=4, **QUESTION).changes == []


def test_a_hint_cannot_be_more_specific_than_the_level_the_student_clicked():
    verdict = check_coach_turn(
        turn("先移项。", CoachAction.GIVE_HINT, hint_level=3), requested_hint_level=1, **QUESTION
    )
    assert verdict.hint_level == 1 and verdict.turn.hint_level == 1
    assert rules(verdict.changes) == ["hint_level"]


def test_a_hint_nobody_asked_for_counts_as_level_one():
    verdict = check_coach_turn(turn("先移项。", CoachAction.GIVE_HINT, hint_level=3), **QUESTION)
    assert verdict.hint_level == 1
    assert rules(verdict.changes) == ["unprompted_hint"]


def test_a_hint_at_the_requested_level_passes():
    proposal = turn("先移项，把未知数放到一边。", CoachAction.GIVE_HINT, hint_level=2)
    verdict = check_coach_turn(proposal, requested_hint_level=2, **QUESTION)
    assert verdict.turn is proposal and verdict.hint_level == 2 and verdict.changes == []


def test_a_hint_level_on_a_turn_that_is_not_a_hint_is_removed():
    verdict = check_coach_turn(turn("继续。", hint_level=2), **QUESTION)
    assert verdict.turn.hint_level is None and verdict.hint_level == 0
    assert rules(verdict.changes) == ["stray_hint_level"]


def test_changing_difficulty_needs_a_direction():
    verdict = check_coach_turn(
        turn("我们换个难度。", CoachAction.CHANGE_DIFFICULTY, target="很难"), **QUESTION
    )
    assert verdict.turn.next_action is CoachAction.CONTINUE_PROBLEM and verdict.turn.target == ""
    assert rules(verdict.changes) == ["difficulty_target"]


def test_a_question_the_student_has_not_tried_cannot_be_skipped():
    verdict = check_coach_turn(
        turn("我们换一题。", CoachAction.NEXT_PROBLEM), unattempted=True, **QUESTION
    )
    assert verdict.turn.next_action is CoachAction.CONTINUE_PROBLEM
    assert verdict.turn.reply == STAY and rules(verdict.changes) == ["skip_unattempted"]
    harder = check_coach_turn(
        turn("来道难的。", CoachAction.CHANGE_DIFFICULTY, target="harder"),
        unattempted=True,
        **QUESTION,
    )
    assert harder.turn.next_action is CoachAction.CONTINUE_PROBLEM and harder.turn.target == ""
    # 交过之后，教练可以换题。
    later = turn("做对了，换一题。", CoachAction.NEXT_PROBLEM)
    assert check_coach_turn(later, **QUESTION) == CoachVerdict(later, 0, [])


def test_an_empty_reply_is_replaced():
    verdict = check_coach_turn(turn("  "), **QUESTION)
    assert verdict.turn.reply in TRY_AGAIN and rules(verdict.changes) == ["empty_reply"]


# ---------- 批改 ----------


def test_a_consistent_grading_passes_as_it_is():
    proposal = grading()
    verdict = check_grading(proposal, PACK)
    assert verdict.result is proposal and not verdict.needs_confirmation and verdict.changes == []


def test_an_error_type_outside_the_pack_is_sorted_into_other():
    verdict = check_grading(grading(error_type="计算失误"), PACK)
    assert verdict.result.error_type == "other" and rules(verdict.changes) == ["error_type"]


def test_step_numbers_are_made_consecutive():
    steps = [
        StepAssessment(index=3, student_text="3×4=12", is_correct=True),
        StepAssessment(index=7, student_text="12+2=15", is_correct=False),
    ]
    verdict = check_grading(grading(steps=steps, first=7), PACK)
    assert [step.index for step in verdict.result.steps] == [1, 2]
    assert verdict.result.first_error_step == 2 and rules(verdict.changes) == ["step_numbers"]


def test_correct_work_with_a_made_up_error_type_is_not_logged_as_a_rewrite():
    proposal = grading(final_correct=True, first=None, error_type="none")
    proposal = proposal.model_copy(
        update={"steps": [StepAssessment(index=1, student_text="3×4=12", is_correct=True)]}
    )
    verdict = check_grading(proposal, PACK)
    assert verdict.result.final_correct and verdict.result.error_type == "other"
    assert rules(verdict.changes) == []


def test_a_reference_solution_in_many_tiny_steps_is_merged():
    steps = [f"第 {number} 小步" for number in range(1, 31)]
    merged = _merge_steps(steps)
    assert len(merged) == 10
    assert [line for step in merged for line in step.split("\n")] == steps  # 一句没丢，顺序不变
    assert _merge_steps(steps[:5]) == steps[:5]  # 步数不多就不动


def test_correct_work_cannot_contain_a_wrong_step():
    verdict = check_grading(grading(final_correct=True), PACK)
    assert verdict.result.final_correct is False
    assert rules(verdict.changes) == ["wrong_step_in_correct_work"]


def test_unfinished_work_stays_unfinished_even_if_every_step_is_right():
    # 做对的几步都对，但没做完：模型的"不对"要保留，不能因为步骤都对就改成全对。
    steps = [StepAssessment(index=1, student_text="3×4=12", is_correct=True)]
    verdict = check_grading(grading(final_correct=False, first=None, steps=steps), PACK)
    assert verdict.result.final_correct is False and verdict.result.first_error_step is None
    assert verdict.changes == []


def test_first_error_step_must_point_at_a_wrong_step():
    verdict = check_grading(grading(first=1), PACK)
    assert verdict.result.first_error_step == 2
    assert rules(verdict.changes) == ["first_error_step"]


def test_a_missing_first_error_step_is_filled_in():
    verdict = check_grading(grading(first=None), PACK)
    assert verdict.result.first_error_step == 2
    assert rules(verdict.changes) == ["first_error_step"]


def test_a_first_error_step_on_all_correct_work_is_cleared():
    steps = [StepAssessment(index=1, student_text="3×4=12", is_correct=True)]
    verdict = check_grading(grading(final_correct=True, first=1, steps=steps), PACK)
    assert verdict.result.first_error_step is None and verdict.result.final_correct is True
    assert rules(verdict.changes) == ["first_error_step"]


def test_unreadable_handwriting_goes_to_a_human():
    steps = [
        StepAssessment(index=1, student_text="3×[看不清]=12", is_correct=False),
        StepAssessment(index=2, student_text="12", is_correct=True),
    ]
    verdict = check_grading(grading(steps=steps, first=1), PACK)
    assert verdict.needs_confirmation and verdict.changes == []


def test_an_empty_grading_goes_to_a_human_instead_of_calling_it_wrong():
    verdict = check_grading(grading(final_correct=True, first=None, steps=[]), PACK)
    assert verdict.needs_confirmation and verdict.result.final_correct is True


def test_the_unclear_mark_is_not_shown_to_the_coach_through_the_comment():
    result = grading().model_copy(update={"comment": "第 2 步：12+[看不清]=15，加法算错了。"})
    assert "[看不清]" not in check_grading(result, PACK).result.comment


# ---------- 标注 ----------


def test_unknown_knowledge_points_are_dropped():
    proposal = QuestionTag(
        kp_ids=["M6-01", "编的-9", "M6-01", "M6-02", "M6-03", "M6-04"],
        difficulty_tier=2,
        question_type="计算题",
        confidence=0.8,
    )
    tag, changes = check_tagging(proposal, {"M6-01", "M6-02", "M6-03", "M6-04"})
    assert tag.kp_ids == ["M6-01", "M6-02", "M6-03"]
    assert rules(changes) == ["unknown_kp"] and "编的-9" in changes[0].note


def test_a_tag_inside_the_catalogue_passes_as_it_is():
    proposal = QuestionTag(
        kp_ids=["M6-01"], difficulty_tier=2, question_type="计算题", confidence=0.8
    )
    tag, changes = check_tagging(proposal, {"M6-01"})
    assert tag is proposal and changes == []


# ---------- 出题和验题 ----------


def a_draft(answer: str = "$x=2$") -> DraftQuestion:
    return DraftQuestion(stem="解方程 $x^2-4=0$", solution_steps=["开方"], final_answer=answer)


def test_a_question_is_accepted_only_when_both_roles_agree():
    verdict = check_new_question(a_draft(), Verification(verdict="pass", final_answer="x=2"))
    assert verdict.accepted and verdict.reason == ""


def test_a_failed_verification_keeps_the_question_out():
    verdict = check_new_question(a_draft(), Verification(verdict="fail", reasons=["答案不唯一"]))
    assert not verdict.accepted and verdict.reason == "答案不唯一"


def test_a_proof_question_has_no_final_answer_to_compare():
    draft = DraftQuestion(
        stem="设 \\(n\\) 为整数。证明：\\(n(n+1)(n+2)(n+3)+1\\) 是完全平方数。",
        solution_steps=["配对", "配方"],
        final_answer="\\(n(n+1)(n+2)(n+3)+1=(n^2+3n+1)^2\\)，因此它是完全平方数",
    )
    other_words = Verification(verdict="pass", final_answer="\\((n^2+3n+1)^2\\)")
    assert check_new_question(draft, other_words).accepted
    failed = Verification(verdict="fail", reasons=["结论对七年级不成立"])
    assert not check_new_question(draft, failed).accepted


def test_different_answers_keep_the_question_out():
    verdict = check_new_question(a_draft(), Verification(verdict="pass", final_answer="x=±2"))
    assert not verdict.accepted and "不一致" in verdict.reason


def test_a_draft_without_an_answer_is_kept_out():
    verdict = check_new_question(a_draft(" "), Verification(verdict="pass", final_answer="x=2"))
    assert not verdict.accepted


# ---------- 小结 ----------


def a_summary() -> SessionSummary:
    return SessionSummary(
        what_practised=["一元一次方程"],
        errors=[SummaryError(kp_id="M6-01", error_type="operation")],
        effective_explanations=["用天平讲移项，他一下就懂了"],
        student_mood="开始有点累，后来越做越顺。",
        next_suggestion="下次先练带分数的方程。",
        memory_notes=[SummaryNote(text="讲到足球比赛的比分时特别投入")],
    )


def test_a_clean_summary_passes_as_it_is():
    summary = a_summary()
    checked, changes = check_summary(summary, kp_ids={"M6-01"}, error_types=PACK.error_type_ids())
    assert checked is summary and changes == []


def test_codes_outside_the_catalogues_are_dropped():
    summary = a_summary().model_copy(
        update={
            "errors": [
                SummaryError(kp_id="编的-1", error_type="operation"),
                SummaryError(kp_id="M6-01", error_type="乱写"),
                SummaryError(),
            ]
        }
    )
    checked, changes = check_summary(summary, kp_ids={"M6-01"}, error_types=PACK.error_type_ids())
    assert checked.errors == [] and rules(changes) == ["unknown_code", "empty_code"]


def test_the_summary_only_blames_the_topics_that_actually_went_wrong():
    # 这次只有 M6-01 出过错：模型给没做完的 M6-02 添的“其他”，不写。
    summary = a_summary().model_copy(
        update={
            "errors": [
                SummaryError(kp_id="M6-01", error_type="operation"),
                SummaryError(kp_id="M6-02", error_type="other"),
                SummaryError(kp_id="", error_type="other"),
            ]
        }
    )
    checked, changes = check_summary(
        summary, kp_ids={"M6-01", "M6-02"}, error_types=PACK.error_type_ids()
    )
    assert len(checked.errors) == 3 and changes == []  # 不说哪些知识点出过错，就只认清单
    checked, changes = check_summary(
        summary,
        kp_ids={"M6-01", "M6-02"},
        error_types=PACK.error_type_ids(),
        error_kps={"M6-01"},
    )
    assert [(error.kp_id, error.error_type) for error in checked.errors] == [
        ("M6-01", "operation"),
        ("", "other"),
    ]
    assert rules(changes) == ["model_error"]


def test_a_point_not_practised_this_time_stays_on_the_note_and_talk_about_this_session_is_dropped():
    """练方程时发现有理数加减不稳：这条就挂在有理数上，不抹成“关于这个学生”。"""
    summary = SessionSummary(
        memory_notes=[
            SummaryNote(text="练方程时发现有理数加减不稳，负号常弄错", kp_ids=["M5-02"]),
            SummaryNote(text="这次没有提交作答，看不出卡在哪"),
            SummaryNote(text="讲过天平以后能自己往下做", same_as=[7, 8]),
            SummaryNote(text="一元一次方程掌握度 80%", kp_id="M5-02"),
        ],
        resolved_memory_ids=[7, 99],
    )
    checked, changes = check_summary(
        summary, kp_ids={"M6-01"}, error_types=PACK.error_type_ids(), known=[7]
    )
    assert [(note.text, note.kp_ids, note.same_as) for note in checked.memory_notes] == [
        ("练方程时发现有理数加减不稳，负号常弄错", ["M5-02"], []),
        ("讲过天平以后能自己往下做", [], [7]),
    ]
    assert checked.resolved_memory_ids == [7]
    assert rules(changes) == ["empty_talk", "model_number", "not_known", "not_known"]


def test_too_many_points_on_a_note_is_said_as_that_not_as_an_unknown_number():
    """知识点超过三个被截掉，和指了没给他看过的编号，是两回事，日志里分开说。"""
    # kp_ids 自己最多三个，走不到“超了被截”；走得到的是老写法的 kp_id 里另填了一个。
    note = {"text": "这几个知识点连在一起就容易乱", "kp_ids": ["M5-01", "M5-02"]}
    summary = SessionSummary(memory_notes=[SummaryNote(**note, kp_id="M5-03", same_as=[7])])
    checked, changes = check_summary(summary, kp_ids=set(), error_types=[], known=[7])
    assert [(item.kp_ids, item.same_as) for item in checked.memory_notes] == [
        (["M5-01", "M5-02", "M5-03"], [7])
    ]
    assert rules(changes) == ["tidied_kps"]

    both = SessionSummary(memory_notes=[SummaryNote(**note, kp_id="M5-03", same_as=[7, 99])])
    _, changes = check_summary(both, kp_ids=set(), error_types=[], known=[7])
    assert rules(changes) == ["not_known", "tidied_kps"]


def test_judgements_of_the_child_never_reach_the_memory():
    summary = a_summary().model_copy(
        update={
            "memory_notes": [
                SummaryNote(text="他很粗心，总是抄错数"),
                SummaryNote(text="喜欢足球"),
            ],
            "effective_explanations": ["这孩子很聪明，一点就通"],
        }
    )
    checked, changes = check_summary(summary, kp_ids={"M6-01"}, error_types=PACK.error_type_ids())
    assert [note.text for note in checked.memory_notes] == ["喜欢足球"]
    assert checked.effective_explanations == []
    assert rules(changes) == ["judgement", "judgement"]


def test_pushing_back_on_a_label_is_not_a_judgement():
    # 孩子说自己笨，教练接住他：这些话里虽然带着那个词，说的是“不是这样”。
    for text in (
        "别这么说，你不是笨，是方法没对上。",
        "这回不是粗心，是没看清题目。",
        "别说自己懒，你只是还没开始。",
        "并不笨，也不是态度问题。",
    ):
        assert judging_word(text) == ""
        kept, change = safe_sentence(text)
        assert (kept, change) == (text, None)
    # 真在贴标签的，一个分句一个分句地认：前半句否认了，后半句照旧算。
    for text, word in (
        ("你就是太粗心了", "粗心"),
        ("不是笨，是懒。", "懒"),
        ("你没有天赋", "天赋"),
        ("并不是不努力，是笨。", "笨"),
    ):
        assert judging_word(text) == word


def test_numbers_reported_by_the_model_are_not_kept():
    summary = a_summary().model_copy(
        update={
            "memory_notes": [
                SummaryNote(text="一元一次方程掌握度 80%"),
                SummaryNote(text="移项已经比较稳"),
            ],
            "next_suggestion": "正确率只有 60%，要多练。",
        }
    )
    checked, changes = check_summary(summary, kp_ids={"M6-01"}, error_types=PACK.error_type_ids())
    assert [note.text for note in checked.memory_notes] == ["移项已经比较稳"]
    assert checked.next_suggestion == "" and rules(changes) == ["model_number", "model_number"]


def test_an_observation_keeps_the_point_it_names_even_if_it_was_not_practised():
    """练方程时发现他别的知识点不稳，模型填了那个知识点：守卫不抹掉。是不是知识库里真有的，
    写进记忆的时候再对（见 memory.add_from_summary）。"""
    summary = a_summary().model_copy(
        update={
            "memory_notes": [
                SummaryNote(text="移项时忘变号", kp_id="M6-01"),
                SummaryNote(text="喜欢恐龙", kp_id="编的-7"),
            ]
        }
    )
    checked, changes = check_summary(summary, kp_ids={"M6-01"}, error_types=PACK.error_type_ids())
    assert [(note.text, note.kp_id) for note in checked.memory_notes] == [
        ("移项时忘变号", "M6-01"),
        ("喜欢恐龙", "编的-7"),
    ]
    assert rules(changes) == []


def test_a_question_that_is_easier_than_it_claims_is_kept_out():
    # 面向学有余力的学生，挂着高档位的简单题比没有题更糟。
    verdict = check_new_question(
        a_draft(), Verification(verdict="pass", final_answer="x=2", difficulty_match="too_easy")
    )
    assert not verdict.accepted and "比想要的难度简单" in verdict.reason


def test_a_question_that_is_harder_than_it_claims_is_kept_out_too():
    # 档位是给学生模型算掌握度用的，名不副实会把账算乱。
    verdict = check_new_question(
        a_draft(), Verification(verdict="pass", final_answer="x=2", difficulty_match="too_hard")
    )
    assert not verdict.accepted and "比想要的难度难" in verdict.reason


def test_only_the_parts_that_are_not_proofs_need_matching_answers():
    stem = "记 \\(N=n^5-n\\)。\n（1）分解 \\(N\\)；（2）证明 \\(N\\) 能被 \\(30\\) 整除。"
    draft = DraftQuestion(
        stem=stem,
        solution_steps=["略"],
        final_answer="(1) \\(n(n-1)(n+1)(n^2+1)\\)；(2) 对任意整数 \\(n\\) 都成立",
    )
    verified = Verification(verdict="pass", final_answer="(1) \\(n(n-1)(n+1)(n^2+1)\\)；(2) 略")
    assert check_new_question(draft, verified).accepted
    # 不用证明的那一问还是要对上。
    wrong = Verification(verdict="pass", final_answer="(1) \\(n(n-1)(n+1)(n^2-1)\\)；(2) 略")
    assert not check_new_question(draft, wrong).accepted


def test_a_draft_that_forgot_final_answer_takes_it_from_the_last_step():
    """化学真实跑出来的：出题员把最终答案写成了最后一步，没写 final_answer，连试三次都这样。"""
    draft = DraftQuestion.model_validate(
        {
            "stem": "实验室制氧气",
            "solution_steps": ["过氧化氢在二氧化锰催化下分解", "(1) 1.6 g；(2) 催化作用"],
        }
    )
    assert draft.final_answer == "(1) 1.6 g；(2) 催化作用"
    assert draft.solution_steps[-1] == draft.final_answer
    # 写了的不动。
    written = a_draft()
    assert DraftQuestion.model_validate(written.model_dump()).final_answer == written.final_answer
