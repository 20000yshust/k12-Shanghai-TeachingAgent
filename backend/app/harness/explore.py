"""课外探索：孩子带着一个好奇的问题来聊。

没有题目，不练掌握度；算每日时长。流程：提问 → 标注员给话题挂知识点 → 推荐员从拓展库挑材料 →
教练带着聊 → 验题员核对教练说到的事实，核对过才放出来 → 聊完由记忆管理员记下他对什么着迷。
"""

from __future__ import annotations

import re
from copy import deepcopy

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dates
from app.agents.roles import explore_note_request, fact_check_request, topic_tag_request
from app.agents.schemas import CoachTurn, ExploreNote, FactCheck, TopicTag
from app.db.models import (
    ExploreTopic,
    ExtensionItem,
    MemoryKind,
    PracticeSession,
    SessionStatus,
    Speaker,
    Student,
    TurnKind,
)
from app.harness import coach, extensions, guards, memory, planning, recommend
from app.harness.invoke import Change, Fallback, invoke
from app.harness.runtime import Runtime
from app.harness.store import add_turn, finish_step, list_turns, step_outputs
from app.harness.text import similarity
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack, stage_for_grade

MODE = "explore"
OPEN_STEPS = ("tag", "pick", "greet")
WRAP_UP_STEPS = ("note", "finish")
PLAN_PENDING_NOTE = "今天的计划还有 {left} 件没做完。想先聊这个也行，聊完记得回去做。"
UNCERTAIN = "（这一点待核实）"
WHOLE_UNSURE = "（这一段里的说法还没有核实过，先别急着记。）"
WRONG_NOTE = "刚才有一句我说得不对，先划掉了。这一点我们回头查一查资料再定。"
ALL_WRONG = "这个我一时说不准，别急着记。咱们一起动手算一算，或者查一查资料再说。"
CLOSED_NOTE = "今天就聊到这里。还想接着弄明白的，下次再来。"
MAX_CLAIMS = 8

# 一句和一句之间：句号、感叹号、问号、换行。
_SENTENCE = re.compile(r"[^。！？!?\n]+[。！？!?]?")
_LINK = re.compile(r"https?://\S+|www\.\S+")
# 教练没把事实列进 claims 时，代码看这几样：年份、世纪、什么家、发明发现提出。
_FACT_CUE = re.compile(
    r"\d{3,4}\s*年|[一二三四五六七八九十]+世纪|数学家|物理学家|化学家|天文学家|科学家|哲学家"
    r"|发明|发现了|证明了|提出了|创立|出生|去世|公元前|公元"
)
_DECOR = re.compile(r"[\s，。、；：！？“”‘’（）()《》,.;:!?\"'$\\{}]+")


def topic_of(db: Session, practice: PracticeSession) -> ExploreTopic | None:
    return db.scalars(select(ExploreTopic).where(ExploreTopic.session_id == practice.id)).first()


def open_topic(db: Session, practice: PracticeSession, text: str) -> ExploreTopic:
    """开始探索时记下他问了什么。今天的计划还没做完的，先提醒一句；他坚持聊，就记一笔。"""
    student = db.get(Student, practice.student_id)
    pending = False
    plan = planning.plan_of(db, practice.student_id, dates.today())
    if plan is not None and student is not None:
        entries = planning.day_view(db, student, plan)["entries"]
        left = sum(1 for entry in entries if not entry.get("unplanned") and not entry.get("done"))
        if left > 0:
            pending = True
            add_turn(
                db,
                practice,
                speaker=Speaker.SYSTEM,
                kind=TurnKind.NOTE,
                text=PLAN_PENDING_NOTE.format(left=left),
            )
    topic = ExploreTopic(
        student_id=practice.student_id,
        session_id=practice.id,
        subject=practice.subject,
        question=text,
        plan_pending=pending,
        kp_ids=[],
        picks=[],
    )
    db.add(topic)
    db.flush()
    return topic


async def _tag(
    runtime: Runtime, db: Session, practice: PracticeSession, student: Student, question: str
) -> list[str]:
    """标注员给这个话题挂知识点。只认清单里有的，最多 3 个；清单里没有的就空着。"""
    pack = load_subject_pack(practice.subject)
    kps = kb.catalogue_upto(db, student.grade, subject=practice.subject)
    outcome = await invoke(
        runtime.provider,
        topic_tag_request(pack, question=question, knowledge_points=kps),
        student_id=practice.student_id,
        session_id=practice.id,
        log=runtime.log,
        fallback=Fallback(
            TopicTag(kp_ids=[], confidence=0), "标注员没回上来，这个话题先不挂知识点"
        ),
        sleep=runtime.sleep,
    )
    known = {kp_id for kp_id, _ in kps}
    kept = [kp_id for kp_id in dict.fromkeys(outcome.value.kp_ids) if kp_id in known][:3]
    changes = (
        []
        if kept == outcome.value.kp_ids
        else [Change("topic_kps", "标注员挂的知识点有清单里没有的或者多了，去掉了")]
    )
    return outcome.finalise(
        TopicTag(kp_ids=kept, confidence=outcome.value.confidence), changes
    ).kp_ids


