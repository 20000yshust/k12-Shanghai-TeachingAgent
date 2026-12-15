# 作者: Niles Yang，商用必究
"""课外：拓展库、探索、每周推荐。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app import dates
from app.container import Container, get_container, get_db
from app.db.models import ExploreTopic, ExtensionItem, Recommendation, Student
from app.harness import explore
from app.schemas import ExtensionEditIn, ExtensionItemIn, NoteIn, PickIn, RetireIn, SiteIn

# ---------- 拓展库 ----------
# 拓展库：家长定白名单、登记材料、抽检。

extensions_router = APIRouter(prefix="/api/extensions", tags=["extensions"])


def _item(db: Session, item_id: int) -> ExtensionItem:
    item = db.get(ExtensionItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="库里没有这条材料")
    return item


def _try(work):
    try:
        return work()
    except explore.ExtensionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@extensions_router.get("/sites")
def list_sites(db: Session = Depends(get_db)) -> list[dict]:
    """白名单：家长允许孩子看的站点。"""
    return [explore.site_view(site) for site in explore.sites(db)]


@extensions_router.post("/sites", status_code=status.HTTP_201_CREATED)
def add_site(payload: SiteIn, db: Session = Depends(get_db)) -> dict:
    return _try(lambda: explore.site_view(explore.add_site(db, **payload.model_dump())))


@extensions_router.delete("/sites/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_site(site_id: int, db: Session = Depends(get_db)) -> None:
    _try(lambda: explore.remove_site(db, site_id))


@extensions_router.get("/items")
def list_items(
    db: Session = Depends(get_db), status_filter: str = Query(default="", alias="status")
) -> list[dict]:
    """拓展库里的材料，新的在前。不说状态就都要。"""
    return [explore.to_view(db, item) for item in explore.items(db, status=status_filter)]


@extensions_router.post("/items", status_code=status.HTTP_201_CREATED)
def register(payload: ExtensionItemIn, db: Session = Depends(get_db)) -> dict:
    """登记一条材料。站点要先在白名单里。登记了还不能推荐，等家长抽检。"""
    return _try(lambda: explore.to_view(db, explore.register(db, **payload.model_dump())))


@extensions_router.patch("/items/{item_id}")
def edit(item_id: int, payload: ExtensionEditIn, db: Session = Depends(get_db)) -> dict:
    return _try(
        lambda: explore.to_view(
            db, explore.edit(db, _item(db, item_id), **payload.model_dump(exclude_unset=True))
        )
    )


@extensions_router.post("/items/{item_id}/digest")
async def write_digest(item_id: int, request: Request) -> dict:
    """抓这一条的正文，请推荐员写中文摘要、挂知识点。家长已经写过的不动。"""
    container = get_container(request)
    with container.db.session() as db:
        item = _item(db, item_id)
        try:
            item = await explore.digest(container.get_engine().runtime, db, item)
        except explore.ExtensionError as error:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
        return explore.to_view(db, item)


@extensions_router.post("/items/{item_id}/approve")
def approve(item_id: int, db: Session = Depends(get_db)) -> dict:
    """家长抽检过：以后推荐员可以挑它。"""
    return _try(lambda: explore.to_view(db, explore.approve(db, _item(db, item_id))))


@extensions_router.post("/items/{item_id}/retire")
def retire(item_id: int, payload: RetireIn, db: Session = Depends(get_db)) -> dict:
    return explore.to_view(db, explore.retire(db, _item(db, item_id), note=payload.reason))


@extensions_router.get("/catalogue")
def catalogue(
    db: Session = Depends(get_db), kp_id: str = Query(default="", max_length=20)
) -> list[dict]:
    """可以推荐的材料。给孩子看的，所以只给抽检过、站点还在白名单里的。"""
    rows = explore.approved(db)
    if kp_id:
        rows = [row for row in rows if kp_id in row.kp_ids]
    return [explore.to_view(db, row) for row in rows]


# ---------- 探索 ----------
# 探索：孩子探索过的话题，点开一条材料。

explore_router = APIRouter(prefix="/api", tags=["explore"])


@explore_router.get("/students/{student_id}/explore")
def topics(student_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """这个孩子探索过的话题，挂在知识地图上用。"""
    if db.get(Student, student_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    return explore.topics(db, student_id)


@explore_router.post("/explore/{topic_id}/open")
def open_pick(topic_id: int, payload: PickIn, db: Session = Depends(get_db)) -> dict:
    """孩子点开一条推荐的材料：给出链接。链接只能出自家长的白名单。"""
    if db.get(ExploreTopic, topic_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个话题")
    try:
        return {"url": explore.open_pick(db, topic_id, payload.index)}
    except explore.ExtensionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


# ---------- 每周推荐 ----------
# 每周推荐：这一周的课外推荐，点开或者不感兴趣。

recommendations_router = APIRouter(prefix="/api", tags=["recommendations"])


def _row(db: Session, row_id: int) -> Recommendation:
    row = db.get(Recommendation, row_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这一周的推荐")
    return row


@recommendations_router.get("/students/{student_id}/recommendations")
async def of_week(student_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    """这一周的课外推荐。还没有的，放后台去挑，下一次来读就有了；库里没有可推荐的就直说。"""
    student = db.get(Student, student_id)
    if student is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有这个学生档案")
    monday = dates.week_start(dates.today())
    if explore.week_row(db, student_id, monday) is None and not explore.in_flight(
        student_id, monday
    ):
        if explore.week_candidates(db, student):
            container: Container = get_container(request)
            engine = container.get_engine()

            async def pick_week() -> None:
                with container.db.session() as session:
                    await explore.ensure_week(
                        engine.runtime, session, student_id=student_id, week_start=monday
                    )

            if container.inline_actions:
                await pick_week()
            else:
                engine.launch(pick_week())
        else:
            return {"week_start": monday.isoformat(), "current": None, "empty_library": True}
    return {
        "week_start": monday.isoformat(),
        "current": explore.week_view(db, student_id, monday),
        "empty_library": False,
    }


@recommendations_router.post("/recommendations/{row_id}/open")
def open_item(row_id: int, payload: PickIn, db: Session = Depends(get_db)) -> dict:
    """孩子点开一条：给出链接，记一笔。"""
    try:
        return {"url": explore.open_item(db, _row(db, row_id), payload.index)}
    except explore.ExtensionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@recommendations_router.post("/recommendations/{row_id}/dismiss")
def give_up(row_id: int, payload: NoteIn | None, db: Session = Depends(get_db)) -> dict:
    """不感兴趣。记一笔，以后挑的时候参考。"""
    row = _row(db, row_id)
    explore.dismiss(db, row, note=payload.note if payload else "")
    return explore.week_view(db, row.student_id, dates.parse(row.week_start)) or {}


# main.py 整段接上。
ROUTERS = (extensions_router, explore_router, recommendations_router)
