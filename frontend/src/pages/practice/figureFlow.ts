// 作者: Niles Yang，商用必究
import type { MouseEvent } from "react";
import type { Item, Turn } from "../../types";

type Figure = NonNullable<Item["figure"]>;

/** 一张图画到哪儿：question 是题目图；数字是解答图画到第几步。 */
export type FigureState = "question" | number;

/** 这道题的图从哪里取：题库那道题上，还是题目卡上（解题辅导，学生自己带来的题）。 */
function source(figure: Figure): string {
  return figure.where === "item"
    ? `/api/items/${figure.item_id}`
    : `/api/questions/${figure.question_id}`;
}

export function figureUrl(figure: Figure, state: FigureState): string {
  const name = state === "question" ? "question" : `solution-${state}`;
  return `${source(figure)}/figures/${name}.svg`;
}

/** 参考解答里一步一张的图，地址的尾巴是 solution-3 这样的：换成“画到第几步”。 */
function stateOf(url: string, figure: Figure): FigureState {
  const found = /\/figures\/(question|solution(?:-(\d+))?)\.svg$/.exec(url);
  if (!found || found[1] === "question") return "question";
  // 没写第几步的是完整的图：画到最后一步。
  return found[2] ? Number(found[2]) : Math.max(1, figure.notes.length);
}

export type Row =
  | { kind: "turn"; turn: Turn }
  | { kind: "figure"; key: string; state: FigureState; from: number }
  | { kind: "waiting"; key: string };

/**
 * 对话记录排一遍：哪几句话后面跟着图。
 *
 * 图贴着讲到它的那句话，占的是对话内容的地方，对话框本身的大小不变：
 * - 解题辅导的题目图跟在教练第一句话后面（图还在后台画的时候，那个位置先写着“正在画”）；
 * - 他点了一级提示、这一级图上加了线的，教练这句提示后面紧跟画到那一步的图（他要提示的那句
 *   系统话里带着画到第几步，等教练把话说完再摆）；这一级没加线的不重复摆；
 * - 参考解答那一句自己一步一张图带着，这里不管。
 * 只管手上这道题上的话：以前那几道题的对话原样列着。
 */
export function withFigures(
  turns: Turn[],
  figure: Figure | null,
  itemId: number | null,
): Row[] {
  if (!figure || itemId === null)
    return turns.map((turn) => ({ kind: "turn", turn }));
  const rows: Row[] = [];
  const question =
    figure.state === "ready" &&
    figure.where === "item" &&
    (figure.need === "question" || figure.need === "both");
  let opened = false; // 教练在这道题上的第一句话排出去了没有
  let pending = 0; // 这一级提示画到第几步，等教练的话
  let drawn = 0; // 到这里为止，对话里摆过的图画到了第几步
  for (const turn of turns) {
    rows.push({ kind: "turn", turn });
    if (turn.item_id !== itemId) continue;
    if (!opened && turn.speaker === "coach") {
      opened = true;
      if (question)
        rows.push({
          kind: "figure",
          key: "question",
          state: "question",
          from: 0,
        });
      else if (figure.state !== "ready")
        rows.push({ kind: "waiting", key: "waiting" });
    }
    const meta = (turn.meta ?? {}) as { figure?: unknown };
    if (turn.kind === "note" && typeof meta.figure === "number") {
      pending = meta.figure;
      continue;
    }
    if (turn.kind === "solution") {
      pending = 0; // 参考解答自己带着图
      continue;
    }
    if (turn.speaker !== "coach") continue;
    if (pending > drawn) {
      rows.push({
        kind: "figure",
        key: `step-${pending}`,
        state: pending,
        from: drawn,
      });
      drawn = pending;
    }
    pending = 0;
  }
  return rows;
}

/** 参考解答里一步一张的图：点一下也盖住整页看大的。 */
export function figureClicked(
  event: MouseEvent<HTMLElement>,
  figure: Figure,
  open: (state: FigureState) => void,
): void {
  const target = event.target;
  if (
    target instanceof HTMLImageElement &&
    target.classList.contains("figure") &&
    target.src.includes("/figures/")
  ) {
    open(stateOf(target.src, figure));
  }
}
