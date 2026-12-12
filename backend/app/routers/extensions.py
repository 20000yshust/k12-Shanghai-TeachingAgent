from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.db.models import ExtensionItem
from app.deps import get_container, get_db
from app.harness import extensions
from app.routers.support import perform  # noqa: F401  (保持和其他路由一样的引入顺序)
from app.schemas import (
    ExtensionEditIn,
    ExtensionItemIn,
    RetireIn,
    SiteIn,
)

router = APIRouter(prefix="/api/extensions", tags=["extensions"])


def _item(db: Session, item_id: int) -> ExtensionItem:
    item = db.get(ExtensionItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="库里没有这条材料")
    return item


def _try(work):
    try:
        return work()
    except extensions.ExtensionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@router.get("/sites")
def list_sites(db: Session = Depends(get_db)) -> list[dict]:
    """白名单：家长允许孩子看的站点。"""
    return [extensions.site_view(site) for site in extensions.sites(db)]


@router.post("/sites", status_code=status.HTTP_201_CREATED)
def add_site(payload: SiteIn, db: Session = Depends(get_db)) -> dict:
    return _try(lambda: extensions.site_view(extensions.add_site(db, **payload.model_dump())))


@router.delete("/sites/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_site(site_id: int, db: Session = Depends(get_db)) -> None:
    _try(lambda: extensions.remove_site(db, site_id))


@router.get("/items")
def list_items(
    db: Session = Depends(get_db), status_filter: str = Query(default="", alias="status")
) -> list[dict]:
    """拓展库里的材料，新的在前。不说状态就都要。"""
    return [extensions.to_view(db, item) for item in extensions.items(db, status=status_filter)]


@router.post("/items", status_code=status.HTTP_201_CREATED)
def register(payload: ExtensionItemIn, db: Session = Depends(get_db)) -> dict:
    """登记一条材料。站点要先在白名单里。登记了还不能推荐，等家长抽检。"""
    return _try(lambda: extensions.to_view(db, extensions.register(db, **payload.model_dump())))


@router.patch("/items/{item_id}")
def edit(item_id: int, payload: ExtensionEditIn, db: Session = Depends(get_db)) -> dict:
    return _try(
        lambda: extensions.to_view(
            db, extensions.edit(db, _item(db, item_id), **payload.model_dump(exclude_unset=True))
        )
    )


@router.post("/items/{item_id}/digest")
async def write_digest(item_id: int, request: Request) -> dict:
    """抓这一条的正文，请推荐员写中文摘要、挂知识点。家长已经写过的不动。"""
    container = get_container(request)
    with container.db.session() as db:
        item = _item(db, item_id)
        try:
            item = await extensions.digest(container.get_engine().runtime, db, item)
        except extensions.ExtensionError as error:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
        return extensions.to_view(db, item)


@router.post("/items/{item_id}/approve")
def approve(item_id: int, db: Session = Depends(get_db)) -> dict:
    """家长抽检过：以后推荐员可以挑它。"""
    return _try(lambda: extensions.to_view(db, extensions.approve(db, _item(db, item_id))))


@router.post("/items/{item_id}/retire")
def retire(item_id: int, payload: RetireIn, db: Session = Depends(get_db)) -> dict:
    return extensions.to_view(db, extensions.retire(db, _item(db, item_id), note=payload.reason))


@router.get("/catalogue")
def catalogue(
    db: Session = Depends(get_db), kp_id: str = Query(default="", max_length=20)
) -> list[dict]:
    """可以推荐的材料。给孩子看的，所以只给抽检过、站点还在白名单里的。"""
    rows = extensions.approved(db)
    if kp_id:
        rows = [row for row in rows if kp_id in row.kp_ids]
    return [extensions.to_view(db, row) for row in rows]
