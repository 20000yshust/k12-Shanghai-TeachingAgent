"""配图这一路：请画图员写画法，程序照画法把图画出来，再把图挂到题目上。

画不出来不硬配：题目标了“如图”的打回重出（和没有图就写“如图”一样），只是解答配图的就不配。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.agents.roles import draftsman_request, figure_check_request
from app.agents.schemas import DraftQuestion
from app.db.models import Question
from app.figures import Figure, FigureError, build, render
from app.figures.markers import marker
from app.harness.guards import HINT_LEVELS
from app.harness.invoke import Change, Runtime, describe_failure, invoke
from app.llm.types import LLMError


@dataclass(frozen=True)
class Drawing:
    """画成了的一张图：画图员写的画法，和程序照它算出来的清单。"""

    program: Figure
    need: str  # 出题员要的：question、solution、both
    shown: str  # 题目图里画了什么
    facts: list[str]  # 程序量出来的长度、角度
    steps: list[str]  # 解答图每一步做了什么


async def draw(
    runtime: Runtime,
    pack,
    draft: DraftQuestion,
    *,
    student_id: int,
    session_id: int | None,
    feedback: str = "",
    figure_note: str = "",
) -> tuple[Drawing | None, str]:
    """请画图员写画法，程序照着画。画成了返回 Drawing；画不成返回 None 和原因。

    程序画不出来（说的长度和点对不上、用了没有的符号）把原因告诉画图员，再试一回。
    feedback 是上一稿的毛病：验题员说图和题目哪里对不上。
    figure_note 是题目原来带着的图的描述（解题辅导的题才有）。
    session_id 是哪次练习的；不挂在练习上的（练习卷、后台备题）是空。这里只拿编号用，不带会话。
    """
    trouble = feedback
    for _ in range(2):
        try:
            outcome = await invoke(
                runtime.provider,
                draftsman_request(
                    pack,
                    stem=draft.stem,
                    solution="\n".join(draft.solution_steps),
                    need=draft.figure,
                    feedback=trouble,
                    figure_note=figure_note,
                ),
                student_id=student_id,
                session_id=session_id,
                log=runtime.log,
                retries=1,
                sleep=runtime.sleep,
            )
        except LLMError as error:
            return None, f"画图员没有交出画法：{describe_failure(error)}"
        try:
            built = build(outcome.value)
        except FigureError as error:
            trouble = str(error)
            outcome.finalise(changes=[Change("figure_undrawn", trouble)])
            continue
        outcome.finalise()
        return Drawing(outcome.value, draft.figure, built.shown, built.facts, built.steps), ""
    return None, trouble


def note(drawing: Drawing) -> str:
    """给验题员看的配图清单：它看不到图，照这份清单核对图和题目对不对得上。"""
    lines = ["## 这道题的配图", "应用给这道题画了图，学生看得到，你看不到。下面是图的文字清单。"]
    if drawing.need in ("question", "both"):
        lines.append(f"题目图里画了：{drawing.shown}")
    else:
        lines.append("题目不带图（学生自己画）。解答图先画了题目里的图形。")
    if drawing.facts:
        lines.append("程序照画法量出来的：" + "、".join(drawing.facts))
    if drawing.steps:
        done = "；".join(f"{at}. {why}" for at, why in enumerate(drawing.steps, 1))
        lines.append(f"解答图分 {len(drawing.steps)} 步加上去的：{done}")
    lines.append(
        "做完之后对一下：图画的是不是题目说的那个图，标注对不对。"
        "对不上就在 figure_problem 里写明哪里对不上。"
    )
    return "\n".join(lines)


def hang(db: Session, question: Question) -> None:
    """进题库的题带上图：画法存进 figures 一栏，题干、解答的最后一步后面各加一行取图的记号。

    题目在出题流程里带着 drawing（见 pipelines.draft_and_verify），存下来拿到编号以后才挂得上。
    """
    held = getattr(question, "drawing", None)
    if held is None:
        return
    question.figures = {"program": held.program.model_dump(), "need": held.need}
    if held.need in ("question", "both"):
        question.stem = f"{question.stem.rstrip()}\n{marker(question.id, 'question')}"
    if held.need in ("solution", "both") and held.program.aux and question.solution_steps:
        question.solution_steps = [
            *question.solution_steps[:-1],
            f"{question.solution_steps[-1].rstrip()}\n{marker(question.id, 'solution')}",
        ]
    db.commit()


_NAMED = re.compile(r"^(question|solution|solution-(\d+))$")


def svg(question: Question | None, name: str) -> str | None:
    """题库里的题存着的图，画成 SVG。
    name 是 question、solution，或者 solution-3（解答图画到第 3 步）。
    """
    return svg_of((question.figures or {}) if question is not None else None, name)


def svg_of(stored: dict | None, name: str) -> str | None:
    """存着的画法（{"program": …}）画成 SVG。没有画法、名字不对的回 None。"""
    held = stored or {}
    found = _NAMED.match(name)
    if "program" not in held or found is None:
        return None
    upto = 0 if found.group(1) == "question" else None
    if found.group(2) is not None:
        upto = max(0, int(found.group(2)))
    try:
        # 画法是当初验过的；以后画图的程序改坏了，这里宁可不出图，也不出错页。
        return render(build(Figure.model_validate(held["program"])), upto=upto, title="配图")
    except FigureError:
        return None


def shown_steps(level: int, count: int) -> int:
    """点到第 level 级提示时，解答图画到第几步。

    按等级平均分。只有一步的，到第二级才出现：那一道线多半就是关键的一步，一级提示还只该提问。
    """
    if level <= 0 or count <= 0:
        return 0
    return min(count, round(level * count / (HINT_LEVELS - 1)))


def _kept(db: Session, item) -> dict | None:
    """存着的画法原样：题库那道题上的，或者题目卡上的（解题辅导）。没有这道题回 None。"""
    if item is None:
        return None
    if item.question_id:
        question = db.get(Question, item.question_id)
        return (question.figures if question is not None else None) or {}
    return item.figures or {}


def stored(db: Session, item) -> dict | None:
    """这道题上存的画法。练习、练习卷、错题复习的题看题库那道题；解题辅导的题（学生自己带来的）
    看题目卡。还在画、画失败了、画法存坏了的，都当没有。"""
    held = _kept(db, item)
    if held is None or held.get("status", "ready") != "ready" or "program" not in held:
        return None
    try:
        build(Figure.model_validate(held["program"]))
    except FigureError:
        return None
    return held


@dataclass(frozen=True)
class Held:
    """一道题上存着的、画得出来的画法。"""

    need: str  # question、solution、both
    shown: str  # 题目图里画了什么
    steps: list[str]  # 解答图每一步做了什么
    ats: list[int | None] = field(default_factory=list)  # 每一步对应解答的第几步；没写的是 None


def of_item(db: Session, item) -> Held | None:
    """这道题的图：要的哪种图、解答图分几步加线、每一步做了什么。
    没有图（或者画法存坏了）返回 None。
    """
    held = stored(db, item)
    if held is None:
        return None
    try:
        built = build(Figure.model_validate(held["program"]))
    except FigureError:
        return None
    need = held.get("need", "")
    if need not in ("solution", "both"):
        return Held(need, built.shown, [], [])
    return Held(need, built.shown, list(built.steps), list(built.ats))


async def for_own_question(
    runtime: Runtime,
    pack,
    *,
    stem: str,
    solution_steps: list[str],
    final_answer: str,
    need: str,
    figure_note: str,
    student_id: int,
    session_id: int,
) -> tuple[Drawing | None, str]:
    """解题辅导：给学生带来的一道题画讲解用的图，画完叫验题员对着题目核一遍。

    核对不过，带着意见重画一次；再不过就不出图：宁可没有图，不能给错的图。
    画不出来不硬配。返回画成了的图，或者 None 和原因。
    """
    draft = DraftQuestion(
        stem=stem,
        solution_steps=solution_steps,
        final_answer=final_answer,
        figure=need,  # type: ignore[arg-type]
    )
    trouble = ""
    for _ in range(2):
        held, trouble = await draw(
            runtime,
            pack,
            draft,
            student_id=student_id,
            session_id=session_id,
            feedback=trouble,
            figure_note=figure_note,
        )
        if held is None:
            return None, trouble
        try:
            outcome = await invoke(
                runtime.provider,
                figure_check_request(pack, stem=stem, figure_note=figure_note, figure=note(held)),
                student_id=student_id,
                session_id=session_id,
                log=runtime.log,
                sleep=runtime.sleep,
            )
        except LLMError as error:
            return None, f"画好了，可是验题员没能核对：{describe_failure(error)}"
        problem = outcome.value.figure_problem.strip()
        outcome.finalise(changes=[] if not problem else [Change("figure_problem", problem[:300])])
        if not problem:
            return held, ""
        trouble = f"验题员说图和题目对不上：{problem}"
    return None, trouble
