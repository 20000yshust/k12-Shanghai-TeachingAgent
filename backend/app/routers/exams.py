# 作者: Niles Yang，商用必究
"""真题库的接口：题库里有哪些卷子、看一份卷子、这一科考点的频次和卷面的排法；
家长贴一份卷子的文字进来，切开看看、存进题库。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.exams import ingest, loader, patterns

exams_router = APIRouter(prefix="/api/exams", tags=["exams"])


def _known(draft: ingest.Draft) -> ingest.Draft:
    """填得不对的地方用一句人话说出来（页面原样显示）。"""
    wrong = ingest.whats_wrong(draft)
    if wrong:
        raise HTTPException(status_code=422, detail=wrong)
    return draft


@exams_router.post("/split")
def split(draft: ingest.Draft) -> dict:
    """贴进来的一份卷子切成什么样子。只看，不存。"""
    try:
        return ingest.preview(_known(draft))
    except ingest.IngestError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


@exams_router.post("/papers", status_code=201)
def add(draft: ingest.Draft) -> dict:
    """切开的卷子存进数据目录的 exams 文件夹。同一年同一科同一份，这份顶替原来的。"""
    try:
        paper = ingest.save(_known(draft))
    except ingest.IngestError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"卷子没存下（{str(error)[:80]}）") from None
    return {"file": ingest.file_name(paper), "paper": paper.shown()}


@exams_router.get("/catalogue")
def catalogue() -> dict:
    """题库里有哪些科、哪些年；家长自己放的卷子该放在哪个文件夹；哪些文件读不出来。"""
    return {
        "groups": loader.catalogue(),
        "folder": str(loader.dump_dir()),
        "problems": loader.problems(),
    }


@exams_router.get("/paper")
def paper(
    subject: str = Query(default="math", max_length=20),
    stage: str = Query(default="中考", max_length=4),
    year: int = Query(ge=2010, le=2100),
    season: str = Query(default="", max_length=4),
) -> dict:
    """题库里的一份卷子：卷头、各大题、每道题（考点、题干、答案）。"""
    found = loader.find(subject, stage, year, season)
    if found is None:
        raise HTTPException(status_code=404, detail="题库里没有这份卷子")
    return found.shown()


@exams_router.get("/patterns")
def rules(
    subject: str = Query(default="math", max_length=20),
    stage: str = Query(default="中考", max_length=4),
) -> dict:
    """这一科这个学段的规律：题库里有哪些卷子、考点考过几回、历年卷面每一处常考什么。"""
    return patterns.shown(patterns.examine(subject, stage), patterns.notes(subject, stage))
