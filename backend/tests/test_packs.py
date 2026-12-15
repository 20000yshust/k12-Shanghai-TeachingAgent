# 作者: Niles Yang，商用必究
from __future__ import annotations

import re

import pytest

from app.agents.roles import AUTONOMY_RULES, tutor_system_prompt
from app.grades import grade_label
from app.packs import (
    SHARED_PROMPTS,
    SUBJECTS_DIR,
    list_subject_packs,
    load_stages,
    load_subject_pack,
    prompt_keys,
    stage_for_grade,
)


def test_math_pack_has_six_tiers_error_types_and_prompts():
    pack = load_subject_pack("math")
    assert [tier.id for tier in pack.difficulty_tiers] == [1, 2, 3, 4, 5, 6]
    assert [tier.name for tier in pack.difficulty_tiers][-2:] == ["压轴", "拔高拓展"]
    assert pack.top_tier == 6
    # 每一档都说得清什么样的题才算，出题员和验题员都靠它。
    assert all(tier.note for tier in pack.difficulty_tiers)
    assert "一步套公式的不算" in pack.tier_note(3)
    assert "6：拔高拓展——" in pack.tier_lines()
    # 整体按拔高定位，这句话会进教练的岗位说明。
    assert "拔高" in pack.orientation
    assert "other" in pack.error_type_ids()
    assert pack.error_type_name("operation") == "运算失误"
    assert pack.tier_name(3) == "综合应用"
    rendered = pack.render("grader", error_types="x：分类", image_note="共 2 张")
    assert "批改员" in rendered and "x：分类" in rendered and "共 2 张" in rendered


def test_unknown_subject_pack_is_reported_clearly():
    with pytest.raises(KeyError):
        load_subject_pack("no-such-subject")


def test_every_grade_from_grade_6_to_12_belongs_to_exactly_one_stage():
    owner: dict[int, str] = {}
    for stage in load_stages():
        for grade in stage.grades:
            assert grade not in owner, f"年级 {grade} 同时属于两个学段"
            owner[grade] = stage.id
    assert sorted(owner) == list(range(6, 13))


@pytest.mark.parametrize(
    ("grade", "stage_id", "label"),
    [
        (6, "junior_foundation", "六年级（预备班）"),
        (7, "junior_foundation", "七年级（初一）"),
        (8, "junior_divergence", "八年级（初二）"),
        (9, "junior_divergence", "九年级（初三）"),
        (10, "senior_adaptation", "高一"),
        (11, "senior_advance", "高二"),
        (12, "exam_sprint", "高三"),
    ],
)
def test_stage_and_label_for_grade(grade, stage_id, label):
    assert stage_for_grade(grade).id == stage_id
    assert grade_label(grade) == label


def test_every_stage_has_a_tone_and_a_known_autonomy_rule():
    for stage in load_stages():
        assert stage.tone
        assert stage.student_autonomy in AUTONOMY_RULES
        assert 0 < stage.session_minutes.min <= stage.session_minutes.max


def test_tutor_prompt_takes_subject_from_pack_and_tone_from_stage():
    prompt = tutor_system_prompt(
        load_subject_pack("math"),
        stage_for_grade(6),
        coach_name="阿基米德",
        student_name="小舟",
        grade_label=grade_label(6),
    )
    assert "阿基米德" in prompt and "小舟" in prompt and "数学教练" in prompt
    assert stage_for_grade(6).tone in prompt
    assert AUTONOMY_RULES["guided"] in prompt
    assert '学生没有点"看解答"，就不给完整答案' in prompt
    assert load_subject_pack("math").orientation in prompt
    assert "学生独立做对后，系统会自动把下一题调难一档" in prompt


def test_installed_subject_packs_are_listed():
    assert "math" in list_subject_packs()


# 提示词里由学科包自己带进去的那几项。
BUILT_IN = {"subject_name", "writing", "beyond", "question_types", "easy", "reply_style"}


def placeholders(text: str) -> set[str]:
    return set(re.findall(r"\$\{?([a-z_]+)\}?", text))  # $名字 和 ${名字} 都认


def test_the_prompts_are_shared_and_every_subject_fills_in_its_own_part():
    """提示词只有一份，各科共用。学科特有的说法（公式怎么写、有哪些题型）由学科包带进去。"""
    assert len(prompt_keys()) == 25
    assert not (SUBJECTS_DIR / "math" / "prompts").exists()
    assert sorted(list_subject_packs()) == [
        "biology",
        "chemistry",
        "chinese",
        "english",
        "geography",
        "history",
        "math",
        "physics",
        "politics",
    ]
    for subject in list_subject_packs():
        pack = load_subject_pack(subject)
        notes = pack.notes
        assert notes.writing and notes.beyond.startswith("（比如"), subject
        assert notes.question_types and notes.easy and notes.reply_style, subject
        # 六档、档档说得清，错因里有“其他”，探索有玩法：引擎按这些走。
        assert [tier.id for tier in pack.difficulty_tiers] == [1, 2, 3, 4, 5, 6], subject
        assert all(tier.note for tier in pack.difficulty_tiers), subject
        assert pack.tier_names() == load_subject_pack("math").tier_names(), subject
        assert "拔高" in pack.orientation and "other" in pack.error_type_ids(), subject
        assert pack.explore.playstyle and not pack.prompts, subject
        # 每一份共用的提示词，这个学科包都填得满：剩下的参数由各个角色给。
        for key in prompt_keys():
            names = placeholders(pack.prompt_path(key).read_text(encoding="utf-8"))
            assert names - BUILT_IN == PLACEHOLDERS[key] - BUILT_IN, (subject, key)
            pack.render(key, **{name: "x" for name in names - BUILT_IN})


PLACEHOLDERS = {
    path.stem: placeholders(path.read_text(encoding="utf-8"))
    for path in sorted(SHARED_PROMPTS.glob("*.md"))
}


def test_what_is_subject_specific_comes_from_the_pack_not_from_the_prompt():
    """同一份提示词，数学和英语填出来不一样：怎么写公式、有哪些题型、回话怎么写。"""
    maths, english = load_subject_pack("math"), load_subject_pack("english")
    assert "LaTeX" in maths.render("reader") and "LaTeX" not in english.render("reader")
    assert "英文照原文写" in english.render("reader")
    math_tag = maths.render("tagger", knowledge_points="x", tiers="y")
    english_tag = english.render("tagger", knowledge_points="x", tiers="y")
    assert "证明题" in math_tag and "证明题" not in english_tag and "语法填空" in english_tag
    assert "套公式" in math_tag and "套公式" not in english_tag
    chemistry = load_subject_pack("chemistry").render("setter")
    assert "H₂O" in chemistry and "十字相乘法" not in chemistry
    assert "十字相乘法" in maths.render("setter")
    assert "英文的单词和例句照英文写" in english.render(
        "tutor",
        coach_name="c",
        student_name="s",
        grade_label="g",
        tone="t",
        autonomy_rule="a",
        orientation="o",
    )
    # 商量周计划是各科一起的：教练在这里不只是哪一科的教练。
    talk = maths.render(
        "plan_talk",
        coach_name="阿基米德",
        student_name="小舟",
        grade_label="七年级（初一）",
        tone="平和",
        subject_name="",
    )
    assert "学生小舟的教练" in talk
    for path in SHARED_PROMPTS.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        assert "数学" not in text.replace("喜欢数学", ""), path.name