def brief(db: Session, student: Student, topic: ExploreTopic, *, first: bool) -> str:
    """教练在探索里看到的局面：他想知道什么、挂了哪些知识点、这个学段和学科怎么带、有哪些材料可以提。"""
    pack = load_subject_pack(topic.subject)
    stage = stage_for_grade(student.grade)
    names = "、".join(kb.kp_name(db, kp_id) for kp_id in topic.kp_ids) or "没挂上知识点"
    lines = [
        coach.EXPLORING,
        f"### 他想知道什么\n{topic.question}",
        f"### 这个话题挂着的知识点\n{names}",
        "### 怎么带\n"
        + " ".join(part for part in (pack.explore.playstyle, stage.explore_style) if part),
    ]
    picks = [pick for pick in topic.picks or [] if extensions.allowed(db, pick["url"])]
    if picks:
        lines.append(
            "### 可以提一句的材料（想不想看由他定；页面上已经摆给他了，不要写链接）\n"
            + "\n".join(
                f"- 《{pick['title']}》：{pick['reason']}"
                + (f"（授权：{pick['license_tag']}）" if pick["license_tag"] else "")
                for pick in picks
            )
        )
    else:
        lines.append(
            "### 可以提一句的材料\n拓展库里暂时没有和这个话题对得上的材料。"
            "他问起就直说库里暂时没有，不要编链接。"
        )
    if topic.plan_pending:
        lines.append(
            "### 提醒\n今天的计划还没做完，系统已经提醒过他了。他愿意先聊就聊，不要反复催。"
        )
    if first:
        lines.append(coach.EXPLORE_START)
    return "\n".join(lines)


def _squash(text: str) -> str:
    return _DECOR.sub("", text)


def _holds(sentence: str, claim: str) -> bool:
    """验题员核对的那一句说的是不是这句话里的：去掉空白标点后比，换了个说法的看像不像。"""
    mine, theirs = _squash(sentence), _squash(claim)
    return bool(theirs) and (theirs in mine or similarity(mine, theirs) >= 0.35)


def _mark(sentence: str) -> str:
    if _DECOR.sub("", sentence).endswith(_DECOR.sub("", UNCERTAIN)):
        return sentence
    tail = sentence[-1] if sentence[-1:] in "。！？!?" else ""
    return sentence.rstrip("。！？!?") + UNCERTAIN + tail


def apply_facts(
    turn: CoachTurn, checked: FactCheck, *, whole: bool = False, outside: tuple[str, ...] = ()
) -> tuple[CoachTurn, list[Change]]:
    """按验题员的判断改教练的话：错的那句不放出来，拿不准的标上“待核实”，白名单外的链接不放出来。

    whole 是代码自己看出这段话像在说事实、整段交给验题员核对的情形。
    """
    changes: list[Change] = []
    for link in outside:
        changes.append(
            Change("link_outside", f"“{link[:40]}”不在家长的白名单里，带着它的话没有放出来")
        )
    reply = turn.reply
    verdict = checked.checks[0].verdict if whole and checked.checks else ""
    if whole and verdict == "wrong":
        changes.append(Change("fact_wrong", "这一段话经验题员核对是错的，整段没有放出来"))
        return turn.model_copy(update={"reply": WRONG_NOTE}), changes
    if whole and verdict == "unsure":
        changes.append(Change("fact_unsure", "这一段话验题员拿不准，标上了“待核实”"))
        return turn.model_copy(update={"reply": reply.rstrip() + WHOLE_UNSURE}), changes

    pieces: list[str] = []
    previous = 0
    wrong_left = sum(1 for row in checked.checks if row.verdict == "wrong")
    for match in _SENTENCE.finditer(reply):
        sentence = match[0]
        if any(link in sentence for link in outside):
            previous = match.end()
            continue
        rows = [row for row in checked.checks if _holds(sentence, row.claim)]
        if any(row.verdict == "wrong" for row in rows):
            wrong_left -= 1
            changes.append(
                Change("fact_wrong", f"“{sentence.strip()[:30]}”经验题员核对是错的，这句没有放出来")
            )
        else:
            if any(row.verdict == "unsure" for row in rows):
                changes.append(
                    Change("fact_unsure", f"“{sentence.strip()[:30]}”验题员拿不准，标上了“待核实”")
                )
                sentence = _mark(sentence)
            pieces.append(reply[previous : match.start()] + sentence)
        previous = match.end()
    pieces.append(reply[previous:])
    body = "".join(pieces)
    if wrong_left > 0:
        # 说错了，却对不上是哪一句（模型换了个说法）：整段不放出来，宁可少说。
        changes.append(Change("fact_wrong", "有说错的地方，但对不上是哪一句；这一轮的话没有放出来"))
        body = WRONG_NOTE
    elif checked.checks and not body.strip():
        changes.append(Change("facts_all_gone", "这一轮的话全划掉了"))
        body = ALL_WRONG
    return turn.model_copy(update={"reply": body}), changes


