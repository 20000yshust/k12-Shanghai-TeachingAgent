# 作者: Niles Yang，商用必究
"""卷子汇总：一张卷子考成什么样、和上一张比有没有成长、各科到现在什么状况。

全部由代码从卷子上的题算，不问模型，也不另外存一份：卷子入库以后题就不再改，
每次打开现算，算多少次都是同一个结果，以前入库的卷子也照样有。

三个口径先说清楚，页面上也这么叫：
- 卷面得分：家长填的总分和满分，最直观，可是不一定填了；
- 按分值：卷面上写了满分和得分的题加起来算，大题小题各按各的分值；
- 按题数：每道题做对算 1、部分对算半、做错没做算 0，每道题一样重。
比较两份卷子的时候，两份都有按分值的就按分值比，不然按题数比，并且写明是按哪个比的。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dates
from app.db.models import (
    Diagnosis,
    Paper,
    PaperItem,
    PaperStatus,
    PracticeSession,
    SessionItem,
    StudentKpState,
)
from app.harness import papers, student_model
from app.kb import store as kb
from app.packs import load_subject_pack

WEAK = ("shaky", "missing")
STATUS_WORDS = {"mastered": "稳", "shaky": "不稳", "missing": "不会"}
GROUP_WORDS = {
    "improved": "从不稳、不会到稳了",
    "regressed": "原来稳的，这次不稳了",
    "still_weak": "两次都不稳、不会",
    "not_tested": "上次不稳、不会，这次没考到",
    "new_weak": "这次考到，不稳、不会",
    "unjudged": "这次考到了，诊断员还没下结论",
    "solid": "两次都稳",
}
# 一档题站没站稳：稳、不稳，还是题太少说不准。
STEADY, SHAKY, UNSURE = "steady", "shaky", "unsure"
STANDING_WORDS = {STEADY: "稳", SHAKY: "不稳", UNSURE: "说不准"}
# 一档里至少考了两道才下结论。两三道题的，几乎都对（四分之三往上）才算稳；四道往上的，
# 做对一半以上就算稳。夹在中间的不下结论：只考了两道、对了一道，说明不了什么。
LEAST_FOR_SOLID = 2
SURE_ITEMS = 4
MOSTLY_RIGHT = 0.75
NO_CHAPTER = "没挂知识点"

History = list[tuple[Paper, list[PaperItem]]]


# ---------- 几个口径 ----------


def scored(items: Iterable[PaperItem]) -> list[PaperItem]:
    """判过对错的题。“没能判断”的不算。"""
    return [item for item in items if item.mark in papers.SCORES]


def rate(items: Iterable[PaperItem]) -> float | None:
    """按题数的得分率：做对算 1，部分对算半。一道判过的题都没有就是 None。"""
    mine = scored(items)
    if not mine:
        return None
    return round(sum(papers.SCORES[item.mark] for item in mine) / len(mine), 3)


def points(items: Iterable[PaperItem]) -> dict | None:
    """按分值的得分率：只算卷面上写了满分和得分的题。一道都没写就是 None。"""
    mine = [item for item in items if item.score_full and item.score_got is not None]
    if not mine:
        return None
    full = sum(float(item.score_full) for item in mine)
    got = sum(float(item.score_got) for item in mine)
    return {"items": len(mine), "full": full, "got": got, "rate": round(got / full, 3)}


def blank(items: Iterable[PaperItem]) -> bool:
    """一份空白的卷子（多半是电子版，孩子没做过）：只收了题目，不算考试成绩。"""
    mine = list(items)
    return bool(mine) and all(item.mark == "blank" and not item.student_answer for item in mine)


def day_of(paper: Paper) -> date:
    """这份卷子算哪一天的：填了考试日期就是那天，没填按入库那天。"""
    try:
        return dates.parse(paper.exam_date)
    except (TypeError, ValueError):
        stamp = paper.confirmed_at or paper.created_at
        return dates.local_day(stamp) if stamp else dates.today()


def _group(items: list[PaperItem]) -> dict:
    counts = Counter(item.mark for item in items)
    return {
        "items": len(items),
        "correct": counts["correct"],
        "partial": counts["partial"],
        "wrong": counts["wrong"],
        "blank": counts["blank"],
        "rate": rate(items),
    }


def standing(items: int, rate: float | None) -> str:
    """一档题站没站稳：稳、不稳，还是说不准（见文件头上的几条线）。"""
    if rate is None or items < LEAST_FOR_SOLID:
        return UNSURE
    if rate >= MOSTLY_RIGHT or (items >= SURE_ITEMS and rate > 0.5):
        return STEADY
    if rate < 0.5 or items >= SURE_ITEMS:
        return SHAKY
    return UNSURE


def _proof(items: list[PaperItem], kp_id: str) -> list[dict]:
    """这个知识点在一份卷子上是哪几道题：页面上能点回去看。"""
    return [
        {
            "id": item.id,
            "label": f"第 {item.number} 题",
            "mark": item.mark,
            "paper_id": item.paper_id,
            "url": f"/api/files/{item.answer_artifact_id}" if item.answer_artifact_id else "",
            "path": f"/papers/{item.paper_id}?item={item.id}",
        }
        for item in items
        if kp_id in item.kp_ids
    ]


# ---------- 这一张卷子 ----------


def shape(db: Session, items: list[PaperItem], pack) -> dict:
    """一张卷子考成什么样：按难度档、按章、按题型各做得怎么样。只用判过对错的题。"""
    mine = scored(items)
    tiers, solid = [], 0
    for tier in sorted({item.tier for item in mine}):
        row = {**_group([item for item in mine if item.tier == tier]), "tier": tier}
        row["name"] = pack.tier_name(tier)
        state = standing(row["items"], row["rate"])
        row["few"] = row["items"] < LEAST_FOR_SOLID
        row["steady"] = state == STEADY
        row["word"] = STANDING_WORDS[state]
        if row["steady"]:
            solid = max(solid, tier)
        tiers.append(row)
    # 一道题挂了几个知识点时，算在第一个知识点所在的那一章。
    chapters: dict[str, list[PaperItem]] = {}
    for item in mine:
        first = kb.get_kp(db, item.kp_ids[0]) if item.kp_ids else None
        name = first.chapter if first is not None and first.chapter else NO_CHAPTER
        chapters.setdefault(name, []).append(item)
    by_chapter = [{**_group(rows), "chapter": name} for name, rows in chapters.items()]
    by_chapter.sort(key=lambda row: (row["rate"] or 0, row["chapter"]))
    kinds: dict[str, list[PaperItem]] = {}
    for item in mine:
        kinds.setdefault(item.kind, []).append(item)
    return {
        "tiers": tiers,
        # 稳到第几档：站稳了的最高一档（见 standing）。哪一档都说不准就是 0。
        "solid_tier": solid,
        "chapters": by_chapter,
        "kinds": [
            {**_group(rows), "kind": kind, "name": papers.KIND_NAMES.get(kind, kind)}
            for kind, rows in kinds.items()
        ],
        "points": points(items),
    }


def findings(db: Session, paper: Paper) -> dict[str, str]:
    """诊断员对这份卷子上每个知识点的结论：稳、不稳、不会。没有诊断过就是空的。"""
    row = db.scalars(
        select(Diagnosis).where(Diagnosis.paper_id == paper.id).order_by(Diagnosis.id.desc())
    ).first()
    return {
        finding["kp_id"]: finding["status"]
        for finding in (row.findings if row is not None else [])
        if finding.get("kp_id") and finding.get("status")
    }


def practised(
    db: Session,
    *,
    student_id: int,
    subject: str,
    kp_ids: Iterable[str],
    since: datetime | None,
    until: datetime | None,
) -> dict[str, dict]:
    """这段时间里，这个孩子在练习、复习、解题辅导里每个知识点做了几道、独立做对几道。

    只看判过对错的题。讲评试卷时卷面上的题不算（那是考试，不是练习）。
    """
    wanted = set(kp_ids)
    if not wanted:
        return {}
    query = (
        select(SessionItem.kp_ids, SessionItem.grading)
        .join(PracticeSession, PracticeSession.id == SessionItem.session_id)
        .where(
            PracticeSession.student_id == student_id,
            PracticeSession.subject == subject,
            SessionItem.grading.is_not(None),
            SessionItem.paper_item_id.is_(None),
        )
    )
    if since is not None:
        query = query.where(SessionItem.updated_at > since)
    if until is not None:
        query = query.where(SessionItem.updated_at <= until)
    done: dict[str, dict] = {}
    for kp_ids, grading in db.execute(query).all():
        for kp_id in wanted & set(kp_ids or []):
            entry = done.setdefault(kp_id, {"items": 0, "clean": 0})
            entry["items"] += 1
            entry["clean"] += int((grading or {}).get("score", 0) >= student_model.CLEAN_WIN)
    return done


def entered(db: Session, student_id: int, *, subject: str = "") -> History:
    """入库了、孩子也做过的卷子，按考试的先后排。空白卷只收题目，不算成绩，不在这里。"""
    query = select(Paper).where(Paper.student_id == student_id, Paper.status == PaperStatus.READY)
    if subject:
        query = query.where(Paper.subject == subject)
    found = [
        (paper, papers.items_of_paper(db, paper))
        for paper in db.scalars(query).all()
        if paper.confirmed_at is not None
    ]
    return sorted(
        (entry for entry in found if not blank(entry[1])),
        key=lambda entry: (day_of(entry[0]), entry[0].confirmed_at or entry[0].created_at),
    )


def card(db: Session, paper: Paper, items: list[PaperItem], pack) -> dict:
    """一份卷子在列表里、趋势上的样子。"""
    counts = Counter(item.mark for item in items)
    report = papers.report_of(db, paper)
    return {
        "paper_id": paper.id,
        "title": paper.title,
        "subject": paper.subject,
        "day": day_of(paper).isoformat(),
        "exam_date": paper.exam_date,
        "items": len(items),
        "counts": {mark: counts[mark] for mark in papers.MARK_WORDS},
        "rate": rate(items),
        "points": points(items),
        "score": paper.score,
        "total_score": paper.total_score,
        "report_id": report.id if report else None,
        "solid_tier": shape(db, items, pack)["solid_tier"],
        "weak": [
            {"kp_id": kp_id, "name": kb.kp_name(db, kp_id), "status": status}
            for kp_id, status in findings(db, paper).items()
            if status in WEAK
        ],
    }


def _basis(before: dict, now: dict) -> str:
    """两份卷子按哪个口径比：都有按分值的就按分值，不然按题数。"""
    return "points" if before["points"] and now["points"] else "items"


def _on(card_row: dict, basis: str) -> float | None:
    if basis == "points" and card_row["points"]:
        return card_row["points"]["rate"]
    return card_row["rate"]


def _change(before: float | None, now: float | None) -> int | None:
    """涨了还是跌了，按百分点说。哪一份算不出来就是 None。"""
    if before is None or now is None:
        return None
    return round((now - before) * 100)


# ---------- 和上一张比 ----------


def compare(db: Session, paper: Paper) -> dict | None:
    """这份卷子和同一科上一份比：得分涨了还是跌了，每个知识点是进步了、退步了，还是一直没会。

    “上一份”是按考试先后排在它前面的那一份。中间练没练过也带上：考完以后练过的，这次考到了，
    一眼就看得出练有没有用。这是这一科的头一份卷子就是 None。
    """
    history = entered(db, paper.student_id, subject=paper.subject)
    place = next((at for at, (other, _) in enumerate(history) if other.id == paper.id), None)
    if not place:
        return None
    pack = load_subject_pack(paper.subject)
    before_paper, before_items = history[place - 1]
    now_items = papers.items_of_paper(db, paper)
    before, now = findings(db, before_paper), findings(db, paper)
    since, until = before_paper.confirmed_at, paper.confirmed_at or paper.created_at
    wanted = sorted(set(before) | set(now))
    done = practised(
        db,
        student_id=paper.student_id,
        subject=paper.subject,
        kp_ids=wanted,
        since=since,
        until=until,
    )
    groups: dict[str, list[dict]] = {name: [] for name in GROUP_WORDS}
    tested = {kp_id for item in now_items for kp_id in item.kp_ids}
    for kp_id in wanted:
        was, is_now = before.get(kp_id), now.get(kp_id)
        # 这次考到了它、诊断员却没有给出结论：如实说没下结论，不能说成“没考到”。
        undecided = is_now is None and kp_id in tested
        if was in WEAK and is_now == "mastered":
            group = "improved"
        elif was == "mastered" and is_now in WEAK:
            group = "regressed"
        elif was in WEAK and is_now in WEAK:
            group = "still_weak"
        elif is_now in WEAK:
            group = "new_weak"
        elif undecided:
            group = "unjudged"
        elif was in WEAK:
            group = "not_tested"
        elif was == "mastered" and is_now == "mastered":
            group = "solid"
        else:
            # 上次没考到它（或者上次稳、这次没考到）：没什么要说的，不列。
            continue
        groups[group].append(
            {
                "kp_id": kp_id,
                "name": kb.kp_name(db, kp_id),
                "before": was,
                "now": is_now,
                "before_word": STATUS_WORDS.get(was or "", ""),
                "now_word": "没下结论" if undecided else STATUS_WORDS.get(is_now or "", ""),
                "before_items": _proof(before_items, kp_id),
                "now_items": _proof(now_items, kp_id),
                "practised": done.get(kp_id, {"items": 0, "clean": 0}),
            }
        )
    was, is_now = card(db, before_paper, before_items, pack), card(db, paper, now_items, pack)
    basis = _basis(was, is_now)
    before_chapters = {
        row["chapter"]: row["rate"] for row in shape(db, before_items, pack)["chapters"]
    }
    chapters = [
        {"chapter": row["chapter"], "before": before_chapters[row["chapter"]], "now": row["rate"]}
        for row in shape(db, now_items, pack)["chapters"]
        if row["chapter"] in before_chapters
    ]
    # 退步最多的章排在前面：那是先要看的。
    chapters.sort(key=lambda row: ((row["now"] or 0) - (row["before"] or 0), row["chapter"]))
    return {
        "previous": was,
        "now": is_now,
        "basis": basis,
        "before_rate": _on(was, basis),
        "now_rate": _on(is_now, basis),
        "change": _change(_on(was, basis), _on(is_now, basis)),
        "days": (day_of(paper) - day_of(before_paper)).days,
        "groups": groups,
        "chapters": chapters,
        "practice": practised(
            db,
            student_id=paper.student_id,
            subject=paper.subject,
            kp_ids={kp_id for item in now_items + before_items for kp_id in item.kp_ids},
            since=since,
            until=until,
        ),
    }


def analysis(db: Session, paper: Paper) -> dict:
    """一份卷子的报告旁边放的：这一张的样子、失分的结构、和上一张的对比。"""
    pack = load_subject_pack(paper.subject)
    items = papers.items_of_paper(db, paper)
    return {
        "shape": shape(db, items, pack),
        "ledger": loss_ledger(paper, items, pack),
        "compare": compare(db, paper),
    }


# 失分落在哪一层：底盘是第 1、2 档（基础题、直接应用），中档是第 3 档，上限是第 4 档以上。
LEDGER_TIERS = (
    ("base", "底盘", "第 1、2 档的基础题"),
    ("middle", "中档", "第 3 档的综合题"),
    ("top", "上限", "第 4 档以上的难题"),
)
STANDARD_ERROR = "standard"  # 错因分类里“书写规范”的编号：会和会写不是一回事


def loss_ledger(paper: Paper, items: Iterable[PaperItem], pack) -> dict | None:
    """一份卷子的失分结构账：丢的分落在哪一层、哪种错因、有几分是书写规范丢的。

    同样丢 20 分，底盘丢的是“基础没稳”，该回去练基础；上限丢的是“够不着”，接着冲高；
    规范丢的是“会做没拿到分”，练答题格式。只算判过、写了分值的题；一道都没有就是 None。
    按分值算不出来时退一步按题数：每道没做对的算丢一道。
    """
    mine = [item for item in items if item.mark in papers.SCORES]
    if not mine:
        return None
    by_points = all(item.score_full and item.score_got is not None for item in mine)
    tiers = {code: 0.0 for code, _, _ in LEDGER_TIERS}
    errors: dict[str, float] = {}
    standard = total = 0.0
    for item in mine:
        if by_points:
            lost = max(0.0, float(item.score_full or 0) - float(item.score_got or 0))
        else:
            lost = 1.0 - papers.SCORES[item.mark]
        if lost <= 0:
            continue
        total += lost
        tier = item.tier or student_model.START_TIER
        tiers["base" if tier <= 2 else "middle" if tier == 3 else "top"] += lost
        if item.error_type:
            errors[item.error_type] = errors.get(item.error_type, 0.0) + lost
        if item.error_type == STANDARD_ERROR:
            standard += lost
    if total <= 0:
        return {
            "lost": 0.0,
            "by_points": by_points,
            "tiers": [],
            "errors": [],
            "standard_lost": 0.0,
            "advice": "一分没丢。",
            "minutes": paper.minutes_taken,
        }
    rows = [
        {
            "code": code,
            "name": name,
            "note": note,
            "lost": round(lost, 1),
            "share": round(lost / total, 2),
        }
        for code, name, note in LEDGER_TIERS
        if (lost := tiers[code]) > 0
    ]
    shares = {row["code"]: row["share"] for row in rows}
    if shares.get("base", 0) >= 0.5:
        advice = "丢的分多半在底盘：基础题还没站稳，先回去把基础练稳，别急着冲高。"
    elif shares.get("middle", 0) >= 0.5:
        advice = "中档题丢得最多：概念、分类还有漏洞，补漏诊断和错题清零先顾这一段。"
    elif shares.get("top", 0) >= 0.5:
        advice = "底盘是稳的，丢分在压轴：这是上限能力分，接着往上冲，别回头刷基础。"
    else:
        advice = "各层都丢了一点：先看错因，哪一种丢得多先补哪一种。"
    if standard > 0:
        advice += f" 有 {standard:g} 分是书写规范丢的：会做不等于拿到分，答题格式要专门练。"
    return {
        "lost": round(total, 1),
        "by_points": by_points,
        "tiers": rows,
        "errors": sorted(
            (
                {
                    "error_type": kind,
                    "name": pack.error_type_name(kind),
                    "lost": round(lost, 1),
                }
                for kind, lost in errors.items()
            ),
            key=lambda row: -row["lost"],
        ),
        "standard_lost": round(standard, 1),
        "advice": advice,
        "minutes": paper.minutes_taken,
    }


# ---------- 各科到现在 ----------


def still_weak(db: Session, student_id: int, history: History) -> list[dict]:
    """到现在还不稳、不会的知识点。

    每份卷子上说不稳、不会的，后面哪一次考稳了才算过去；一直没再考到的也算没过去。
    考完以后在练习里连着做对过的，标成“练稳了”，不再催。
    """
    open_: dict[str, dict] = {}
    for paper, items in history:
        for kp_id, status in findings(db, paper).items():
            if status in WEAK:
                open_[kp_id] = {
                    "kp_id": kp_id,
                    "name": kb.kp_name(db, kp_id),
                    "status": status,
                    "status_word": STATUS_WORDS[status],
                    "paper_id": paper.id,
                    "paper_title": paper.title,
                    "day": day_of(paper).isoformat(),
                    "items": _proof(items, kp_id),
                }
            else:
                open_.pop(kp_id, None)
    states = {
        row.kp_id: row
        for row in db.scalars(
            select(StudentKpState).where(StudentKpState.student_id == student_id)
        ).all()
    }
    # 按“最后一次考到它的那份卷子”分组，一组只查一次“这以后练了多少”。
    by_paper: dict[int, list[str]] = {}
    for kp_id, entry in open_.items():
        by_paper.setdefault(entry["paper_id"], []).append(kp_id)
    confirmed = {paper.id: paper.confirmed_at for paper, _ in history}
    done: dict[str, dict] = {}
    for paper_id, kp_ids in by_paper.items():
        done.update(
            practised(
                db,
                student_id=student_id,
                subject=history[0][0].subject,
                kp_ids=kp_ids,
                since=confirmed[paper_id],
                until=None,
            )
        )
    rows = []
    for kp_id, entry in open_.items():
        state = states.get(kp_id)
        since = done.get(kp_id, {"items": 0, "clean": 0})
        entry["practised"] = since
        entry["settled"] = bool(
            since["items"]
            and state is not None
            and state.attempts >= student_model.LEAST_TRIES
            and student_model.steady(state)
        )
        rows.append(entry)
    # 没练稳的在前；不会的排在不稳的前面；都是老问题的排前面。
    rows.sort(key=lambda row: (row["settled"], row["status"] != "missing", row["day"], row["name"]))
    return rows


def chapters_lately(db: Session, history: History, pack) -> list[dict]:
    """每一章最近一次考得怎么样，弱的在前。一直没再考到的章也留着，带着那一次的日期。"""
    latest: dict[str, dict] = {}
    for paper, items in history:
        for row in shape(db, items, pack)["chapters"]:
            latest[row["chapter"]] = {
                **row,
                "paper_id": paper.id,
                "paper_title": paper.title,
                "day": day_of(paper).isoformat(),
            }
    latest.pop(NO_CHAPTER, None)
    return sorted(latest.values(), key=lambda row: (row["rate"] or 0, row["chapter"]))


def overview(db: Session, student_id: int) -> dict:
    """“试卷”页最上面那块：各科录了几份、最近考得怎么样、比上一张涨了还是跌了、
    现在哪些知识点还不稳。另给一份按时间排的全部卷子，页面上列成一张表。"""
    subjects: dict[str, History] = {}
    for paper, items in entered(db, student_id):
        subjects.setdefault(paper.subject, []).append((paper, items))
    found, table = [], []
    for subject, history in subjects.items():
        pack = load_subject_pack(subject)
        cards = [card(db, paper, items, pack) for paper, items in history]
        for at, row in enumerate(cards):
            earlier = cards[at - 1] if at else None
            basis = _basis(earlier, row) if earlier else "items"
            row["basis"] = basis
            row["change"] = _change(_on(earlier, basis), _on(row, basis)) if earlier else None
        latest, previous = cards[-1], cards[-2] if len(cards) > 1 else None
        last_paper = history[-1][0]
        # 趋势线上画哪一个：这一科有按分值的就都按分值，没有的按题数。
        basis = "points" if any(entry["points"] for entry in cards) else "items"
        found.append(
            {
                "subject": subject,
                "papers": len(cards),
                "latest": latest,
                "previous": previous,
                "solid_tier": latest["solid_tier"],
                "weak": still_weak(db, student_id, history),
                "chapters": chapters_lately(db, history, pack),
                "compare": compare(db, last_paper),
                "trend_basis": basis,
                "trend": [
                    {
                        "paper_id": row["paper_id"],
                        "day": row["day"],
                        "value": row["points"]["rate"] if basis == "points" else row["rate"],
                    }
                    for row in cards
                ],
            }
        )
        table.extend(cards)
    # 最近考的那一科排在前面。
    found.sort(key=lambda entry: (entry["latest"]["day"], entry["subject"]), reverse=True)
    table.sort(key=lambda row: (row["day"], row["paper_id"]), reverse=True)
    return {"subjects": found, "history": table}
