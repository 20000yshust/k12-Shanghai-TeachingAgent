# 作者: Niles Yang，商用必究
"""组合题：一道题要把几个知识点串起来才做得出。

考试里拉开差距的都是这样的题：每个知识点单拎出来会还不够，还得看得出先做什么、后做什么、
哪一步用哪一个。这里定的是组合题的规矩，全是代码，不问模型：
- 哪几个知识点能搭在一起：两个起，不设上限，可以跨科（一道题里既列方程又算密度）；
- 从第几档起步：这几个里他现在练得最低的那一档。组合题卡在最短的那块板上；
- 最高练到第几档：一律到顶。单个知识点有“这个年级只要求到第几档”，组合题不看它；
- 验题员独立做完，说这道题没用上哪个知识点，这道题就不要（见 pipelines.draft_and_verify）；
- 给不知道怎么搭的孩子推荐几组。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KnowledgePoint, Student, StudentKpState
from app.harness import progress, student_model
from app.harness import subjects as subject_book
from app.kb import store as kb
from app.packs import load_subject_pack

LEAST = 2  # 组合题至少几个知识点。最多几个不设限：想串一章、串两科都行
PREREQUISITES = 2  # 推荐里一组最多带几个“要先会的”
TITLE = "组合题：{names}"
TITLE_MOST = 4  # 标题里最多写几个知识点，多了写“等 N 个”
SUGGESTED = 4  # 推荐几组


class ComboError(Exception):
    """这几个知识点搭不成组合题。话是说给学生听的，界面直接显示。"""


def names(db: Session, kp_ids: Sequence[str]) -> list[str]:
    return [kb.kp_name(db, kp_id) for kp_id in kp_ids]


def crosses(db: Session, kp_ids: Sequence[str]) -> bool:
    """这几个知识点是不是不止一科。"""
    subjects = {kp.subject for kp in (kb.get_kp(db, kp_id) for kp_id in kp_ids) if kp is not None}
    return len(subjects) > 1


def labelled(db: Session, kp_ids: Sequence[str]) -> list[str]:
    """给出题员、验题员看的名字：跨科的带上科名（“物理：浮力”），同一科的就是知识点自己的名字。"""
    if not crosses(db, kp_ids):
        return names(db, kp_ids)
    return [
        f"{subject_book.name(kp.subject)}：{kp.name}"
        for kp in (kb.get_kp(db, kp_id) for kp_id in kp_ids)
        if kp is not None
    ]


def title(db: Session, kp_ids: Sequence[str]) -> str:
    shown = labelled(db, kp_ids)
    if len(shown) > TITLE_MOST:
        # 串得多的，标题里只写头几个，后面说还有几个。
        shown = [*shown[:3], f"等 {len(shown)} 个知识点"]
    return TITLE.format(names="、".join(shown))


def check(db: Session, kp_id: str, kp_ids: Iterable[str]) -> list[str]:
    """孩子挑的知识点能不能搭成组合题。能就返回这一组（去掉重复的，保持他挑的先后）。

    一个也没有返回空；只有一个也照样返回，不过是单独练它，不在这里查（调用方走单独练的路）。
    几个都不嫌多，跨科也行：这次练习算第一个知识点那一科的，别的科的知识点带着科名列给出题员。
    """
    picked = list(dict.fromkeys(kp for kp in (kp_id, *kp_ids) if kp))
    if len(picked) <= 1:
        return picked
    if any(kb.get_kp(db, kp) is None for kp in picked):
        raise ComboError("有知识点不在知识库里，换一个试试")
    return picked


def starting_tier(db: Session, student: Student, kp_ids: Sequence[str]) -> int:
    """组合题从第几档起步：这几个知识点里，他现在练得最低的那一档。"""
    return min(
        student_model.tier_for(
            db,
            student_id=student.id,
            kp_id=kp_id,
            tier_cap=kb.tier_cap(db, kp_id, student.grade),
        )
        for kp_id in kp_ids
    )


def ceiling(db: Session, student: Student, kp_ids: Sequence[str], subject: str) -> int:
    """组合题最高练到第几档：一律到顶（学科包的最高档）。

    单个知识点有“这个年级只要求到第几档”，组合题不看它：几个串起来的题可以比其中任何一块都难，
    串得越多、跨得越远，越能出难题。每个知识点各自的要求照旧写给出题员，它在题里只用到要求到的程度。
    """
    return load_subject_pack(subject).top_tier


def _learned(db: Session, student: Student, subject: str) -> list[KnowledgePoint]:
    """能拿来搭组合的知识点，按课本顺序：学过的（以前各年级的都算）；没标讲到哪的，就是本年级的。"""
    taught = progress.taught_kps(db, student, subject=subject)
    rows = db.scalars(select(KnowledgePoint).where(KnowledgePoint.subject == subject)).all()
    if taught is not None:
        rows = [kp for kp in rows if kp.id in taught]
    else:
        rows = [kp for kp in rows if kp.grade == student.grade]
    return kb.by_textbook(rows)


def _practised(db: Session, student: Student) -> set[str]:
    return set(
        db.scalars(
            select(StudentKpState.kp_id).where(
                StudentKpState.student_id == student.id, StudentKpState.attempts > 0
            )
        ).all()
    )


def suggest(db: Session, student: Student, subject: str, limit: int = SUGGESTED) -> list[dict]:
    """推荐几组可以搭在一起的知识点。只用代码按先修关系和课本顺序找，不问模型。

    两种搭法：
    - 新学的搭它要先会的：「一次函数」要先会「二元一次方程组」，把它俩串在一道题里最见功夫；
    - 同一章里挨着的两个：一章里的知识点常常放在一道题里考。
    从最近学的往前找；他练过的知识点多的那几组排在前面。每组是 kp_ids、names、reason。
    推荐的都是同一科里的：哪一科的知识点该和哪一科搭配，知识库里没写，跨科的组合让孩子自己挑。
    """
    learned = _learned(db, student, subject)
    practised = _practised(db, student)
    found: dict[frozenset[str], dict] = {}

    def add(kp_ids: list[str], reason: str) -> None:
        found.setdefault(
            frozenset(kp_ids),
            {"kp_ids": kp_ids, "names": names(db, kp_ids), "reason": reason},
        )

    for step, later in enumerate(reversed(learned)):  # 最近学的在前
        earlier = kb.by_textbook(
            [kp for kp in kb.prerequisites(db, later.id) if kp.subject == subject]
        )
        if earlier:
            # 先会的不止一个时，先挑他练过的。
            picked = sorted(earlier, key=lambda kp: kp.id not in practised)[:PREREQUISITES]
            how = "和".join(f"「{kp.name}」" for kp in picked)
            add(
                [*(kp.id for kp in picked), later.id],
                f"「{later.name}」要先会{how}：把它串在一道题里用",
            )
        # 同一章里、排在它前面的那一个。
        before = next(
            (
                kp
                for kp in reversed(learned[: len(learned) - 1 - step])
                if kp.chapter == later.chapter
            ),
            None,
        )
        if before is not None:
            add(
                [before.id, later.id],
                f"同一章里的：「{before.name}」和「{later.name}」常放在一道题里考",
            )
    ordered = sorted(
        found.values(),
        key=lambda row: -sum(1 for kp_id in row["kp_ids"] if kp_id in practised),
    )
    return ordered[:limit]