async def check_facts(
    runtime: Runtime, db: Session, practice: PracticeSession, topic: ExploreTopic, turn: CoachTurn
) -> tuple[CoachTurn, list[Change]]:
    """教练这一轮说到的事实先给验题员看。没有要核对的，就只看看链接。"""
    claims = [" ".join(claim.split()) for claim in turn.claims if claim.strip()][:MAX_CLAIMS]
    whole = False
    if not claims and _FACT_CUE.search(turn.reply):
        claims, whole = [turn.reply.strip()], True
    outside = tuple(
        sorted({link for link in _LINK.findall(turn.reply) if not extensions.allowed(db, link)})
    )
    if not claims and not outside:
        return turn, []
    checked = FactCheck()
    if claims:
        outcome = await invoke(
            runtime.provider,
            fact_check_request(
                load_subject_pack(practice.subject),
                topic=topic.question,
                reply=turn.reply,
                claims=claims,
            ),
            student_id=practice.student_id,
            session_id=practice.id,
            log=runtime.log,
            fallback=Fallback(
                FactCheck(checks=[]), "验题员没回上来；这一轮说到的事实都按拿不准处理"
            ),
            sleep=runtime.sleep,
        )
        # 验题员没回上来：check_facts 把每一句都按“拿不准”记，正好。（兜底的结果 finalise 不肯改，
        # 所以改话用 checked，不用它返回的那个。）
        checked, changes = guards.check_facts(outcome.value, claims=claims)
        if not outcome.used_fallback:
            outcome.finalise(checked, changes)
        return apply_facts(turn, checked, whole=whole, outside=outside)
    return apply_facts(turn, checked, whole=whole, outside=outside)


async def reply(runtime: Runtime, db: Session, practice: PracticeSession, *, first: bool = False):
    """教练在探索里说一轮：没有题目，局面是探索的说明；说完先核对事实，再记进对话。"""
    student = db.get(Student, practice.student_id)
    topic = topic_of(db, practice)
    if student is None or topic is None:
        raise extensions.ExtensionError("这次探索的话题找不到了")
    return await coach.turn(
        runtime,
        db,
        practice,
        item=None,
        coaching=coach.CoachInput(default_next="explore"),
        brief=brief(db, student, topic, first=first),
        exploring=True,
        polish=lambda turn: check_facts(runtime, db, practice, topic, turn),
    )


async def open_explore(runtime: Runtime, db: Session, practice: PracticeSession, run):
    """开始一次探索：给话题挂知识点、挑材料，把他的问题记进对话，请教练说第一句。"""
    done = step_outputs(db, run)
    student = db.get(Student, practice.student_id)
    topic = topic_of(db, practice)
    if student is None or topic is None:
        return None
    if "tag" not in done:
        kp_ids = await _tag(runtime, db, practice, student, topic.question)
        finish_step(db, run, "tag", {"kp_ids": kp_ids})
        done["tag"] = {"kp_ids": kp_ids}
    topic.kp_ids = list(done["tag"]["kp_ids"])
    db.commit()
    if "pick" not in done:
        picks = await recommend.for_topic(runtime, db, student=student, topic=topic)
        finish_step(db, run, "pick", {"picks": picks})
        done["pick"] = {"picks": picks}
    # 存在库里的那一份不能就地改：整份换掉才记得住。
    topic.picks = deepcopy(done["pick"]["picks"])
    db.commit()
    if not any(
        turn.speaker == Speaker.STUDENT and turn.text == topic.question
        for turn in list_turns(db, practice)
    ):
        add_turn(db, practice, speaker=Speaker.STUDENT, kind=TurnKind.MESSAGE, text=topic.question)
    return await reply(runtime, db, practice, first=True)


