"""拓展库：孩子课外可以看的材料。

给孩子的链接只能出自家长定的白名单。家长登记一条材料（登记授权、挂知识点、写摘要），抽检过了，
推荐员才能挑；库里没有合适的，推荐员就直说。这里存的是公共内容，不带任何孩子的东西。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.roles import digest_request
from app.agents.schemas import ExtensionDigest
from app.db.models import ExtensionItem, ExtensionSite, ExtensionStatus, KnowledgePoint
from app.harness import subjects as subject_book
from app.harness.guards import check_extension_digest
from app.harness.invoke import Fallback, invoke
from app.harness.runtime import Runtime
from app.kb import store as kb
from app.llm.usage import utcnow

KINDS = ("article", "video", "simulation")
KIND_WORDS = {"article": "文章", "video": "视频", "simulation": "小仿真"}
STATUS_WORDS = {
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
        "status_word": STATUS_WORDS.get(item.status, item.status),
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
