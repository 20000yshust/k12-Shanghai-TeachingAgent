# 作者: Niles Yang，商用必究
"""配图这一路：请画图员写画法，程序照画法把图画出来，再把图挂到题目上。

画不出来不硬配：题目标了“如图”的打回重出（和没有图就写“如图”一样），只是解答配图的就不配。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.agents.roles import draftsman_request, figure_check_request
from app.agents.schemas import DraftQuestion
from app.db.models import Question
from app.figures import Figure, FigureError, build, render, straighten
from app.figures.markers import marker
from app.figures.prims import Built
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
    previous: Figure | None = None,
) -> tuple[Drawing | None, str]:
    """请画图员写画法，程序照着画。画成了返回 Drawing；画不成返回 None 和原因。

    画图员一律用高档（用户定的：正确性第一，速度第二）。最多两稿：程序画不出来（说的长度和点对不上、
    用了没有的符号）、解答图缺这少那，把原因告诉画图员，带着原因再试一回。画图员的小毛病（点摆反了、
    距离和角度写反、漏写对应解答的第几步……）程序自己收拾，不打回去。
    feedback 是上一稿的毛病：验题员说图和题目哪里对不上，或者上一回没画成的原因。
    figure_note 是题目原来带着的图的描述（解题辅导的题才有）。
    previous 是上一稿的画法（程序照它画过的那一份）。给了它，这一稿就是“照上一稿改”，不从头另画
    （见 roles.draftsman_request）。程序自己打回的也一样：被退回的那一稿和毛病一起留给下一稿改。
    改了多少记一笔（figure_revised）。叫它改、交上来的却和上一稿一模一样：毛病还在，不拿去麻烦验题员，
    再叫它改一回；还不改就算这一回没画成，由调用方决定要不要从头画。
    session_id 是哪次练习的；不挂在练习上的（练习卷、后台备题）是空。这里只拿编号用，不带会话。
    """
    trouble = feedback
    last = previous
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
                    previous=last,
                ),
                student_id=student_id,
                session_id=session_id,
                log=runtime.log,
                retries=1,
                sleep=runtime.sleep,
            )
        except LLMError as error:
            # 交不出画法（接口出错、连续几回格式不合格）：收工。
            return None, f"画图员没有交出画法：{describe_failure(error)}"
        try:
            built = build(outcome.value)
        except FigureError as error:
            trouble = _more(trouble, str(error))
            # 点摆错了的（摆在镜像那一边、距离和角度写反了）：程序换个写法试，图画得出来、
            # 说法都对得上就用摆正以后的，不退回去重画。
            fixed = straighten(outcome.value)
            if fixed is None:
                outcome.finalise(changes=[Change("figure_undrawn", trouble)])
                last = outcome.value  # 下一稿照这一稿改
                continue
            program, turned = fixed
            built = build(program)  # 摆正了，这一回画得出来
            changes = [Change("figure_straightened", "；".join(turned))]
        else:
            program, changes = outcome.value, []
        # 解答图里有一步没写对应解答的第几步：程序替它补上，不打回去重画。
        if placed := _seat(draft, program):
            program, where = placed
            built = build(program)
            changes.append(Change("figure_placed", "；".join(where)))
        if built.unchecked:
            changes.append(
                Change(
                    "fact_unchecked",
                    "画图员写的说法里有图上没有的点，核不了，没采纳："
                    + "、".join(built.unchecked)[:200],
                )
            )
        if built.reworded:
            changes.append(
                Change(
                    "fact_reworded",
                    "画图员写的角的说法里顶点写错了，换个顶点读正好对得上，按对得上的算："
                    + "、".join(built.reworded)[:200],
                )
            )
        if last is not None:
            changes.append(Change("figure_revised", _revised(last, program)))
        if lack := _lacking(draft, built):
            trouble = _more(trouble, lack)
            outcome.finalise(final=program, changes=[*changes, Change("figure_undrawn", lack)])
            last = program  # 下一稿照这一稿改
            continue
        if last is not None and last.model_dump() == program.model_dump():
            trouble = _more(trouble, UNCHANGED)
            outcome.finalise(final=program, changes=[*changes, Change("figure_undrawn", UNCHANGED)])
            continue
        outcome.finalise(final=program, changes=changes)
        return Drawing(program, draft.figure, built.shown, built.facts, built.steps), ""
    return None, trouble


UNCHANGED = "叫你照上一稿改，你交上来的和上一稿一模一样，上面说的毛病还在：要真的改"


def _more(trouble: str, more: str) -> str:
    """毛病的清单：新毛病接着旧毛病后面列，同一条不重复。"""
    if not trouble:
        return more
    return trouble if more in trouble else f"{trouble}\n还有：{more}"


def _revised(before: Figure, after: Figure) -> str:
    """照上一稿改的，改了多少：原来几样，原样留着几样、改了或新加了几样、去掉了几样。记进决策日志。"""
    old = Counter(_key(element) for element in (*before.draw, *before.aux))
    new = Counter(_key(element) for element in (*after.draw, *after.aux))
    kept = sum((old & new).values())
    added = sum((new - old).values())
    gone = sum((old - new).values())
    total = sum(old.values())
    return (
        f"上一稿 {total} 样，原样留着 {kept} 样，"
        f"改了或新加了 {added} 样，去掉了 {gone} 样；"
        f"点 {len(before.points)} 个改成 {len(after.points)} 个"
    )


def _key(element) -> str:
    return json.dumps(element.model_dump(), sort_keys=True, ensure_ascii=False)


def _lacking(draft: DraftQuestion, built: Built) -> str:
    """要的是解答图，可画法里解答图缺这少那：回给画图员看的话；不缺回空串。

    真实模型上出过：低档的画图员只画题目图，aux 留空。图和题目对得上，程序和验题员都挑不出毛病，
    可解答里就没有一步文字一步图了。
    """
    if draft.figure not in ("solution", "both"):
        return ""
    count = len(draft.solution_steps)
    if not count:
        return ""
    if not built.steps:
        return (
            "要的是解答图，可 aux 里一步都没有：把解答时加上的线（辅助线、角记号、标出来的数）"
            "按解答的步骤写进 aux，至少一步，每一样写 step、why，还有 at"
        )
    lost = [
        number
        for number, answer in enumerate(built.ats, 1)
        if answer is None or not 1 <= answer <= count
    ]
    if lost:
        which = "、".join(f"第 {number} 步" for number in lost)
        return (
            f"解答图的{which}没写 at，或者 at 不在 1 到 {count} 之间："
            "at 是这一步对应解答的第几步（解答里那一行的编号），"
            "页面上那一步的文字后面就摆这一步的图"
        )
    return ""


def _seat(draft: DraftQuestion, program: Figure) -> tuple[Figure, list[str]] | None:
    """解答图里有一步没写 at（对应解答的第几步）：程序替它补上。照前面最近一步的位置，前面没有
    就照后面的；写得超出解答步数的，摆在最后一步后面。回补过以后的画法和补了什么；不用补回 None。

    真实模型上高档画一道十步的题，两回都是十四步里漏了一步的 at，其余全对，就为这个重画了
    五六分钟。一步 at 都没写的补不了（回 None，照旧带着原因打回）。
    """
    count = len(draft.solution_steps)
    if draft.figure not in ("solution", "both") or not count:
        return None
    steps = sorted({element.step for element in program.aux if element.step})
    written: dict[int, int] = {}
    for element in program.aux:
        if element.step and element.at is not None and element.at >= 1:
            written.setdefault(element.step, element.at)
    if not written:
        return None
    seats = {step: min(at, count) for step, at in written.items()}
    notes: list[str] = []
    for number, step in enumerate(steps, 1):
        if step in written:
            if written[step] > count:
                notes.append(
                    f"解答图的第 {number} 步把 at 写成了 {written[step]}，解答只有 {count} 步，"
                    f"摆在解答第 {count} 步后面"
                )
            continue
        before = [seats[other] for other in steps[: number - 1] if other in seats]
        after = [seats[other] for other in steps[number:] if other in seats]
        seats[step] = before[-1] if before else after[0]
        notes.append(f"解答图的第 {number} 步没写 at，摆在解答第 {seats[step]} 步后面")
    if not notes:
        return None
    aux = [
        element.model_copy(update={"at": seats[element.step]})
        if element.step in seats and element.at != seats[element.step]
        else element
        for element in program.aux
    ]
    return program.model_copy(update={"aux": aux}), notes


def note(drawing: Drawing, *, original: bool = False) -> str:
    """给验题员看的配图清单：它看不到图，照这份清单核对图和题目对不对得上。

    original：题目原来的图在学生拍的照片里（照片带不进对话），应用照着重画了一张当底，
    不单独摆出来。
    """
    lines = ["## 这道题的配图", "应用给这道题画了图，学生看得到，你看不到。下面是图的文字清单。"]
    if drawing.need in ("question", "both"):
        lines.append(f"题目图里画了：{drawing.shown}")
    elif original:
        lines.append(
            f"题目原来的图在学生拍的照片里，应用照着重画了一张当底，不单独摆出来：{drawing.shown}"
        )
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


async def _figure_problem(
    runtime: Runtime,
    pack,
    *,
    stem: str,
    figure_note: str,
    held: Drawing,
    student_id: int,
    session_id: int,
) -> tuple[str, str]:
    """请验题员核对一张画好的图。回 (对不上的地方, 没能核对的原因)，都是空串就是对得上。"""
    try:
        outcome = await invoke(
            runtime.provider,
            figure_check_request(
                pack,
                stem=stem,
                figure_note=figure_note,
                figure=note(held, original=bool(figure_note)),
            ),
            student_id=student_id,
            session_id=session_id,
            log=runtime.log,
            sleep=runtime.sleep,
        )
    except LLMError as error:
        return "", f"画好了，可是验题员没能核对：{describe_failure(error)}"
    problem = outcome.value.figure_problem.strip()
    outcome.finalise(changes=[] if not problem else [Change("figure_problem", problem[:300])])
    return problem, ""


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

    画图、核对都用高档：用户定的，正确性第一、速度第二。图在后台画，孩子和教练照常聊，没人等它。
    一回最多两稿；画不出来，或者验题员说对不上，带着原因再来一回（最多也是两稿）；
    还不行就不出图：宁可没有图，不能给错的图。画不出来不硬配。返回画成了的图，或者 None 和原因。

    验题员说对不上的，第二回照第一回那一稿改，不从头另画（用户定的，2026-12-15）：上一稿和验题员的
    意见一起给画图员，它只改说错的那一处。改不动（交上来一模一样、改完画不出来）就不出图，
    和以前两回都对不上一样。
    """
    draft = DraftQuestion(
        stem=stem,
        solution_steps=solution_steps,
        final_answer=final_answer,
        figure=need,  # type: ignore[arg-type]
    )

    trouble, why = "", ""
    previous: Figure | None = None  # 要照着改的那一稿
    for _ in range(2):
        held, why = await draw(
            runtime,
            pack,
            draft,
            student_id=student_id,
            session_id=session_id,
            feedback=trouble,
            figure_note=figure_note,
            previous=previous,
        )
        if held is None:
            trouble, why = f"上一回没画成，毛病在这里：{why}", why
            previous = None  # 没有画得出来的稿子可改：下一回从头画
            continue
        problem, failed = await _figure_problem(
            runtime,
            pack,
            stem=stem,
            figure_note=figure_note,
            held=held,
            student_id=student_id,
            session_id=session_id,
        )
        if failed:
            return None, failed
        if not problem:
            return held, ""
        trouble = why = f"验题员说图和题目对不上：{problem}"
        previous = held.program  # 下一回照这一稿改
    return None, why
