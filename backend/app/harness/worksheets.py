# 作者: Niles Yang，商用必究
"""家长出题：针对孩子的薄弱点出一张练习卷，打印出来在纸上做，导出成 PDF。

薄弱点从记录里来，不问模型：成长路线上“上次没做出来”“在练”的和学过还没练过的，
起点、考后报告点名不稳、不会的，错题本里还开着的题。
每一道题走的都是练习里那条路：题库里先找他没见过的，没有就请出题员出、验题员独立解，对上了才进卷子。
所以出一套卷子要几分钟：后台出，页面上看进度，关掉应用再打开能接着出。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Diagnosis,
    Paper,
    Question,
    SessionItem,
    Student,
    Worksheet,
    WorksheetItem,
)
from app.harness import bank, combos, mistakes, pipelines, progress, qtypes, student_model
from app.harness import subjects as subject_book
from app.harness.invoke import Runtime
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack
from app.schemas import iso_z

DRAFTING, READY, INTERRUPTED = "drafting", "ready", "interrupted"
PENDING, OK, FAILED = "pending", "ok", "failed"
NOW, UP = "now", "up"
# 同时出几道。这里只管把一张卷子上的题都排上：同时真的发几路由接口那头限着，超出的在应用里排队
# （见 Settings.max_concurrency 和 app/llm/dialects.py，智谱按 5 路、DeepSeek 按 24 路）。
# 每道只出一份，并发不额外花 token。
# 等模型的那一段谁也不占数据库连接（见 Maker._one）：多张卷子一起出，连接池也够别的请求用。
PARALLEL = 32
ROUNDS = 2  # 打回两回就跳过这一道，卷面上写明没出出来
HARD_ROUNDS = 3  # 模拟卷的压轴题（第 5 档）：难出对，多给一回
# 练习卷表里“档位怎么定的”那一栏记上它：这是一场模拟考试的卷子，
# 不在练习卷的列表里（见 harness/mocks.py）。
MOCK = "mock"
PER_KP_MOST = 3  # 每个知识点最多出几道
KPS_MOST = 15  # 一张卷子最多针对几个知识点
TITLE = "薄弱点练习卷：{names}"
TITLE_TYPES = "{subject}{stage}题型练习卷：{names}"
TITLE_MOST = 3  # 标题里最多写几个知识点，多了写“等 N 个”
ORIGIN = "家长出题"
# 路线上这几种状态算薄弱点，数字小的先练。
RANK = {"weak": 0, "working": 1, "gap": 2}
COMBO = "combo"  # 组合题的记号，记在题型那一栏；串的几个知识点用 + 连着记在 kp_id 里
COMBO_SIZES = (2, 3)  # 组合题几个知识点一组
COMBO_MOST = 6  # 一张卷子最多出几道组合题
COMBO_ROUNDS = 3  # 组合题最多出几回才放弃：要把几个知识点都串进去，比单题难出对，多给一回

log = logging.getLogger(__name__)


class SheetError(Exception):
    """这张练习卷开不了。话是给家长听的，界面直接显示。"""


# ---------- 薄弱点 ----------


def _paper_findings(db: Session, student: Student, subject: str) -> dict[str, str]:
    """最近一份卷子（起点、考后）诊断员下的结论：哪些知识点不稳、哪些不会。说稳了的不算。"""
    row = db.scalars(
        select(Diagnosis)
        .join(Paper, Paper.id == Diagnosis.paper_id)
        .where(Diagnosis.student_id == student.id, Paper.subject == subject)
        .order_by(Diagnosis.id.desc())
    ).first()
    return {
        item["kp_id"]: item["status"]
        for item in (row.findings if row else [])
        if item["status"] in ("shaky", "missing")
    }


def _reason(point: dict, judged: str | None, open_mistakes: int) -> str:
    said = []
    if judged in ("shaky", "missing"):
        said.append("卷子上不稳" if judged == "shaky" else "卷子上没做出来")
    if point["attempts"]:
        if point["status"] == "weak":
            said.append("练习里上次没做出来")
        elif point["status"] == "working":
            said.append(f"做过 {point['attempts']} 次，还没连着做对")
    elif not said:
        said.append("学过，还没练过")
    if open_mistakes:
        said.append(f"错题本里还有 {open_mistakes} 道")
    return "；".join(said)


def weak_points(db: Session, student: Student, subject: str) -> list[dict]:
    """这一科的薄弱点，最该先练的排在前面。只按记录说，不问模型。"""
    open_counts: dict[str, int] = {}
    for mistake in mistakes.open_of(db, student.id):
        for kp_id in mistake.kp_ids:
            point = kb.get_kp(db, kp_id)
            if point is not None and point.subject == subject:
                open_counts[kp_id] = open_counts.get(kp_id, 0) + 1
    judged = _paper_findings(db, student, subject)
    rows: list[dict] = []
    for chapter in progress.roadmap(db, student, subject=subject)["chapters"]:
        for point in chapter["points"]:
            counted = open_counts.get(point["id"], 0)
            if point["status"] not in RANK and point["id"] not in judged and not counted:
                continue
            # 卷子上点过名、错题本里还开着的，都算薄弱；路线上稳的只因为这两样才列进来。
            state = point["status"] if point["status"] in RANK else "weak"
            if point["id"] in judged and judged[point["id"]] != "mastered":
                state = "weak"
            rows.append(
                {
                    "kp_id": point["id"],
                    "name": point["name"],
                    "chapter": chapter["name"],
                    "status": state,
                    "status_word": progress.ROAD_WORDS.get(state, "薄弱"),
                    "mistakes": counted,
                    "attempts": point["attempts"],
                    "correct": point["correct"],
                    "tier": point["tier"],
                    "reason": _reason(point, judged.get(point["id"]), counted),
                }
            )
    # 以前年级的知识点，错题本里还开着的也该再练：它们不在本年级的路线上。
    listed = {row["kp_id"] for row in rows}
    for kp_id, counted in open_counts.items():
        if kp_id in listed:
            continue
        point = kb.get_kp(db, kp_id)
        if point is None:
            continue
        rows.append(
            {
                "kp_id": kp_id,
                "name": point.name,
                "chapter": point.chapter,
                "status": "weak",
                "status_word": progress.ROAD_WORDS["weak"],
                "mistakes": counted,
                "attempts": 0,
                "correct": 0,
                "tier": None,
                "reason": f"以前年级的，错题本里还有 {counted} 道",
            }
        )
    rows.sort(key=lambda row: (RANK[row["status"]], -row["mistakes"]))
    return rows


# ---------- 开一张 ----------


def plan_tier(db: Session, student: Student, kp_id: str, subject: str, mode: str) -> int:
    """这一题出第几档。now 是他现在练到的档，up 是高一档，别的就是直接说的第几档。

    练习卷不受“这个年级只要求到第几档”的限制：给学有余力的孩子出的，想出多难就出多难。
    """
    top = load_subject_pack(subject).top_tier
    if mode in (NOW, UP):
        now = student_model.tier_for(db, student_id=student.id, kp_id=kp_id, tier_cap=top)
        return min(now + 1, top) if mode == UP else now
    # 模拟卷的档位那一栏记的不是档位（见 harness/mocks.py）：没排到题的知识点按起步档说。
    return min(top, max(1, int(mode))) if mode.isdigit() else student_model.START_TIER


def _tier_modes(subject: str) -> list[str]:
    top = load_subject_pack(subject).top_tier
    return [NOW, UP, *(str(tier) for tier in range(1, top + 1))]


def title_of(names_: Sequence[str]) -> str:
    shown = list(names_)
    if len(shown) > TITLE_MOST:
        shown = [*shown[:TITLE_MOST], f"等 {len(shown)} 个"]
    return TITLE.format(names="、".join(shown))


def types_title(subject: str, stage: str, wanted: Sequence[tuple[qtypes.QType, int]]) -> str:
    """只勾了题型、没挑知识点的卷子叫什么。"""
    shown = [item.name for item, _ in wanted]
    if len(shown) > TITLE_MOST:
        shown = [*shown[:TITLE_MOST], f"等 {len(shown)} 种题型"]
    return TITLE_TYPES.format(
        subject=subject_book.name(subject), stage=stage, names="、".join(shown)
    )


def types_of(student: Student, subject: str) -> dict:
    """这一科、这个学段能勾的题型，照卷面上的先后排。预备班到初三是中考的题型，高一以上是高考的。"""
    stage = qtypes.stage_of(student.grade)
    return {"stage": stage, "types": [item.shown() for item in qtypes.types_of(subject, stage)]}


def _spec(code: str, subject: str, stage: str) -> qtypes.QType | None:
    """卷子上的一道题是照哪种题型出的。没勾题型的、或者孩子升了学段以后对不上号的，返回空。"""
    if not code:
        return None
    found = qtypes.get(code, subject, stage)
    if found is None:
        # 开卷的时候是初三，现在升高一了：题型还是那种题型，照另一个学段的目录找。
        other = qtypes.SENIOR if stage == qtypes.JUNIOR else qtypes.JUNIOR
        found = qtypes.get(code, subject, other)
    return found


def _plan(
    names: Sequence[str], per_kp: int, wanted: Sequence[tuple[qtypes.QType, int]]
) -> list[tuple[qtypes.QType | None, str]]:
    """卷子上的题怎么排：照卷面上的先后，同一种题型挨着，一种里的几道按先后。

    每一项是 (题型, 知识点)，知识点是名字。单题的知识点是它考的那一个；成套的题型（阅读、作文）
    是这一篇优先围绕的那一个，挑了几个就轮着来，没挑就是空的。一种题型都没勾，题型是空的。
    """
    singles = [item for item, _ in wanted if item.single]
    order = {item.code: at for at, (item, _) in enumerate(wanted)}
    rows: list[tuple[tuple[int, int, int, int], tuple[qtypes.QType | None, str]]] = []
    for at, (item, count) in enumerate(wanted):
        for serial in range(count if item.group else 0):
            focus = names[serial % len(names)] if names else ""
            rows.append(((at, 0, serial, 0), (item, focus)))
    # 勾的题型里一种单题都没有（只有阅读、作文这类整篇的），知识点就只当选材的范围，不单独出题。
    for round_ in range(per_kp if singles or not wanted else 0):
        for at, name in enumerate(names):
            item = qtypes.pick(singles, name, round_, at) if singles else None
            rows.append(
                (
                    (order.get(item.code if item is not None else "", len(wanted)), 1, round_, at),
                    (item, name),
                )
            )
    return [row[1] for row in sorted(rows, key=lambda row: row[0])]


def combo_groups(picked: Sequence[str], size: int, count: int) -> list[tuple[str, ...]]:
    """组合题怎么分组：把挑的知识点挨着串，一道比一道往后挪一个，挪到头再转回来。

    挑了 A、B、C、D，两个一组、出三道：A+B、B+C、C+D。每个知识点都进过组合题。
    """
    if not picked:
        return []
    return [
        tuple(picked[(start + at) % len(picked)] for at in range(size)) for start in range(count)
    ]


def _combo_of(item: WorksheetItem) -> list[str]:
    """这一道组合题串的是哪几个知识点。不是组合题，返回空。"""
    return item.kp_id.split("+") if item.qtype == COMBO and item.kp_id else []


def _plan_with_ids(
    picked: Sequence[str],
    names: Sequence[str],
    per_kp: int,
    wanted: Sequence[tuple[qtypes.QType, int]],
) -> list[tuple[qtypes.QType | None, str]]:
    """和 _plan 相同排序，但直接返回对应的 kp_id，避免同名知识点按名称反查错位。"""
    singles = [item for item, _ in wanted if item.single]
    order = {item.code: at for at, (item, _) in enumerate(wanted)}
    rows: list[tuple[tuple[int, int, int, int], tuple[qtypes.QType | None, str]]] = []
    for at, (item, count) in enumerate(wanted):
        for serial in range(count if item.group else 0):
            kp_id = picked[serial % len(picked)] if picked else ""
            rows.append(((at, 0, serial, 0), (item, kp_id)))
    for round_ in range(per_kp if singles or not wanted else 0):
        for at, (kp_id, name) in enumerate(zip(picked, names, strict=True)):
            item = qtypes.pick(singles, name, round_, at) if singles else None
            rows.append(
                (
                    (order.get(item.code if item is not None else "", len(wanted)), 1, round_, at),
                    (item, kp_id),
                )
            )
    return [row[1] for row in sorted(rows, key=lambda row: row[0])]


def create(
    db: Session,
    student: Student,
    *,
    subject: str,
    kp_ids: Iterable[str],
    per_kp: int,
    tier_mode: str,
    qtype_counts: dict[str, int] | None = None,
    combo_size: int = 0,
    combo_count: int = 0,
) -> Worksheet:
    """开一张练习卷：针对这几个知识点，每个出几道，照勾的题型出。题目后台出，见 Maker。

    qtype_counts 是勾上的题型和各出几道（{"reading": 2}）。一种都没勾，就照老样子出解答题。
    combo_size 是组合题几个知识点一组（0 是不出组合题），combo_count 是出几道。组合题排在卷子最后。
    """
    picked = list(dict.fromkeys(kp_ids))
    stage = qtypes.stage_of(student.grade)
    wanted = qtypes.resolve(qtype_counts or {}, subject, stage)
    if not picked and not any(item.group for item, _ in wanted):
        raise SheetError("先挑至少一个知识点，或者勾上一种整篇的题型")
    if len(picked) > KPS_MOST:
        raise SheetError(f"一张卷子最多针对 {KPS_MOST} 个知识点")
    if any(kb.get_kp(db, kp_id) is None for kp_id in picked):
        raise SheetError("有知识点不在知识库里，换一个试试")
    if {kb.get_kp(db, kp_id).subject for kp_id in picked} - {subject}:
        raise SheetError("挑的知识点里有不是这一科的")
    if tier_mode not in _tier_modes(subject):
        raise SheetError("档位没选对")
    if not 1 <= per_kp <= PER_KP_MOST:
        raise SheetError(f"每个知识点出 1 到 {PER_KP_MOST} 道")
    if combo_size not in (0, *COMBO_SIZES):
        raise SheetError("组合题只能是两个一组，或者三个一组")
    if not combo_size:
        if combo_count:
            raise SheetError("出组合题要先选几个知识点一组")
    elif not 1 <= combo_count <= COMBO_MOST:
        raise SheetError(f"组合题出 1 到 {COMBO_MOST} 道")
    elif len(picked) < combo_size:
        raise SheetError(f"组合题每组要 {combo_size} 个知识点，先多勾几个")
    names = [kb.kp_name(db, kp_id) for kp_id in picked]
    sheet = Worksheet(
        student_id=student.id,
        subject=subject,
        title=title_of(names) if picked else types_title(subject, stage, wanted),
        tier_mode=tier_mode,
        kp_ids=picked,
        qtypes={item.code: count for item, count in wanted},
    )
    db.add(sheet)
    db.flush()
    # 一轮一轮地排：先给每个知识点各出一道，再出第二道。出到一半停下来，每个知识点也都有题。
    at = 0
    for item, kp_id in _plan_with_ids(picked, names, per_kp, wanted):
        at += 1
        db.add(
            WorksheetItem(
                student_id=student.id,
                worksheet_id=sheet.id,
                at=at,
                kp_id=kp_id,
                qtype=item.code if item is not None else "",
                tier=plan_tier(db, student, kp_id, subject, tier_mode),
            )
        )
    # 组合题排在最后：单个知识点的题先做扎实，再做串起来的。档位跟这几个里排得最低的那一个走。
    for group in combo_groups(picked, combo_size, combo_count):
        at += 1
        db.add(
            WorksheetItem(
                student_id=student.id,
                worksheet_id=sheet.id,
                at=at,
                kp_id="+".join(group),
                qtype=COMBO,
                tier=min(plan_tier(db, student, kp_id, subject, tier_mode) for kp_id in group),
            )
        )
    db.commit()
    db.refresh(sheet)
    return sheet


def items_of(db: Session, sheet_id: int) -> list[WorksheetItem]:
    return list(
        db.scalars(
            select(WorksheetItem)
            .where(WorksheetItem.worksheet_id == sheet_id)
            .order_by(WorksheetItem.at)
        ).all()
    )


def get(db: Session, sheet_id: int, *, student_id: int | None = None) -> Worksheet | None:
    sheet = db.get(Worksheet, sheet_id)
    if sheet is None or (student_id is not None and sheet.student_id != student_id):
        return None
    return sheet


def _question(question: Question | None) -> dict | None:
    if question is None:
        return None
    return {
        "id": question.id,
        "stem": question.stem,
        "solution_steps": list(question.solution_steps),
        "final_answer": question.final_answer,
        "key_idea": question.key_idea,
    }


def _picked(db: Session, sheet: Worksheet, items: Sequence[WorksheetItem]) -> list[str]:
    """这张卷子针对哪些知识点。v12 以前开的卷子没记：从题目上倒推。"""
    return list(sheet.kp_ids) or list(dict.fromkeys(item.kp_id for item in items if item.kp_id))


def view(db: Session, sheet: Worksheet) -> dict:
    """一张练习卷现在的样子：出好了几道、每一道是什么。"""
    items = items_of(db, sheet.id)
    pack = load_subject_pack(sheet.subject)
    student = db.get(Student, sheet.student_id)
    stage = qtypes.stage_of(student.grade if student is not None else 12)
    questions = {
        row.id: row
        for row in db.scalars(
            select(Question).where(
                Question.id.in_([item.question_id for item in items if item.question_id])
            )
        ).all()
    }
    picked = _picked(db, sheet, items)
    tiers = {item.kp_id: item.tier for item in items if item.kp_id and item.qtype != COMBO}
    kps = [
        {
            "kp_id": kp_id,
            "name": kb.kp_name(db, kp_id),
            "tier": tiers.get(kp_id)
            or plan_tier(db, student, kp_id, sheet.subject, sheet.tier_mode),
        }
        for kp_id in picked
    ]
    sections: dict[str, dict] = {}
    rows = []
    for item in items:
        group = _combo_of(item)
        spec = None if group else _spec(item.qtype, sheet.subject, stage)
        tied = spec is None or spec.single
        work, lines = qtypes.work_of(spec)
        if group:
            sections.setdefault(COMBO, {"code": COMBO, "name": "组合题", "numbers": []})
            sections[COMBO]["numbers"].append(item.at)
        if spec is not None:
            sections.setdefault(spec.code, {"code": spec.code, "name": spec.name, "numbers": []})
            sections[spec.code]["numbers"].append(item.at)
        rows.append(
            {
                "at": item.at,
                "kp_id": item.kp_id if tied and not group else "",
                "kp_name": kb.kp_name(db, item.kp_id) if tied and not group else "",
                # 组合题串的是哪几个知识点；别的题是空的。
                "combo": combos.names(db, group),
                "focus": kb.kp_name(db, item.kp_id) if not tied and item.kp_id else "",
                "tier": item.tier,
                "tier_word": pack.tier_name(item.tier),
                "qtype": spec.code if spec is not None else (COMBO if group else ""),
                "qtype_name": spec.name if spec is not None else ("组合题" if group else ""),
                # 答案不唯一的题（作文、阅读、简答）：回填时把作答打进来，按采分点批。
                "subjective": spec is not None and spec.check == qtypes.REVIEW,
                "work": work,
                "lines": lines,
                "status": item.status,
                "note": item.note,
                "question": _question(questions.get(item.question_id)),
            }
        )
    filled = db.scalars(select(Paper).where(Paper.worksheet_id == sheet.id)).first()
    return {
        "id": sheet.id,
        "student_id": sheet.student_id,
        "subject": sheet.subject,
        "subject_name": subject_book.name(sheet.subject),
        "title": sheet.title,
        # 做完回填过的：录成的那份卷子（编号）。回填过就不再给回填的表，见 SheetPage。
        "paper_id": filled.id if filled is not None else None,
        "status": sheet.status,
        "tier_mode": sheet.tier_mode,
        "created_at": iso_z(sheet.created_at),
        "finished_at": iso_z(sheet.finished_at) if sheet.finished_at else None,
        "total": len(items),
        "done": sum(1 for item in items if item.status != PENDING),
        "ok": sum(1 for item in items if item.status == OK),
        "failed": sum(1 for item in items if item.status == FAILED),
        "kps": kps,
        "types": list(sections.values()),
        "items": rows,
    }


def remove(db: Session, sheet: Worksheet) -> None:
    # 先把卷子上的题删干净再删卷子：题还指着卷子的时候，卷子删不掉。
    db.execute(delete(WorksheetItem).where(WorksheetItem.worksheet_id == sheet.id))
    db.flush()
    db.delete(sheet)
    db.commit()


# ---------- 出题 ----------


def _from_bank(
    db: Session,
    sheet: Worksheet,
    kp_id: str | None,
    tier: int,
    names: set[str] | None,
    combo: Sequence[str] = (),
) -> Question | None:
    """题库里先找一道：他没见过、以前的练习卷上也没用过。找不到才请出题员出。

    kp_id 给了，只用只挂这一个知识点的题；combo 给了，找正好串的也是这几个知识点的组合题。
    names 给了，只找这种题型的题（练习卷上勾了题型的）；
    成套的题型不绑知识点，只看题型。都没给的是没勾题型的老卷子，什么题型都行。
    只在这一科的题里找：语文和英语都有“作文”，物理和化学都有“实验题”“综合题”，
    只看题型的话，语文卷的作文位上会放上一篇英语作文（用示范题整套走的时候试出来的）。
    只用教练出的题：卷子上录进来的题他在卷面上已经做过一遍了。
    """
    used = set(
        db.scalars(
            select(WorksheetItem.question_id)
            .join(Worksheet, Worksheet.id == WorksheetItem.worksheet_id)
            .where(Worksheet.student_id == sheet.student_id, WorksheetItem.question_id.is_not(None))
        ).all()
    )
    seen = set(
        db.scalars(
            select(SessionItem.question_id).where(
                SessionItem.student_id == sheet.student_id, SessionItem.question_id.is_not(None)
            )
        ).all()
    )
    candidates = db.scalars(
        select(Question)
        .where(
            Question.status == "active",
            Question.source == "coach",
            Question.subject == sheet.subject,
            Question.difficulty_tier == tier,
            bank.visible(sheet.student_id),
            *([Question.question_type.in_(names)] if names is not None else []),
        )
        .order_by(Question.times_used, Question.id)
    ).all()
    return next(
        (
            question
            for question in candidates
            if question.id not in seen
            and question.id not in used
            and (
                set(question.kp_ids) == set(combo)
                if combo
                else (kp_id is None or list(question.kp_ids) == [kp_id])
            )
        ),
        None,
    )


def _used_stems(db: Session, sheet: Worksheet, name: str) -> list[str]:
    """这个孩子以前的练习卷上，这一科同一种题型出过什么题：出一模一样的没有意义。"""
    rows = db.scalars(
        select(Question.stem)
        .join(WorksheetItem, WorksheetItem.question_id == Question.id)
        .join(Worksheet, Worksheet.id == WorksheetItem.worksheet_id)
        .where(
            Worksheet.student_id == sheet.student_id,
            Worksheet.subject == sheet.subject,
            Worksheet.id != sheet.id,
            Question.question_type == name,
        )
        .order_by(WorksheetItem.id.desc())
        .limit(3)
    ).all()
    return [row[:300] for row in rows]


def _brief(db: Session, sheet: Worksheet, at: int) -> str:
    """模拟卷上这一道题的补充要求（见 harness/mocks.py 的 blueprint）：这一组出几道小题。

    别的卷子没有。
    """
    if sheet.tier_mode != MOCK:
        return ""
    from app.harness import mocks  # 这里才导入：mocks 要用这一段出题，互相引用。

    return mocks.brief_of(db, sheet.id, at)


def _form(
    db: Session, sheet: Worksheet, item: WorksheetItem, spec: qtypes.QType | None, brief: str = ""
) -> qtypes.Form | None:
    """这一道题按什么题型出、围绕什么选材。没勾题型的老卷子没有。"""
    if spec is None:
        return None
    if spec.single:
        return qtypes.Form(spec, brief=brief)
    items = items_of(db, sheet.id)
    same = [row for row in items if row.qtype == spec.code]
    return qtypes.Form(
        spec,
        focus=kb.kp_name(db, item.kp_id) if item.kp_id else "",
        pool=[kb.kp_name(db, kp_id) for kp_id in _picked(db, sheet, items)],
        serial=next(at for at, row in enumerate(same, 1) if row.id == item.id),
        of=len(same),
        brief=brief,
    )


@dataclass(frozen=True)
class _Looked:
    """先去题库找了一遍的结果：找到了是那道题（没进这一道的会话，落库的时候按编号再拿一行），
    没找到是一张开好的出题定单。"""

    question: Question | None
    order: pipelines.DraftOrder | None


@dataclass(frozen=True)
class _StandIn:
    """开定单要的“这次练习”。练习卷不是练习：拿它顶上，定单上只落哪个孩子的、哪一科的。"""

    id: int
    subject: str
    student_id: int


def recover(session_factory: sessionmaker[Session]) -> list[int]:
    """上次关应用时还没出完的卷子：标成出到一半停了，家长想出就接着出。"""
    with session_factory() as db:
        sheets = db.scalars(select(Worksheet).where(Worksheet.status == DRAFTING)).all()
        for sheet in sheets:
            sheet.status = INTERRUPTED
        db.commit()
        return [sheet.id for sheet in sheets]


class Maker:
    """给练习卷出题。整个进程只有一个：记着哪几张卷子正在出，不重复起。"""

    def __init__(self) -> None:
        self._tasks: dict[int, asyncio.Task] = {}

    def running(self, sheet_id: int) -> bool:
        task = self._tasks.get(sheet_id)
        return task is not None and not task.done()

    def start(self, runtime: Runtime, sheet_id: int) -> bool:
        """后台给一张卷子出剩下的题。已经在出就不重复起。"""
        if self.running(sheet_id):
            return False
        self._tasks[sheet_id] = asyncio.create_task(self._run(runtime, sheet_id))
        return True

    async def cancel(self, sheet_id: int) -> None:
        task = self._tasks.pop(sheet_id, None)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def close(self) -> None:
        for sheet_id in list(self._tasks):
            await self.cancel(sheet_id)

    async def wait(self, sheet_id: int) -> None:
        """等一张卷子出完。测试和脚本用。"""
        task = self._tasks.get(sheet_id)
        if task is not None:
            await task

    async def _run(self, runtime: Runtime, sheet_id: int) -> None:
        try:
            await self._make(runtime, sheet_id)
        except asyncio.CancelledError:
            # 应用关了：这张卷子下次启动时标成“出到一半停了”。
            raise
        except Exception:
            # 一张卷子出坏了不该拖垮别的：记下日志，这张卷子标成停了，家长能接着出。
            log.exception("练习卷 %s 出题中断", sheet_id)
            with runtime.db() as db:
                sheet = db.get(Worksheet, sheet_id)
                if sheet is not None:
                    sheet.status = INTERRUPTED
                    db.commit()

    async def _make(self, runtime: Runtime, sheet_id: int) -> None:
        with runtime.db() as db:
            sheet = db.get(Worksheet, sheet_id)
            if sheet is None:
                return
            sheet.status = DRAFTING
            db.commit()
            todo = [row.id for row in items_of(db, sheet_id) if row.status == PENDING]
        gate = asyncio.Semaphore(PARALLEL)

        async def one(item_id: int) -> None:
            async with gate:
                await self._one(runtime, sheet_id, item_id)

        await asyncio.gather(*(one(item_id) for item_id in todo))
        with runtime.db() as db:
            sheet = db.get(Worksheet, sheet_id)
            if sheet is None:
                return
            left = sum(1 for row in items_of(db, sheet_id) if row.status == PENDING)
            sheet.status = READY if not left else INTERRUPTED
            if not left:
                sheet.finished_at = utcnow()
            db.commit()

    async def _one(self, runtime: Runtime, sheet_id: int, item_id: int) -> None:
        """出一道：题库里先找，没有就请出题员出、验题员验。

        分三段，各用各的短会话：先查（题库里有没有现成的，没有就把出题要的材料一次查好），
        再等模型（这几十秒不碰数据库），最后落库。几十道一起出、几张卷子同时出，连接池也不会被
        等模型的那些借光（见 pipelines.DraftOrder）。
        """
        with runtime.db() as db:
            looked = self._look_up(db, sheet_id, item_id)
        if looked is None:
            return
        question, note = looked.question, ""
        if question is None and looked.order is not None:
            question, note = await pipelines.draft_and_verify(runtime, looked.order)
        with runtime.db() as db:
            self._settle(db, item_id, question, note)

    def _look_up(self, db: Session, sheet_id: int, item_id: int) -> _Looked | None:
        """先查一遍。题库里有他没见过的现成题就拿那道；没有，开一张出题的定单。"""
        item = db.get(WorksheetItem, item_id)
        sheet = db.get(Worksheet, sheet_id)
        if item is None or sheet is None:
            return None
        student = db.get(Student, sheet.student_id)
        assert student is not None
        group = _combo_of(item)
        spec = None if group else _spec(item.qtype, sheet.subject, qtypes.stage_of(student.grade))
        # 单题围着知识点出；成套的题型（阅读、作文）不绑知识点，只把挑的薄弱点当选材范围。
        tied = spec is None or spec.single
        names = None
        if spec is not None:
            # 练习里出的解答题有写成“证明题”的，也算解答题。
            names = {spec.name, *(("证明题",) if spec.code == "solve" else ())}
        question = (
            _from_bank(db, sheet, None, item.tier, None, combo=group)
            if group
            else _from_bank(db, sheet, item.kp_id if tied else None, item.tier, names)
        )
        if question is not None:
            return _Looked(question, None)
        form = None if group else _form(db, sheet, item, spec, brief=_brief(db, sheet, item.at))
        # 组合题照练习里的规矩出：出题员把这几个串在一道题里；验题员独立做完，
        # 报出哪几个非用不可，少了一个就不收（见 pipelines.draft_and_verify）。
        return _Looked(
            None,
            pipelines.draft_order(
                db,
                practice=_StandIn(sheet.id, sheet.subject, sheet.student_id),  # type: ignore[arg-type]
                kp_ids=group or ([item.kp_id] if tied else []),
                tier=item.tier,
                grade=student.grade,
                rounds=(
                    COMBO_ROUNDS
                    if group
                    else HARD_ROUNDS
                    if sheet.tier_mode == MOCK and item.tier >= 5
                    else ROUNDS
                ),
                seen=_used_stems(db, sheet, spec.name) if spec is not None else None,
                origin=ORIGIN,
                standalone=True,
                stretch=True,
                form=form,
                combination=bool(group),
            ),
        )

    def _settle(self, db: Session, item_id: int, question: Question | None, note: str) -> None:
        """落库：出出来的先存进题库，再记到这一道上；没出出来的记下原因。"""
        item = db.get(WorksheetItem, item_id)
        if item is None:
            return
        if question is None:
            item.status, item.note = FAILED, note or "没出出来"
            db.commit()
            return
        if question.id is None:
            question = pipelines.keep(db, question)
        # 题库里原有的那道是先查的时候在另一个会话里拿的：按编号重新拿一行来改。
        found = db.get(Question, question.id)
        assert found is not None
        found.times_used += 1
        found.last_used_at = utcnow()
        item.status, item.question_id = OK, found.id
        db.commit()


def resume(db: Session, sheet: Worksheet) -> bool:
    """接着出：没出出来的、还没轮到的都重新排队。返回有没有东西可出。"""
    if sheet.status == DRAFTING:
        return False
    todo = [row for row in items_of(db, sheet.id) if row.status != OK]
    for row in todo:
        row.status, row.note = PENDING, ""
    if todo:
        sheet.status = DRAFTING
        db.commit()
    return bool(todo)


def sheet_ids_of(db: Session, student_id: int) -> list[Worksheet]:
    return list(
        db.scalars(
            select(Worksheet)
            # 模拟考试的卷子不在练习卷的列表里，它有自己的一页（见 harness/mocks.py）。
            .where(Worksheet.student_id == student_id, Worksheet.tier_mode != MOCK)
            .order_by(Worksheet.id.desc())
        ).all()
    )