async def wrap_up(runtime: Runtime, db: Session, practice: PracticeSession, run) -> None:
    """探索聊完：记忆管理员记下聊了什么、他对什么着迷；掌握度一个数都不动。"""
    done = step_outputs(db, run)
    student = db.get(Student, practice.student_id)
    topic = topic_of(db, practice)
    pack = load_subject_pack(practice.subject)
    if "note" not in done:
        coach_name = student.coach_name if student else "教练"
        who = {Speaker.STUDENT: "学生", Speaker.COACH: coach_name}
        transcript = "\n".join(
            f"{who[turn.speaker]}：{turn.text}"
            for turn in list_turns(db, practice)
            if turn.kind == TurnKind.MESSAGE and turn.speaker in who
        )
        outcome = await invoke(
            runtime.provider,
            explore_note_request(
                pack,
                question=topic.question if topic else practice.title,
                transcript=transcript[:8000],
            ),
            student_id=practice.student_id,
            session_id=practice.id,
            log=runtime.log,
            fallback=Fallback(
                ExploreNote(summary="", interests=[]), "记忆管理员没回上来，这次不记兴趣"
            ),
            sleep=runtime.sleep,
        )
        checked, changes = guards.check_explore_note(outcome.value)
        note = outcome.finalise(checked, changes)
        for text in note.interests:
            memory.add(
                db,
                student_id=practice.student_id,
                kind=MemoryKind.INTEREST,
                text=text,
                kp_ids=list(topic.kp_ids) if topic else [],
                source_session_id=practice.id,
            )
        if topic is not None:
            topic.summary = note.summary
        finish_step(db, run, "note", note.model_dump())
        done["note"] = note.model_dump()
    if "finish" not in done:
        practice.status = SessionStatus.ENDED
        practice.ended_at = utcnow()
        practice.end_reason = run.context.get("reason", "student")
        practice.elapsed_seconds = int((practice.ended_at - practice.created_at).total_seconds())
        practice.waiting_for = ""
        picks = list(topic.picks or []) if topic else []
        if topic is not None:
            topic.seconds = practice.elapsed_seconds
        practice.summary = {
            "what_practised": [f"探索：{practice.title}"],
            "errors": [],
            "effective_explanations": [],
            "student_mood": "",
            "next_suggestion": "",
            "memory_notes": [],
            "moves": [],
            "stats": {
                "items": 0,
                "solved": 0,
                "explore": {
                    "summary": done["note"]["summary"],
                    "interests": len(done["note"]["interests"]),
                    "picks": len(picks),
                    "opened": sum(1 for pick in picks if pick.get("opened")),
                },
            },
        }
        db.commit()
        add_turn(db, practice, speaker=Speaker.SYSTEM, kind=TurnKind.NOTE, text=CLOSED_NOTE)
        planning.settle_session(db, practice)
        finish_step(db, run, "finish", {"ended": True})


def view(db: Session, practice: PracticeSession) -> dict | None:
    """页面上看到的探索：他问了什么、挂了哪些知识点、可以看的材料。"""
    topic = topic_of(db, practice)
    if topic is None:
        return None
    return {
        # 话题的编号：页面上点开一条材料时要带着它。
        "id": topic.id,
        "question": topic.question,
        "kp_ids": topic.kp_ids,
        "kp_names": [kb.kp_name(db, kp_id) for kp_id in topic.kp_ids],
        "plan_pending": topic.plan_pending,
        "summary": topic.summary,
        "picks": [pick for pick in topic.picks or [] if extensions.allowed(db, pick["url"])],
    }


def open_pick(db: Session, topic_id: int, index: int) -> str:
    """孩子点开一条材料：记一笔，给出链接。链接不在白名单里的给不出去。"""
    topic = db.get(ExploreTopic, topic_id)
    if topic is None:
        raise extensions.ExtensionError("没有这个话题")
    picks = [pick for pick in topic.picks or [] if extensions.allowed(db, pick["url"])]
    if not 0 <= index < len(picks):
        raise extensions.ExtensionError("没有这一条材料")
    chosen = picks[index]
    fresh = deepcopy(topic.picks or [])
    for pick in fresh:
        if pick.get("id") == chosen["id"]:
            pick["opened"] = True
    topic.picks = fresh
    library = db.get(ExtensionItem, chosen["id"])
    if library is not None:
        library.times_opened += 1
    db.commit()
    return chosen["url"]


def topics(db: Session, student_id: int) -> list[dict]:
    """这个孩子探索过的话题，新的在前。挂在知识地图上，看得出从课内延伸到了哪里。"""
    rows = db.scalars(
        select(ExploreTopic)
        .where(ExploreTopic.student_id == student_id)
        .order_by(ExploreTopic.id.desc())
    ).all()
    return [
        {
            "id": row.id,
            "session_id": row.session_id,
            "subject": row.subject,
            "question": row.question,
            "kp_ids": row.kp_ids,
            "kp_names": [kb.kp_name(db, kp_id) for kp_id in row.kp_ids],
            "summary": row.summary,
            "seconds": row.seconds,
            "plan_pending": row.plan_pending,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]
