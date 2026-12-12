"""教练的记忆：存下来，按需要想起来，拼成每轮带给教练的学习卡。

记忆是学生私有的：这里的每个函数都只认传进来的 student_id，查不到另一个学生的任何东西。
关于学生整体的记法（兴趣、习惯）每轮都带给教练；只和某个知识点有关的，练到它时才想起来。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.schemas import SessionSummary
from app.db.models import MemoryItem, MemoryKind, StudentKpState
from app.harness.text import similarity
from app.llm.usage import utcnow

# 学习卡里最多带几条：整体了解 8 条，和这次有关的 4 条。卡片短，教练才看得进去。
GENERAL_LIMIT = 8
RELATED_LIMIT = 4
# 一条记忆和当前知识点对得上，加这么多分；文字重合度的满分是 1。
KP_BONUS = 0.6


def add(
    db: Session,
    *,
    student_id: int,
    kind: MemoryKind | str,
    text: str,
    kp_ids: Sequence[str] = (),
    source_session_id: int | None = None,
) -> MemoryItem | None:
    """记一条。空的不记，同一句话不记两遍。"""
    text = text.strip()
    if not text:
        return None
    same = db.scalars(
        select(MemoryItem).where(
            MemoryItem.student_id == student_id,
            MemoryItem.kind == kind,
            MemoryItem.text == text,
            MemoryItem.hidden_at.is_(None),
        )
    ).first()
    if same is not None:
        return same
    item = MemoryItem(
        student_id=student_id,
        kind=kind,
        text=text,
        kp_ids=list(kp_ids),
        source_session_id=source_session_id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def add_from_summary(
    db: Session,
    *,
    student_id: int,
    session_id: int,
    summary: SessionSummary,
    kp_ids: Sequence[str] = (),
) -> list[MemoryItem]:
    """把一份过了关的小结写进记忆：长期观察和有效讲法。"""
    items = []
    for note in summary.memory_notes:
        items.append(
            add(
                db,
                student_id=student_id,
                kind=MemoryKind.OBSERVATION,
                text=note.text,
                kp_ids=[note.kp_id] if note.kp_id else [],
                source_session_id=session_id,
            )
        )
    for text in summary.effective_explanations:
        items.append(
            add(
                db,
                student_id=student_id,
                kind=MemoryKind.EXPLANATION,
                text=text,
                kp_ids=kp_ids,
                source_session_id=session_id,
            )
        )
    return [item for item in items if item is not None]


def visible(
    db: Session, *, student_id: int, kinds: Sequence[MemoryKind | str] | None = None
) -> list[MemoryItem]:
    """这个学生还没被删掉的记忆，新的在前。"""
    conditions = [MemoryItem.student_id == student_id, MemoryItem.hidden_at.is_(None)]
    if kinds:
        conditions.append(MemoryItem.kind.in_(kinds))
    return list(
        db.scalars(select(MemoryItem).where(*conditions).order_by(MemoryItem.id.desc())).all()
    )


def edit(db: Session, item: MemoryItem, *, text: str) -> MemoryItem:
    """家长改一条记忆的说法。"""
    item.text = text.strip() or item.text
    item.updated_at = utcnow()
    db.commit()
    db.refresh(item)
    return item


def hide(db: Session, item: MemoryItem) -> None:
    """家长觉得这条不对：收起来，不真删。"""
    item.hidden_at = utcnow()
    db.commit()


def recall(
    db: Session,
    *,
    student_id: int,
    query: str,
    kp_ids: Sequence[str] = (),
    limit: int = RELATED_LIMIT,
) -> list[MemoryItem]:
    """想起和眼下有关的记忆：和当前知识点对得上的，或者文字说得是一回事的。"""
    wanted = set(kp_ids)
    scored: list[tuple[float, int, MemoryItem]] = []
    for item in visible(db, student_id=student_id):
        if not item.kp_ids:
            continue  # 关于学生整体的记忆每轮都带，不在这里挑
        score = similarity(query, item.text) + KP_BONUS * len(wanted & set(item.kp_ids))
        if score > 0:
            scored.append((-score, -item.id, item))
    return [item for _, _, item in sorted(scored, key=lambda entry: entry[:2])][:limit]


def learning_card(
    db: Session, *, student_id: int, kp_names: Mapping[str, str] | None = None, question: str = ""
) -> str:
    """教练每轮看到的学习卡：对这个学生的了解、和这次有关的记忆、这个知识点练得怎么样。

    卡片上的数字全部来自学生模型，是代码算的。
    """
    names = dict(kp_names or {})
    about = [item for item in visible(db, student_id=student_id) if not item.kp_ids]
    lines = ["## 学习卡", "### 关于这个学生"]
    lines += [f"- {item.text}" for item in about[:GENERAL_LIMIT]] or [
        "- 还了解得不多，这次多听听他怎么说。"
    ]

    related = recall(
        db,
        student_id=student_id,
        query=" ".join([*names.values(), question]),
        kp_ids=list(names),
    )
    if related:
        lines.append("### 和这次练习有关的记忆")
        for item in related:
            lines.append(f"- {_label(item, names)}")

    lines.append("### 这个知识点的练习情况")
    states = _states(db, student_id=student_id, kp_ids=list(names))
    for kp_id, name in names.items():
        lines.append(f"- {describe(name, states.get(kp_id))}")
    return "\n".join(lines)


def describe(name: str, row: StudentKpState | None) -> str:
    """一个知识点练得怎么样，一句话。"""
    if row is None or row.attempts == 0:
        return f"{name}：第一次练"
    line = f"{name}：练过 {row.attempts} 次，做对 {row.correct} 次，现在练第 {row.tier} 档"
    if row.streak >= 2:
        line += f"，最近连着做对 {row.streak} 次"
    return line


def _label(item: MemoryItem, names: Mapping[str, str]) -> str:
    if item.kind == MemoryKind.EXPLANATION:
        return f"有效讲法：{item.text}"
    if item.kind == MemoryKind.INTEREST:
        # 课外探索记下的：练习同一个知识点时想得起来，举例能贴着他的兴趣。
        where = "、".join(names[kp_id] for kp_id in item.kp_ids if kp_id in names)
        return (
            f"他课外想弄明白的：{item.text}（{where}）"
            if where
            else f"他课外想弄明白的：{item.text}"
        )
    where = "、".join(names[kp_id] for kp_id in item.kp_ids if kp_id in names)
    return f"{item.text}（{where}）" if where else item.text


def _states(db: Session, *, student_id: int, kp_ids: Sequence[str]) -> dict[str, StudentKpState]:
    if not kp_ids:
        return {}
    rows = db.scalars(
        select(StudentKpState).where(
            StudentKpState.student_id == student_id, StudentKpState.kp_id.in_(list(kp_ids))
        )
    ).all()
    return {row.kp_id: row for row in rows}
