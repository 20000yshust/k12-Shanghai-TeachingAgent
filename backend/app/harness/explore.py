# 作者: Niles Yang，商用必究
"""课外：拓展库、推荐员、课外探索。

拓展库：孩子课外可以看的材料。
给孩子的链接只能出自家长定的白名单。家长登记一条材料（登记授权、挂知识点、写摘要），抽检过了，
推荐员才能挑；库里没有合适的，推荐员就直说。这里存的是公共内容，不带任何孩子的东西。

推荐员：从拓展库里给孩子挑课外内容。
探索时为一个话题挑；一周挑一次。每条都带推荐理由、知识点和授权标签，链接只能出自家长的白名单。
库里没有合适的就直说，不硬凑。代码先按知识点筛出候选，模型只在候选里挑。

课外探索：孩子带着一个好奇的问题来聊。
没有题目，不练掌握度；算每日时长。流程：提问 → 标注员给话题挂知识点 → 推荐员从拓展库挑材料 →
教练带着聊 → 验题员核对教练说到的事实，核对过才放出来 → 聊完由记忆管理员记下他对什么着迷。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from copy import deepcopy
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import dates
from app.agents.roles import (
    digest_request,
    explore_note_request,
    fact_check_request,
    recommendation_request,
    topic_tag_request,
)
from app.agents.schemas import CoachTurn, ExploreNote, ExtensionDigest, FactCheck, TopicTag
from app.agents.schemas import Recommendation as Proposal
from app.db.models import (
    ExploreTopic,
    ExtensionItem,
    ExtensionSite,
    ExtensionStatus,
    KnowledgePoint,
    MemoryKind,
    PracticeSession,
    Recommendation,
    SessionStatus,
    Speaker,
    Student,
    TurnKind,
)
from app.grades import grade_label
from app.harness import active as active_time
from app.harness import coach, guards, memory, planning, progress
from app.harness import subjects as subject_book
from app.harness.guards import check_extension_digest
from app.harness.invoke import Change, Fallback, Runtime, invoke
from app.harness.store import add_turn, finish_step, list_turns, step_outputs
from app.harness.text import bigrams, similarity
from app.kb import store as kb
from app.llm.usage import utcnow
from app.packs import load_subject_pack, stage_for_grade

# ---------- 拓展库 ----------
# 拓展库：孩子课外可以看的材料。

KINDS = ("article", "video", "simulation")
KIND_WORDS = {"article": "文章", "video": "视频", "simulation": "小仿真"}
ITEM_STATUS_WORDS = {
    "candidate": "等家长抽检",
    "approved": "抽检过，可以推荐",
    "retired": "已下架",
}
MAX_TEXT = 20000  # 抓下来的正文最多留这么多字
MAX_PAGE = 2_000_000  # 一个页面最多下这么多字节
DIGEST_CHARS = 6000  # 写摘要时给模型看正文的前这么多字
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
AGENT = "Mozilla/5.0 (compatible; TutorExtLibrary/1.0)"


class ExtensionError(Exception):
    """家长做不成的一件事，带着一句看得懂的话。"""


def host_of(url: str) -> str:
    """链接的域名，不带 www.。不是 http 或 https 的返回空串。"""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def same_url(left: str, right: str) -> bool:
    """两个链接是不是同一页：域名（不带 www.）、路径、问号后面的都一样。"""
    first, second = urlsplit(left.strip()), urlsplit(right.strip())
    return (
        host_of(left) == host_of(right)
        and first.path.rstrip("/") == second.path.rstrip("/")
        and first.query == second.query
    )


def sites(db: Session) -> list[ExtensionSite]:
    return list(db.scalars(select(ExtensionSite).order_by(ExtensionSite.host)).all())


def allowed(db: Session, url: str) -> bool:
    """这个链接能不能给孩子：域名得在家长定的白名单里。"""
    host = host_of(url)
    return (
        bool(host)
        and db.scalar(select(ExtensionSite.id).where(ExtensionSite.host == host)) is not None
    )


def add_site(db: Session, *, host: str, name: str = "", note: str = "") -> ExtensionSite:
    host = host_of(f"https://{host.strip()}") if "://" not in host else host_of(host)
    if not _HOST.fullmatch(host):
        raise ExtensionError("域名写得不对，像这样：baike.baidu.com")
    if re.fullmatch(r"[\d.]+", host):
        raise ExtensionError("要填网站的域名，不是一串数字")
    if db.scalar(select(ExtensionSite.id).where(ExtensionSite.host == host)) is not None:
        raise ExtensionError("这个站点已经在白名单里了")
    site = ExtensionSite(host=host, name=name.strip()[:60], note=note.strip()[:300])
    db.add(site)
    db.commit()
    db.refresh(site)
    return site


def remove_site(db: Session, site_id: int) -> None:
    site = db.get(ExtensionSite, site_id)
    if site is None:
        raise ExtensionError("白名单里没有这个站点")
    db.delete(site)
    db.commit()


def _known_kps(db: Session, kp_ids: list[str]) -> list[str]:
    known = set(db.scalars(select(KnowledgePoint.id).where(KnowledgePoint.id.in_(kp_ids or []))))
    return [kp_id for kp_id in dict.fromkeys(kp_ids or []) if kp_id in known]


def register(
    db: Session,
    *,
    title: str,
    url: str,
    kind: str = "",
    license_tag: str = "",
    kp_ids: list[str] | None = None,
    summary: str = "",
    text: str = "",
    source: str = "parent",
    subject: str = "",
) -> ExtensionItem:
    """登记一条材料。域名得先在白名单里：不在的连登记都不收，免得以后漏给孩子。

    没说是哪一科的，照挂的第一个知识点定；知识点也没挂，就当是数学的。
    """
    title, url = title.strip(), url.strip()
    if not title:
        raise ExtensionError("写一个标题")
    if len(title) > 200:
        raise ExtensionError("标题太长了，两百个字以内")
    if not host_of(url):
        raise ExtensionError("链接要是以 http:// 或 https:// 开头的")
    if not allowed(db, url):
        raise ExtensionError("这个站点不在白名单里。先在下面的白名单里加上它的域名")
    subject = subject.strip()
    if not subject:
        subject = subject_book.of_kp(db, kp_ids[0]) if kp_ids else "math"
    if subject not in subject_book.known():
        raise ExtensionError("没有这个学科")
    host = host_of(url)
    same = [
        row
        for row in db.scalars(select(ExtensionItem).where(ExtensionItem.host == host)).all()
        if same_url(row.url, url)
    ]
    if same:
        raise ExtensionError("这条材料已经在库里了")
    kind = kind.strip().lower()
    if kind and kind not in KINDS:
        raise ExtensionError("材料只能是文章、视频或者小仿真")
    item = ExtensionItem(
        title=title,
        url=url,
        host=host,
        kind=kind or "article",
        subject=subject,
        license_tag=license_tag.strip()[:60],
        kp_ids=_known_kps(db, kp_ids or []),
        summary=" ".join(summary.split())[:300],
        text=" ".join(text.split())[:MAX_TEXT],
        source=source,
        status=str(ExtensionStatus.CANDIDATE),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def edit(db: Session, item: ExtensionItem, **fields: str) -> ExtensionItem:
    """家长改一条材料：标题、学科、授权标签、摘要、类型、正文。链接不让改，要换链接就重新登记。

    正文是给站点不让程序抓的预备的：家长把网页上的字贴进来，写摘要时就用贴的，不去抓了。
    """
    if "title" in fields and fields["title"].strip():
        item.title = fields["title"].strip()[:200]
    if "subject" in fields and fields["subject"].strip():
        if fields["subject"].strip() not in subject_book.known():
            raise ExtensionError("没有这个学科")
        item.subject = fields["subject"].strip()
    if "license_tag" in fields:
        item.license_tag = fields["license_tag"].strip()[:60]
    if "summary" in fields:
        item.summary = " ".join(fields["summary"].split())[:300]
    if "kind" in fields and fields["kind"].strip().lower() in KINDS:
        item.kind = fields["kind"].strip().lower()
    if "text" in fields and fields["text"].strip():
        item.text = " ".join(fields["text"].split())[:MAX_TEXT]
    db.commit()
    db.refresh(item)
    return item


def approve(db: Session, item: ExtensionItem) -> ExtensionItem:
    """家长抽检过：以后推荐员可以挑它。站点被移出白名单的，抽检过也不能推荐。"""
    if not allowed(db, item.url):
        raise ExtensionError("这个材料的站点已经不在白名单里了，先加回去")
    item.status = str(ExtensionStatus.APPROVED)
    item.checked_at = utcnow()
    db.commit()
    db.refresh(item)
    return item


def retire(db: Session, item: ExtensionItem, *, note: str = "") -> ExtensionItem:
    item.status = str(ExtensionStatus.RETIRED)
    item.note = note.strip()[:300] or "家长下架了这条材料"
    item.checked_at = utcnow()
    db.commit()
    db.refresh(item)
    return item


def items(db: Session, *, status: str = "") -> list[ExtensionItem]:
    query = select(ExtensionItem).order_by(ExtensionItem.id.desc())
    if status:
        query = query.where(ExtensionItem.status == status)
    return list(db.scalars(query).all())


def approved(db: Session) -> list[ExtensionItem]:
    """可以推荐的：抽检过的，而且站点还在白名单里。"""
    return [
        item for item in items(db, status=str(ExtensionStatus.APPROVED)) if allowed(db, item.url)
    ]


def to_view(db: Session, item: ExtensionItem) -> dict:
    return {
        "id": item.id,
        "title": item.title,
        "url": item.url,
        "host": item.host,
        "kind": item.kind,
        "kind_word": KIND_WORDS.get(item.kind, item.kind),
        "subject": item.subject,
        "subject_name": subject_book.name(item.subject),
        "license_tag": item.license_tag,
        "kp_ids": item.kp_ids,
        "kp_names": [
            db.get(KnowledgePoint, kp_id).name if db.get(KnowledgePoint, kp_id) else kp_id
            for kp_id in item.kp_ids
        ],
        "summary": item.summary,
        "status": item.status,
        "status_word": ITEM_STATUS_WORDS.get(item.status, item.status),
        "source": item.source,
        "note": item.note,
        "checked_at": item.checked_at.isoformat() if item.checked_at else None,
        "times_opened": item.times_opened,
        "created_at": item.created_at.isoformat(),
        "allowed": allowed(db, item.url),
        "text_length": len(item.text or ""),
    }


def site_view(site: ExtensionSite) -> dict:
    return {
        "id": site.id,
        "host": site.host,
        "name": site.name,
        "note": site.note,
        "allowed_at": site.allowed_at.isoformat(),
    }


# ---------- 抓正文 ----------


class _PageText(HTMLParser):
    """从网页里取出能读的文字：脚本、样式不要，块和块之间换一行，标题单独留出来。"""

    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
    BLOCK = {
        "p",
        "div",
        "br",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "tr",
        "section",
        "article",
        "blockquote",
        "td",
        "dd",
        "dt",
        "pre",
        "ul",
        "ol",
        "table",
        "header",
        "footer",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.in_title = False
        self.title = ""
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self.in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.skip or not data:
            return
        if self.in_title:
            self.title += data
        else:
            self.parts.append(data)


def page_text(html: str) -> tuple[str, str]:
    """网页的源码变成能读的文字：(标题, 正文)。同一行连着重复的只留一遍。"""
    parser = _PageText()
    try:
        parser.feed(html[:MAX_PAGE])
    except Exception:  # 网页写得再乱也不能让抓取失败：拿到多少算多少
        pass
    lines: list[str] = []
    for raw in "".join(parser.parts).split("\n"):
        line = " ".join(raw.split())
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    return " ".join(parser.title.split())[:200], "\n".join(lines)[:MAX_TEXT]


async def fetch_text(url: str, *, allow: Callable[[str], bool]) -> tuple[str, str]:
    """从白名单里的站点抓一页的文字。跳转的每一跳都得还在白名单里；不是网页的不要。"""
    async with httpx.AsyncClient(
        timeout=15, follow_redirects=False, headers={"User-Agent": AGENT}
    ) as client:
        for _ in range(4):
            if not allow(url):
                raise ExtensionError("这个链接不在白名单里")
            try:
                async with client.stream("GET", url) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        target = response.headers.get("location", "")
                        url = urljoin(url, target)
                        continue
                    if response.status_code != 200:
                        raise ExtensionError(f"这个页面打不开（{response.status_code}）")
                    kind = response.headers.get("content-type", "").lower()
                    if "html" not in kind and "text/plain" not in kind:
                        raise ExtensionError("这个链接不是网页，抓不了正文")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) >= MAX_PAGE:
                            break
            except httpx.HTTPError as error:
                # 家长看的是一句话，不是 ConnectTimeout 这样的词。
                raise ExtensionError(
                    "没能连上这个站点：可能是网络不通，或者这个网站不让程序读"
                ) from error
            charset = response.charset_encoding or "utf-8"
            return page_text(bytes(body).decode(charset, errors="replace"))
    raise ExtensionError("这个链接跳来跳去，抓不了")


async def digest(runtime: Runtime, db: Session, item: ExtensionItem) -> ExtensionItem:
    """抓正文，请推荐员写中文摘要、挂知识点。家长已经写过的摘要、挂过的知识点不动。

    知识点清单只给这一科的：几科的知识点一起给，又长又容易挂错科。
    这是对着公共的库做的，不属于哪个孩子，所以不记进哪个孩子的决策日志；调用的用量照常记。
    """
    if not item.text:
        _, item.text = await fetch_text(item.url, allow=lambda url: allowed(db, url))
        # 先把正文提交掉再去调模型：手里攥着一笔没提交的写入，调用记录就写不进库。
        db.commit()
    subject = item.subject if item.subject in subject_book.known() else "math"
    # 这一科的全部知识点，照课本顺序。
    kps = [
        (row.id, row.name)
        for row in kb.by_textbook(
            db.scalars(select(KnowledgePoint).where(KnowledgePoint.subject == subject)).all()
        )
    ]
    pack = subject_book.pack(subject)
    outcome = await invoke(
        runtime.provider,
        digest_request(
            pack,
            title=item.title,
            url=item.url,
            text=item.text[:DIGEST_CHARS],
            knowledge_points=kps,
        ),
        student_id=None,  # type: ignore[arg-type]
        log=None,
        fallback=Fallback(
            ExtensionDigest(summary=item.summary, kp_ids=list(item.kp_ids), kind=item.kind),
            "推荐员没回上来，摘要没有写",
        ),
        sleep=runtime.sleep,
    )
    checked, changes = check_extension_digest(outcome.value, kp_ids={kp_id for kp_id, _ in kps})
    final = outcome.finalise(checked, changes)
    if not item.summary:
        item.summary = final.summary
    if not item.kp_ids:
        item.kp_ids = list(final.kp_ids)
    if item.kind == "article" and checked.kind != "article":
        item.kind = checked.kind
    db.commit()
    db.refresh(item)
    return item


# ---------- 推荐员 ----------
# 推荐员：从拓展库里给孩子挑课外内容。

SHORTLIST = 6  # 代码先筛出这么多候选给模型
NEAR = 0.15  # 标题和摘要跟话题有多像才进候选
WEEK_STATUS_WORDS = {"pending": "还没看", "opened": "点开过", "dismissed": "不感兴趣"}


def interests(db: Session, student_id: int) -> list[str]:
    """兴趣画像里记下的：他在探索里对什么着迷。新的在前。"""
    return [
        item.text for item in memory.visible(db, student_id=student_id, kinds=[MemoryKind.INTEREST])
    ][:8]


def notes(db: Session, student: Student, *, topic: str = "", subject: str = "") -> str:
    """推荐员知道的学生情况：年级、正在学什么、对什么着迷、这次想知道什么。

    说了 subject（为探索里的一个话题挑）就只说这一科正在学什么；不说就这个孩子学的每一科都说。
    """
    lines = [f"{grade_label(student.grade)}的学生。"]
    learned = [subject] if subject else subject_book.of_student(db, student)
    current = []
    for subject_id in learned:
        learning = progress.current_kps(db, student, subject=subject_id)
        names = [kb.kp_name(db, kp_id) for kp_id in learning]
        if names:
            where = f"{subject_book.name(subject_id)}：" if len(learned) > 1 else ""
            current.append(f"{where}{'、'.join(names[:6])}")
    if current:
        lines.append("正在学：" + "；".join(current))
    liked = interests(db, student.id)
    if liked:
        lines.append("他最近的兴趣：" + "；".join(liked))
    elif topic:
        lines.append("以前没有记下过他的兴趣，这可能是他第一次来探索。")
    if topic:
        lines.append(f"这次他想知道：{topic}")
    return "\n".join(lines)


def _likeness(row: ExtensionItem, words: set[str]) -> float:
    """一条材料的标题和摘要，盖住了这个话题的多少成分。"""
    if not words:
        return 0.0
    return len(bigrams(f"{row.title} {row.summary}") & words) / len(words)


# 问句里的套话，不算“讲的是同一件事”的证据：“为什么”“什么”哪个问题里都有。
# 实测“为什么 0 的阶乘等于 1”就是这样和《圆周率为什么算不尽》对上了。
QUESTION_WORDS = re.compile(
    r"为什么|是什么|是多少|什么|怎么|怎样|如何|到底|是否|请问|能不能|会不会|有没有|[的吗呢啊吧把是的了]"
)


def topic_words(hint: str) -> set[str]:
    """一个话题里实打实的成分：去掉问句的套话以后的二元组。"""
    return bigrams(QUESTION_WORDS.sub(" ", hint.lower())) if hint else set()


def shortlist(
    db: Session,
    *,
    kp_ids: list[str] = (),
    hint: str = "",
    exclude: tuple[int, ...] = (),
    strict: bool = False,
) -> list[ExtensionItem]:
    """代码先筛候选：挂的知识点对得上的；不够的话，再看标题和摘要像不像这个话题。

    strict 是为一个具体的问题挑（探索的时候）：光挂同一个知识点不算，
    标题和摘要还得和这个问题沾得上。“实数的概念”这样的知识点太大，
    只凭它推荐，会把不相干的材料硬塞给孩子。
    """
    rows = [row for row in approved(db) if row.id not in exclude]
    wanted = set(kp_ids)
    hit = [row for row in rows if wanted & set(row.kp_ids)]
    words = topic_words(hint)
    if strict:
        hit = [row for row in hit if _likeness(row, words) >= NEAR]
    if len(hit) < SHORTLIST and words:
        near = sorted(
            (row for row in rows if row not in hit), key=lambda row: -_likeness(row, words)
        )
        hit += [row for row in near if _likeness(row, words) >= NEAR]
    return hit[:SHORTLIST]


def listing(db: Session, rows: list[ExtensionItem]) -> str:
    """给推荐员看的候选：一条一行，前面是库里的编号。"""
    lines = []
    for row in rows:
        names = "、".join(kb.kp_name(db, kp_id) for kp_id in row.kp_ids) or "没挂知识点"
        lines.append(
            f"{row.id}：{row.title}（{KIND_WORDS.get(row.kind, row.kind)}，{names}，"
            f"授权：{row.license_tag or '没登记'}）{row.summary or '（还没写摘要）'}"
        )
    return "\n".join(lines)


def _pick(db: Session, row: ExtensionItem, reason: str) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "url": row.url,
        "reason": reason,
        "kp_ids": list(row.kp_ids),
        "license_tag": row.license_tag,
        "opened": False,
    }


async def pick(
    runtime: Runtime,
    db: Session,
    *,
    student: Student,
    session_id: int | None,
    hint: str,
    kp_ids: list[str] = (),
    exclude: tuple[int, ...] = (),
    rows: list[ExtensionItem] | None = None,
    strict: bool = False,
    subject: str = "",
) -> list[dict]:
    """请推荐员在候选里挑。候选是空的就不叫模型：库里没有合适的，直说。

    rows 是调用方已经筛好的候选；不给就按知识点和话题现筛（strict 见 shortlist）。
    subject 是这次为哪一科挑：提示词照这一科的学科包取。
    """
    rows = (
        rows
        if rows is not None
        else shortlist(db, kp_ids=kp_ids, hint=hint, exclude=exclude, strict=strict)
    )
    if not rows:
        return []
    outcome = await invoke(
        runtime.provider,
        recommendation_request(
            subject_book.pack(subject or subject_book.of_student(db, student)[0]),
            student_notes=notes(db, student, topic=hint, subject=subject),
            catalogue=listing(db, rows),
        ),
        student_id=student.id,
        session_id=session_id,
        log=runtime.log,
        fallback=Fallback(
            Proposal(items=[], note="推荐员没回上来，这次不推荐"), "推荐员没回上来，这次不推荐"
        ),
        sleep=runtime.sleep,
    )
    final, changes = guards.check_recommendation(outcome.value, library=rows)
    outcome.finalise(final, changes)
    by_id = {row.id: row for row in rows}
    # 链接再验一遍：给孩子的只能出自白名单。
    return [
        _pick(db, by_id[item.id], item.reason)
        for item in final.items
        if allowed(db, by_id[item.id].url)
    ]


async def for_topic(
    runtime: Runtime, db: Session, *, student: Student, topic: ExploreTopic
) -> list[dict]:
    return await pick(
        runtime,
        db,
        student=student,
        session_id=topic.session_id,
        hint=topic.question,
        kp_ids=list(topic.kp_ids),
        subject=topic.subject,
        # 为一个具体的问题挑：只凭同一个知识点不够。
        strict=True,
    )


def week_row(db: Session, student_id: int, week_start: date) -> Recommendation | None:
    return db.scalars(
        select(Recommendation).where(
            Recommendation.student_id == student_id,
            Recommendation.week_start == week_start.isoformat(),
        )
    ).first()


def recommended_before(db: Session, student_id: int) -> tuple[int, ...]:
    """以前推荐过的材料的编号：挑过的不再挑。"""
    ids: set[int] = set()
    for row in db.scalars(
        select(Recommendation).where(Recommendation.student_id == student_id)
    ).all():
        ids.update(item.get("id") for item in row.items or [] if item.get("id"))
    return tuple(ids)


def week_candidates(db: Session, student: Student) -> list[ExtensionItem]:
    """这一周可以给他挑的候选：学校讲过的知识点对得上的（这个孩子学的每一科），或者和他记下的
    兴趣像的；挑过的不再挑。"""
    taught: set[str] = set()
    for subject in subject_book.of_student(db, student):
        taught |= progress.taught_kps(db, student, subject=subject) or set()
    return shortlist(
        db,
        kp_ids=sorted(taught),
        hint=" ".join(interests(db, student.id)),
        exclude=recommended_before(db, student.id),
    )


async def for_week(runtime: Runtime, db: Session, *, student_id: int, week_start: date) -> None:
    """这一周的课外推荐。一周只挑一次，挑过的材料不再挑；库里实在没有合适的，也记一笔，不反复问。"""
    student = db.get(Student, student_id)
    if student is None or week_row(db, student_id, week_start) is not None:
        return
    picks = await pick(
        runtime,
        db,
        student=student,
        session_id=None,
        hint=" ".join(interests(db, student_id)),
        rows=week_candidates(db, student),
    )
    note = (
        "" if picks else "拓展库里暂时没有和你的学习、兴趣对得上的材料。让家长在“拓展库”里加一些。"
    )
    db.add(
        Recommendation(
            student_id=student_id,
            week_start=week_start.isoformat(),
            items=picks,
            status="pending" if picks else "dismissed",
            feedback=note,
        )
    )
    db.commit()


def _shown(db: Session, row: Recommendation) -> dict:
    return {
        "id": row.id,
        "week_start": row.week_start,
        "status": row.status,
        "status_word": WEEK_STATUS_WORDS.get(row.status, row.status),
        "feedback": row.feedback,
        # 站点被移出白名单的，这一条不再给孩子看。
        "items": [item for item in row.items or [] if allowed(db, item.get("url", ""))],
    }


def week_view(db: Session, student_id: int, week_start: date) -> dict | None:
    row = week_row(db, student_id, week_start)
    return _shown(db, row) if row is not None else None


def open_item(db: Session, row: Recommendation, index: int) -> str:
    """孩子点开一条：记一笔，给出链接。链接不在白名单里的给不出去。"""
    items = [item for item in row.items or [] if allowed(db, item.get("url", ""))]
    if not 0 <= index < len(items):
        raise ExtensionError("没有这一条推荐")
    item = items[index]
    fresh = [dict(entry) for entry in row.items or []]
    for entry in fresh:
        if entry.get("id") == item.get("id"):
            entry["opened"] = True
    row.items = fresh
    row.status = "opened"
    library = db.get(ExtensionItem, item.get("id") or 0)
    if library is not None:
        library.times_opened += 1
    db.commit()
    return item["url"]


def dismiss(db: Session, row: Recommendation, *, note: str = "") -> None:
    row.status = "dismissed"
    row.feedback = note.strip()[:200]
    db.commit()


# 正在为哪些孩子挑这一周的推荐。一个孩子一周只挑一次，别重复叫模型。
_in_flight: set[tuple[int, str]] = set()


def in_flight(student_id: int, week_start: date) -> bool:
    return (student_id, week_start.isoformat()) in _in_flight


async def ensure_week(runtime: Runtime, db: Session, *, student_id: int, week_start: date) -> None:
    key = (student_id, week_start.isoformat())
    if key in _in_flight:
        return
    _in_flight.add(key)
    try:
        await for_week(runtime, db, student_id=student_id, week_start=week_start)
    finally:
        _in_flight.discard(key)


# ---------- 课外探索 ----------
# 课外探索：孩子带着一个好奇的问题来聊。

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
    picks = [pick for pick in topic.picks or [] if allowed(db, pick["url"])]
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
    outside = tuple(sorted({link for link in _LINK.findall(turn.reply) if not allowed(db, link)}))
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
        raise ExtensionError("这次探索的话题找不到了")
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
        picks = await for_topic(runtime, db, student=student, topic=topic)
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
                subject=practice.subject,
            )
        if topic is not None:
            topic.summary = note.summary
        finish_step(db, run, "note", note.model_dump())
        done["note"] = note.model_dump()
    if "finish" not in done:
        practice.status = SessionStatus.ENDED
        practice.ended_at = utcnow()
        practice.end_reason = run.context.get("reason", "student")
        practice.elapsed_seconds = active_time.close(practice, now=practice.ended_at)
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
        "picks": [pick for pick in topic.picks or [] if allowed(db, pick["url"])],
    }


def open_pick(db: Session, topic_id: int, index: int) -> str:
    """孩子点开一条材料：记一笔，给出链接。链接不在白名单里的给不出去。"""
    topic = db.get(ExploreTopic, topic_id)
    if topic is None:
        raise ExtensionError("没有这个话题")
    picks = [pick for pick in topic.picks or [] if allowed(db, pick["url"])]
    if not 0 <= index < len(picks):
        raise ExtensionError("没有这一条材料")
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
