# 作者: Niles Yang，商用必究
"""教练的记忆：存下来，按需要想起来，拼成每轮带给教练的学习卡。

记忆是学生私有的：这里的每个函数都只认传进来的 student_id，查不到另一个学生的任何东西。
关于学生整体的记法（家长说的、长期结论、兴趣、习惯）每轮都带给教练；只和某个知识点有关的，
练到它时才想起来。针对某一道具体题的有效讲法，只在那道题（或者说得是一回事的题）又出现时才想起来。
学习卡上还有几段是代码按记录算出来的，不问模型：他平时怎么做题、这个知识点练得怎么样、
最近几次、上一次留下的话（数字都在 student_model 里算）。

记忆是活的：同一件事模型又写了一遍，给原来那条加一回“见过的次数”，不另记；这场看出来
某条已经好了，当场收起；一个知识点练稳了，比那还早的记录在学习卡上标成“早期记录”；
家长写的短期备注有有效期。收起来的都不真删，家长在“教练对我的了解”里看得到原因，能恢复。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import dates
from app.agents.schemas import SessionSummary, SummaryNote
from app.db.models import (
    ItemSource,
    KnowledgePoint,
    MemoryItem,
    MemoryKind,
    PracticeSession,
    SessionItem,
    SessionTurn,
    Speaker,
    StudentKpState,
    TurnKind,
)
from app.harness import curiosity, guards, student_model
from app.harness import subjects as subject_book
from app.harness.text import alike, covering
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack

# 学习卡里最多带几条：整体了解 8 条，和这次有关的 4 条。卡片短，教练才看得进去。
GENERAL_LIMIT = 8
RELATED_LIMIT = 4
# 一条记忆和当前知识点对得上，加这么多分；文字对得上的满分是 1。
KP_BONUS = 0.6
# 两句话互相都有这么大一部分对得上，才算说的是同一件事，不记两遍。只管得住只差一两个字的；
# 换了个说法的要靠模型在 same_as 里指出来（“用天平讲移项”和“用数轴讲移项”字面上七成像，
# 不是一回事，字面上分不出来）。
SAME_AGAIN = 0.85
# 和当前的知识点对不上、只靠文字找出来的记忆，至少要有这么大一部分在眼下这道题里出现过。
# 以前是只要共有一个双字就算对得上，一句“的是”“一个”就能把不相干的旧事带出来。
LEAST_RELATED = 0.25
# 只有模型写的才做“像就不记”：家长亲手补的事实和喜好，他说了算。
WRITTEN_BY_MODEL = (
    MemoryKind.OBSERVATION,
    MemoryKind.EXPLANATION,
    MemoryKind.INTEREST,
    MemoryKind.CONCLUSION,
)
# 一次会话最多记几条有效讲法。记多了就成了教练说过的话的流水账。
EXPLANATIONS_KEPT = 2
# 学习卡上，一个知识点最多带几条管用的讲法。
EXPLANATIONS_SHOWN = 2
# 同一个地方（同一个知识点，或者“关于这个学生”）最多留几条讲法，多了把最旧的收起来。
EXPLANATIONS_PER_SCOPE = 6
# “关于这个学生”只收这几类：家长说的、长期结论、整体观察。有效讲法是针对某一道题怎么讲的，
# 练别的题也带着它，只会把别的挤出去。
ABOUT_KINDS = (
    MemoryKind.FACT,
    MemoryKind.PREFERENCE,
    MemoryKind.CONCLUSION,
    MemoryKind.OBSERVATION,
)
ABOUT_INTERESTS = 2  # 课外探索记下的兴趣，最多带最新的几条
# 没挂知识点的这几类平时不带着，文字和眼下的题对得上才想起来。
LOOSE_KINDS = (MemoryKind.EXPLANATION, MemoryKind.INTEREST)
# “关于这个学生”里谁排前面：家长说的最要紧，其次是每周提炼的长期结论，单次的观察在后面。
RANK = {"fact": 0, "preference": 0, "conclusion": 1, "observation": 2}
# 一个知识点练到这几档以上、最近又连着做对这么多次，比这一串连对还早的记录就是早期记录了。
OVERCOME_AT = (4, 3)
# 出题员挑情境时可以贴着的东西最多带几条。
FLAVOUR_MOST = 2
# 商量计划时带几条家长写的作息、近况。
SCHEDULE_MOST = 4
# 家长写的备注的有效期。“仅本周”到这个星期天的夜里为止。
TERMS = ("长期", "仅本周", "30天内")


def term_end(term: str, now: datetime | None = None) -> datetime | None:
    """一种有效期到什么时候为止；长期有效的返回空。"""
    now = now or utcnow()
    if term == "仅本周":
        # 这个星期天过完为止：页面上写“到几月几日为止”，写的得是最后有效的那一天。
        sunday = dates.add_days(dates.week_start(dates.local_day(now)), 6)
        _, monday = dates.bounds_utc(sunday)
        return monday - timedelta(seconds=1)
    if term == "30天内":
        return now + timedelta(days=30)
    return None


def add(
    db: Session,
    *,
    student_id: int,
    kind: MemoryKind | str,
    text: str,
    kp_ids: Sequence[str] = (),
    source_session_id: int | None = None,
    subject: str = "",
    expires_at: datetime | None = None,
) -> MemoryItem | None:
    """记一条。空的不记；同一句话不记两遍，模型写的意思相同的也不记（那条算又见了一回）。

    subject 是这条记忆属于哪一科。没说，就看它挂的知识点；都没有就是不分科，练哪一科都带着。
    """
    text = text.strip()
    if not text:
        return None
    kind = str(kind)
    where = subject or (subject_book.of_kp(db, kp_ids[0]) if kp_ids else "")
    same = db.scalars(
        select(MemoryItem).where(
            MemoryItem.student_id == student_id,
            MemoryItem.kind == kind,
            MemoryItem.text == text,
            MemoryItem.subject == where,
            MemoryItem.hidden_at.is_(None),
        )
    ).first()
    if same is not None:
        # 同一句话在另一个知识点上也成立：把那个知识点也挂上，不另记一条。
        if kp_ids and same.kp_ids and not set(kp_ids) <= set(same.kp_ids):
            same.kp_ids = sorted({*same.kp_ids, *kp_ids})
            db.commit()
            db.refresh(same)
        if kind in WRITTEN_BY_MODEL:
            return seen_again(db, same)
        return same
    if kind in WRITTEN_BY_MODEL:
        scope = set(kp_ids)
        for item in visible(db, student_id=student_id, kinds=[kind], subject=where):
            if (
                item.subject == where
                and set(item.kp_ids) == scope
                and alike(text, item.text) >= SAME_AGAIN
            ):
                return seen_again(db, item)
    item = MemoryItem(
        student_id=student_id,
        kind=kind,
        text=text,
        kp_ids=list(kp_ids),
        subject=where,
        source_session_id=source_session_id,
        expires_at=expires_at,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    if kind == MemoryKind.EXPLANATION:
        keep_newest(db, student_id=student_id, kp_ids=kp_ids, subject=item.subject)
    return item


def seen_again(db: Session, item: MemoryItem) -> MemoryItem:
    """同一件事又见了一回：原来那条多记一回，不另记一条。"""
    item.evidence_count = (item.evidence_count or 1) + 1
    item.updated_at = utcnow()
    db.commit()
    db.refresh(item)
    return item


def keep_newest(db: Session, *, student_id: int, kp_ids: Sequence[str], subject: str) -> None:
    """同一个地方的讲法只留最新的几条，更旧的收起来（写明原因，家长能恢复）。"""
    scope = set(kp_ids)
    rows = [
        item
        for item in visible(
            db, student_id=student_id, kinds=[MemoryKind.EXPLANATION], subject=subject
        )
        if set(item.kp_ids) == scope
    ]
    for item in rows[EXPLANATIONS_PER_SCOPE:]:
        retire(db, item, why="同一个地方管用的讲法留最新的几条，这条收起来了")


def retire(
    db: Session,
    item: MemoryItem,
    *,
    why: str,
    by: MemoryItem | None = None,
    save: bool = True,
) -> None:
    """收起一条：不真删，记下原因；是被哪一条长期结论取代的也记下。

    save 是 False 的时候只改不存：调用方自己手里还有没存完的改动，让它一并存。
    """
    item.hidden_at = utcnow()
    item.hidden_why = why
    item.superseded_by = by.id if by is not None else None
    if save:
        db.commit()


def add_notes(
    db: Session,
    *,
    student_id: int,
    notes: Sequence[SummaryNote],
    kp_ids: Sequence[str] = (),
    subject: str = "",
    resolved: Sequence[int] = (),
    source_session_id: int | None = None,
) -> list[MemoryItem]:
    """小结里的长期观察写进记忆（一场练习的小结、一份卷子的观察都是它）。

    模型说一条观察和已经知道的某一条（[#编号]）是同一件事：那条多记一回，不另记。
    说某一条这次看出来已经好了：那条当场收起来。
    观察挂的知识点编号对着知识库核：有的就留着，哪怕是别的知识点的（练方程时发现他移项不稳，
    这条就该挂在移项上）；知识库里没有的编号不挂，这条算这一科的整体观察。
    “这次没交作答，看不出卡在哪”说的是这一次，不是这个学生：守卫拦过一道，这里再拦一道。
    """
    items: list[MemoryItem] = []
    for note in notes:
        if guards.empty_talk(note.text):
            continue
        again = [
            item
            for item in (db.get(MemoryItem, number) for number in note.same_as)
            if item is not None and item.student_id == student_id and item.hidden_at is None
        ]
        if again:
            items += [seen_again(db, item) for item in again]
            continue
        written = add(
            db,
            student_id=student_id,
            kind=MemoryKind.OBSERVATION,
            text=note.text,
            kp_ids=hangable(db, (*note.kp_ids, note.kp_id), session_kps=kp_ids),
            source_session_id=source_session_id,
            subject=subject,
        )
        if written is not None:
            items.append(written)
    for number in resolved:
        item = db.get(MemoryItem, number)
        if item is not None and item.student_id == student_id and item.hidden_at is None:
            retire(db, item, why="这次看出来这一条已经好了，收起来了")
    return items


def add_from_summary(
    db: Session,
    *,
    student_id: int,
    session_id: int,
    summary: SessionSummary,
    kp_ids: Sequence[str] = (),
    subject: str = "",
) -> list[MemoryItem]:
    """把一份过了关的小结写进记忆：长期观察和有效讲法。

    这次会话学生什么都没留下（一道题没交、一句话没说），就什么都不记：那种时候硬写出来的
    “观察”说的只是这一次没人，不是这个学生。
    """
    if not _observed(db, session_id):
        return []
    items = add_notes(
        db,
        student_id=student_id,
        notes=summary.memory_notes,
        kp_ids=kp_ids,
        subject=subject,
        resolved=summary.resolved_memory_ids,
        source_session_id=session_id,
    )
    # 讲法灵不灵，得看这次有没有做出来的题，或者讲过之后他有没有接着往下说。都没有的，
    # “有效讲法”只是教练说过的话，不记。
    worked = summary.effective_explanations[:EXPLANATIONS_KEPT] if _engaged(db, session_id) else []
    for text in worked:
        items.append(
            add(
                db,
                student_id=student_id,
                kind=MemoryKind.EXPLANATION,
                text=text,
                kp_ids=kp_ids,
                source_session_id=session_id,
                subject=subject,
            )
        )
    return [item for item in items if item is not None]


def hangable(db: Session, wanted: Sequence[str], *, session_kps: Sequence[str]) -> list[str]:
    """一条观察该挂在哪几个知识点上：知识库里有的编号才挂，最多三个。

    知识库里一个知识点都没有（还没载入）的时候分不出真假，只认这次练的几个。
    """
    wanted = list(dict.fromkeys(kp_id for kp_id in wanted if kp_id))[:3]
    if db.scalar(select(KnowledgePoint.id).limit(1)) is None:
        return [kp_id for kp_id in wanted if kp_id in set(session_kps)]
    return [kp_id for kp_id in wanted if kb.get_kp(db, kp_id) is not None]


def _observed(db: Session, session_id: int) -> bool:
    """这次会话里学生留下过什么没有：交过一道批改过的题，或者说过一句话。"""
    graded = db.scalars(
        select(SessionItem.id).where(
            SessionItem.session_id == session_id, SessionItem.grading.is_not(None)
        )
    ).first()
    if graded is not None:
        return True
    said = db.scalars(
        select(SessionTurn.id).where(
            SessionTurn.session_id == session_id,
            SessionTurn.speaker == Speaker.STUDENT,
            SessionTurn.kind == TurnKind.MESSAGE,
        )
    ).first()
    return said is not None


# 写小结前给他看的“已经知道的”：关于学生整体的最多几条、和这次练的知识点有关的最多几条。
KNOWN_GENERAL = 6
KNOWN_TOPIC = 6


def known(
    db: Session, *, student_id: int, subject: str = "", kp_ids: Sequence[str] = ()
) -> tuple[str, tuple[int, ...]]:
    """记忆管理员写小结前该知道的：这个学生已经记下了什么。拼好一段话，直接接在会话记录后面。

    不给他看，每次练习都会把同一件事换个说法再记一遍。每条前面是它的编号（[#编号]），小结里
    说“和哪条是同一件事”“哪条已经好了”就指这些编号。第二个回来的就是带了哪几条。
    没有可带的回空串。
    """
    wanted = set(kp_ids)
    about = _about(db, student_id=student_id, subject=subject, limit=KNOWN_GENERAL)
    mine = [item for item in visible(db, student_id=student_id, subject=subject) if item.kp_ids]
    mine.sort(key=lambda item: (-len(wanted & set(item.kp_ids)), -item.id))
    # 关于他的按先来后到；和知识点有关的，跟这次练的关系最近的排前面。
    shown = [*reversed(about), *mine[:KNOWN_TOPIC]]
    lines = []
    for item in shown:
        scope = "、".join(kb.kp_name(db, kp_id) for kp_id in item.kp_ids) if item.kp_ids else ""
        lines.append(f"- [#{item.id}] {item.text}" + (f"（{scope}）" if scope else ""))
    if not lines:
        return "", ()
    head = (
        "\n### 你已经知道的关于这个学生的事\n"
        "每条前面的 [#编号] 是它的编号。意思一样的不要再写一遍：在 same_as 里填它的编号。\n"
        "这场看出来哪一条已经好了、不再是那样了，把它的编号填进 resolved_memory_ids。\n"
    )
    return head + "\n".join(lines), tuple(item.id for item in shown)


def _engaged(db: Session, session_id: int) -> bool:
    """这次会话看得出讲法起了作用没有：有做出来的题；或者教练给过提示、讲过之后，他接着开口了。"""
    items = db.scalars(
        select(SessionItem).where(
            SessionItem.session_id == session_id, SessionItem.grading.is_not(None)
        )
    ).all()
    if any(((item.grading or {}).get("result") or {}).get("final_correct") for item in items):
        return True
    practice = db.get(PracticeSession, session_id)
    # 解题辅导里讲解多半是在你一句我一句里给的：他问了，教练答了，也算讲过。
    talking = practice is not None and practice.mode == str(ItemSource.PHOTO)
    turns = db.scalars(
        select(SessionTurn).where(SessionTurn.session_id == session_id).order_by(SessionTurn.seq)
    ).all()
    explained = asked = False
    for turn in turns:
        kind = str(turn.kind)
        if turn.speaker == Speaker.COACH:
            if (
                kind == TurnKind.HINT
                or (turn.meta or {}).get("action") == "explain"
                or (talking and asked)
            ):
                explained = True
            asked = False
        elif turn.speaker == Speaker.STUDENT and kind == TurnKind.MESSAGE:
            if explained:
                return True
            asked = True
    return False


def visible(
    db: Session,
    *,
    student_id: int,
    kinds: Sequence[MemoryKind | str] | None = None,
    subject: str = "",
) -> list[MemoryItem]:
    """这个学生没收起来、也没到期的记忆，新的在前。说了 subject，就只要这一科的和不分科的。"""
    conditions = [
        MemoryItem.student_id == student_id,
        MemoryItem.hidden_at.is_(None),
        or_(MemoryItem.expires_at.is_(None), MemoryItem.expires_at > utcnow()),
    ]
    if kinds:
        conditions.append(MemoryItem.kind.in_(kinds))
    if subject:
        conditions.append(MemoryItem.subject.in_(["", subject]))
    return list(
        db.scalars(select(MemoryItem).where(*conditions).order_by(MemoryItem.id.desc())).all()
    )


HISTORY_MOST = 60


def history(db: Session, *, student_id: int, limit: int = HISTORY_MOST) -> list[MemoryItem]:
    """收起来的记忆，刚收的在前。家长在“教练对我的了解”里能看到为什么收的，能恢复。"""
    return list(
        db.scalars(
            select(MemoryItem)
            .where(MemoryItem.student_id == student_id, MemoryItem.hidden_at.is_not(None))
            .order_by(MemoryItem.hidden_at.desc(), MemoryItem.id.desc())
            .limit(limit)
        ).all()
    )


def subject_of(db: Session, item: MemoryItem) -> str:
    """一条记忆是哪一科的。以前记的没写学科：挂着知识点的就跟知识点走，没挂的是关于他这个人的。"""
    if item.subject or not item.kp_ids:
        return item.subject
    return subject_book.of_kp(db, item.kp_ids[0])


def expire(db: Session, *, now: datetime | None = None) -> int:
    """到期的短期备注收起来（写明“有效期到了”）。返回收了几条。"""
    now = now or utcnow()
    rows = db.scalars(
        select(MemoryItem).where(
            MemoryItem.hidden_at.is_(None),
            MemoryItem.expires_at.is_not(None),
            MemoryItem.expires_at <= now,
        )
    ).all()
    for item in rows:
        retire(db, item, why="写的有效期到了，不再带给教练")
    return len(rows)


def edit(
    db: Session,
    item: MemoryItem,
    *,
    text: str,
    subject: str | None = None,
    kind: str | None = None,
    kp_ids: Sequence[str] | None = None,
) -> MemoryItem:
    """家长改一条记忆的说法；也可以改它是哪一科的、是哪一类、挂在哪几个知识点上。"""
    if text.strip():
        item.text = text.strip()
    if subject is not None:
        item.subject = subject
    if kind is not None:
        item.kind = kind
    if kp_ids is not None:
        item.kp_ids = list(kp_ids)
        if not item.subject and kp_ids:
            item.subject = subject_book.of_kp(db, kp_ids[0])
    item.updated_at = utcnow()
    db.commit()
    db.refresh(item)
    return item


def hide(db: Session, item: MemoryItem) -> None:
    """家长觉得这条不对：收起来，不真删。"""
    retire(db, item, why="家长觉得这条不对，收起来了")


def restore(db: Session, item: MemoryItem) -> MemoryItem:
    """恢复一条收起来的：重新带给教练。"""
    item.hidden_at = None
    item.hidden_why = ""
    item.superseded_by = None
    if item.expires_at is not None and item.expires_at <= utcnow():
        # 到了期才收起来的：他要的是重新带给教练，有效期一并撤掉，不然恢复了也带不出去。
        item.expires_at = None
    db.commit()
    db.refresh(item)
    return item


def recall(
    db: Session,
    *,
    student_id: int,
    query: str,
    kp_ids: Sequence[str] = (),
    subject: str = "",
    limit: int = RELATED_LIMIT,
) -> list[MemoryItem]:
    """想起和眼下有关的记忆。

    挂着知识点的：当前练的正是它挂的知识点，或者文字和眼下这道题对得上。
    没挂知识点的有效讲法、课外兴趣：只有文字和眼下这道题对得上四分之一以上才想起来。
    它们多半是针对某一道具体题的，平时不带着。关于学生整体的那些每轮都在学习卡开头，不在这里挑。
    """
    wanted = set(kp_ids)
    scored: list[tuple[float, int, MemoryItem]] = []
    for item in visible(db, student_id=student_id, subject=subject):
        overlap = len(wanted & set(item.kp_ids))
        if not item.kp_ids and item.kind not in LOOSE_KINDS:
            continue
        text_score = covering(item.text, query)
        if not overlap and text_score < LEAST_RELATED:
            continue
        score = text_score + KP_BONUS * overlap
        scored.append((-score, -item.id, item))
    return [item for _, _, item in sorted(scored, key=lambda entry: entry[:2])][:limit]


def learning_card(
    db: Session,
    *,
    student_id: int,
    kp_names: Mapping[str, str] | None = None,
    question: str = "",
    subject: str = "",
    skip_item: int = 0,
) -> str:
    """教练每轮看到的学习卡。

    关于这个学生的了解（家长说的、长期结论、观察）、他平时怎么做题、这一科的大致情况、
    这个知识点练得怎么样、他带这个知识点的题来问过没有、要先会的里面哪些还不稳、最近几次、
    上一次留下的话、和这次有关的记忆。
    卡片上的数字全部来自学生模型，是代码算的。
    skip_item 是手上正在问的那道题：算“他以前带这个知识点的题来问过”时不算它。
    """
    names = dict(kp_names or {})
    pack = load_subject_pack(subject) if subject else None
    lines = ["## 学习卡"]
    lines.append("### 关于这个学生")
    about = _about(db, student_id=student_id, subject=subject, limit=GENERAL_LIMIT)
    lines += [f"- {item.text}" for item in about] or ["- 还了解得不多，这次多听听他怎么说。"]

    lines.append("### 他平时怎么做题")
    solved = student_model.solved_items(db, student_id=student_id, subject=subject)
    lines += habit_lines(student_model.habits_of(solved))

    if names:
        strong, weak = student_model.strong_and_weak(
            db, student_id=student_id, subject=subject, skip=list(names)
        )
        parts = []
        if strong:
            parts.append(f"已经练稳的有{'、'.join(strong)}")
        if weak:
            parts.append(f"还不稳的有{'、'.join(weak)}")
        if parts:
            lines += ["### 这一科的大致情况", f"- {'；'.join(parts)}。"]

        lines.append("### 这个知识点的练习情况")
        for kp_id, name in names.items():
            lines += _kp_lines(db, student_id=student_id, kp_id=kp_id, name=name, pack=pack)
        lines += _asked_lines(
            db, student_id=student_id, names=names, pack=pack, subject=subject, skip=skip_item
        )
        wondered = curiosity.asked(
            db, student_id, subject=subject, kp_ids=list(names), fresh_only=False
        )
        if wondered:
            lines.append("### 他在课外探索里问过的")
            lines += [
                f"- {names[entry.kp_id]}：他问过“{entry.question}”。想得起来就接着那件事说。"
                for entry in wondered
            ]
        shaky = student_model.shaky_prerequisites(db, student_id=student_id, kp_ids=list(names))
        if shaky:
            lines.append("### 要先会的里面还不稳的")
            lines.append(_shaky_line(shaky))

    recent = student_model.recent_sessions(db, student_id=student_id, subject=subject)
    lines.append("### 最近几次")
    lines += [f"- {line}" for line in map(_recent_line, recent)] or ["- 这是这一科的头一回。"]
    left = next((row for row in recent if row.mood or row.suggestion), None)
    if left is not None:
        lines.append("### 上一次留下的话")
        if left.mood:
            lines.append(f"- 那次记下的状态：{left.mood}")
        if left.suggestion:
            lines.append(f"- 那次留给下次的建议：{left.suggestion}")

    related = recall(
        db,
        student_id=student_id,
        query=" ".join([*names.values(), question]),
        kp_ids=list(names),
        subject=subject,
    )
    if related:
        lines.append("### 和这次练习有关的记忆")
        # 还作数的排前面；已经被后来的表现盖过的（这个知识点练稳了）排在后面，并写明是早期记录。
        for item, note in sorted(
            (
                (_item, _outgrown(db, student_id=student_id, item=_item, names=names))
                for _item in related
            ),
            key=lambda row: bool(row[1]),
        ):
            lines.append(f"- {_label(item, names)}{note}")
    return "\n".join(lines)


def flavour(db: Session, *, student_id: int, subject: str = "", kp_ids: Sequence[str] = ()) -> str:
    """出题员挑情境时可以贴着的东西：他喜欢什么、希望怎么学。最多一两条，只管题目的情境，
    不管考什么、出多难。

    课外探索记下的兴趣也算：它挂着探索时涉及的知识点，以前因此被整个排除在外。跟这次练的
    知识点对得上的排前面，其余新的在前。
    """
    wanted = set(kp_ids)
    rows = visible(
        db,
        student_id=student_id,
        kinds=[MemoryKind.INTEREST, MemoryKind.PREFERENCE],
        subject=subject,
    )
    rows.sort(key=lambda item: (not wanted & set(item.kp_ids), -item.id))
    return "；".join(item.text for item in rows[:FLAVOUR_MOST])


def schedule_notes(db: Session, *, student_id: int) -> str:
    """商量计划、排计划时该知道的事：家长写的作息、注意力、近况（事实和喜好），新的在前。"""
    rows = [
        item
        for item in visible(
            db, student_id=student_id, kinds=[MemoryKind.FACT, MemoryKind.PREFERENCE]
        )
        if not item.kp_ids
    ][:SCHEDULE_MOST]
    return "\n".join(f"- {item.text}" for item in rows)


def overcome(
    db: Session, *, student_id: int, kp_ids: Sequence[str], why: str, save: bool = True
) -> list[MemoryItem]:
    """这个知识点上旧的观察（多半是“在这里卡住”那一类的）收起来：错题复习连过五轮，看样子已经好了。

    只动挂着这几个知识点的观察；讲法、家长说的不动。收起来的写明原因，家长觉得收错了能恢复。
    """
    wanted = set(kp_ids)
    gone = []
    for item in visible(db, student_id=student_id, kinds=[MemoryKind.OBSERVATION]):
        if item.kp_ids and wanted & set(item.kp_ids):
            retire(db, item, why=why, save=save)
            gone.append(item)
    return gone


def describe(name: str, row: StudentKpState | None) -> str:
    """一个知识点练得怎么样，一句话。"""
    if row is None or row.attempts == 0:
        return f"{name}：第一次练"
    line = f"{name}：练过 {row.attempts} 次，做对 {row.correct} 次，现在练第 {row.tier} 档"
    if row.streak >= 2:
        line += f"，最近连着做对 {row.streak} 次"
    return line


def _about(db: Session, *, student_id: int, subject: str, limit: int) -> list[MemoryItem]:
    """关于学生整体的记忆，最多 limit 条：家长说的在前，长期结论其次，单次的观察在后，课外
    探索记下的兴趣排在最后、只带最新的几条。有效讲法不进来：那是针对某一道题怎么讲的。
    同一类里新的在前。"""
    loose = [
        item for item in visible(db, student_id=student_id, subject=subject) if not item.kp_ids
    ]
    notes = sorted(
        (item for item in loose if item.kind in ABOUT_KINDS),
        key=lambda item: (RANK.get(item.kind, 2), -item.id),
    )
    interests = [item for item in loose if item.kind == MemoryKind.INTEREST][:ABOUT_INTERESTS]
    # 兴趣排在最后：先给它留出位置，挤掉的是排在最后的那几条观察，不是兴趣。
    return [*notes[: max(limit - len(interests), 0)], *interests]


def _outgrown(db: Session, *, student_id: int, item: MemoryItem, names: Mapping[str, str]) -> str:
    """这条记录是不是已经被后来的表现盖过了：它挂的知识点里有一个，现在练到了一定的档位、最近又连着
    做对了那么多次，而这条记录比那一串连对还早。是的话返回一句说明，不然是空串。"""
    if item.kind != MemoryKind.OBSERVATION or item.created_at is None:
        return ""
    tier_at, streak_at = OVERCOME_AT
    for kp_id in item.kp_ids:
        if kp_id not in names:
            continue
        story = student_model.kp_history(db, student_id=student_id, kp_id=kp_id, tries=streak_at)
        row = story.row
        if (
            row is None
            or row.tier < tier_at
            or row.streak < streak_at
            or len(story.recent) < streak_at
        ):
            continue
        since = story.recent[streak_at - 1].day  # 这一串连对里最早的那次
        if since and dates.local_day(item.created_at).isoformat() < since:
            return (
                f"（早期记录：{names[kp_id]}最近连着做对 {row.streak} 次，"
                f"已经练到第 {row.tier} 档）"
            )
    return ""


def habit_lines(counts: Mapping[str, int]) -> list[str]:
    """学习卡上“他平时怎么做题”：先摆数字，再说一句看得出来的做法。题太少就只说还看不出来。"""
    total = counts["count"]
    if total < student_model.HABBIT_LEAST:
        return [f"- 练过的题还少（{total} 道），怎么做题还看不出来。"]
    lines = [
        f"- 最近 {total} 道题里，{counts['clean']} 道独立做对，"
        f"{counts['helped']} 道点了提示才做对，{counts['viewed']} 道看过解答，"
        f"{counts['wrong']} 道最后没做出来。"
    ]
    wrong, silent = counts["wrong"], counts["silent"]
    if wrong * 2 >= total and silent * 2 >= wrong:
        lines.append("- 没做出来的题他多半不点提示也不说：见他停住了，主动问一句卡在哪。")
    elif counts["viewed"] * 3 >= total:
        lines.append("- 卡住了他常会直接看解答：他一停住就先递一句提示，别等他去点。")
    elif counts["helped"] * 3 >= total:
        lines.append("- 点了提示多半能自己做出来：他卡住时给一级提示就够，别替他往下做。")
    elif counts["clean"] * 4 >= total * 3:
        lines.append("- 多数题他自己做得出来：放手让他做，做对了一句带过。")
    return lines


def _kp_lines(db: Session, *, student_id: int, kp_id: str, name: str, pack) -> list[str]:
    """学习卡上“这个知识点的练习情况”：练过几次、从第几档练起、最近几次的对错、最常出的错。"""
    story = student_model.kp_history(db, student_id=student_id, kp_id=kp_id)
    line = describe(name, story.row)
    # 记过档位变化、可还没有状态行的情况是有的：先确认有行，再比档位。
    moved = story.row is not None and story.started is not None and story.started != story.row.tier
    if story.row is not None and story.row.attempts and moved:
        line += f"，从第 {story.started} 档练起"
    lines = [f"- {line}"]
    if story.recent:
        results = "、".join(_outcome(item) for item in reversed(story.recent))
        lines.append(f"- 最近 {len(story.recent)} 次：{results}")
    if story.errors:
        shown = "、".join(
            f"{pack.error_type_name(kind) if pack else kind} {count} 次"
            for kind, count in story.errors[: student_model.ERROR_TYPES_SHOWN]
        )
        lines.append(f"- 没做对的题里，错得最多的是：{shown}")
    return lines


def _asked_lines(
    db: Session,
    *,
    student_id: int,
    names: Mapping[str, str],
    pack,
    subject: str,
    skip: int,
) -> list[str]:
    """学习卡上“他带这个知识点的题来问过”：最近几回各是怎么收场的，还有这个知识点上管用的讲法。

    带着同一个知识点的题来回问、都还没能自己做出来的，提醒教练换个讲法。没有问过的不出这一段。
    """
    asked = {
        kp_id: student_model.asked_items(db, student_id=student_id, kp_id=kp_id, skip=skip)
        for kp_id in names
    }
    if not any(asked.values()):
        return []
    worked = [
        item
        for item in visible(
            db, student_id=student_id, kinds=[MemoryKind.EXPLANATION], subject=subject
        )
        if item.kp_ids
    ]
    lines = ["### 他带这个知识点的题来问过"]
    for kp_id, rows in asked.items():
        if not rows:
            continue
        lines.append("- " + _asked_line(rows, pack, names[kp_id] if len(names) > 1 else ""))
        for item in [item for item in worked if kp_id in item.kp_ids][:EXPLANATIONS_SHOWN]:
            lines.append(f"- 这个知识点上管用的讲法：{item.text}")
    if any(len(rows) >= 2 and not any(row.clean for row in rows) for rows in asked.values()):
        lines.append(
            "- 这个知识点他来回问过，都还没能自己做出来：这次讲慢一点，"
            "讲完请他合上解答，自己把关键一步写一遍。"
        )
    return lines


def _asked_line(rows: Sequence[student_model.Asked], pack, scope: str) -> str:
    history = "；".join(
        f"{day_words(row.day)}问过一道，{_asked_outcome(row, pack)}" for row in reversed(rows)
    )
    return (
        f"{scope}：最近问过 {len(rows)} 回：{history}。"
        if scope
        else f"最近问过 {len(rows)} 回：{history}。"
    )


def _asked_outcome(row: student_model.Asked, pack) -> str:
    """他带来问过的一道题是怎么收场的。"""
    if row.clean:
        return "自己想出来了"
    if row.correct:
        return "看了解答才做出来" if row.viewed_solution else f"点了 {row.hint_level} 级提示做出来"
    wrong = (
        f"，错在{pack.error_type_name(row.error_type) if pack else row.error_type}"
        + (f"，第 {row.first_error_step} 步" if row.first_error_step else "")
        if row.graded and row.error_type
        else ""
    )
    if row.viewed_solution:
        return f"没做出来{wrong}，最后看了解答"
    return f"没做出来{wrong}" if row.graded else f"没交作答，点了 {row.hint_level} 级提示"


def day_words(day: str) -> str:
    found: date = dates.parse(day)
    return f"{found.month} 月 {found.day} 日"


def _outcome(item: student_model.Solved) -> str:
    """最近一次是怎么收场的。"""
    if item.clean:
        return "独立做对"
    if item.viewed_solution:
        return "看了解答"
    if item.correct:
        return "点了提示做对"
    if item.attempts > 1:
        return "改了一遍也没做对"
    return "没做出来"


def _shaky_line(rows: Sequence[tuple[str, StudentKpState]]) -> str:
    listed = "；".join(
        f"「{name}」最近一次没做出来（练过 {row.attempts} 次，做对 {row.correct} 次）"
        for name, row in rows
    )
    return f"- {listed}。他卡住时，可以先回到这些里最近学的一个往回带。"


def _recent_line(row: student_model.Recent) -> str:
    what = "、".join(f"「{name}」" for name in row.practised[:2]) + (
        "等" if len(row.practised) > 2 else ""
    )
    tally = f"{row.items} 题做对 {row.solved} 题"
    line = f"{day_words(row.day)}：{what + '，' if what else ''}{tally}"
    if row.moves:
        line += "；" + "，".join(row.moves)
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
