// 作者: Niles Yang，商用必究
import { useEffect, useState, type RefObject } from "react";
import type { PageColumn, PlacedBox } from "../../types";

/** 拖框时上下沿离一条行间空白多近就算吸上去（页高的千分比）。 */
export const SNAP = 14;
/** 题目框最小多高，免得拖成一条线。 */
export const MIN_HEIGHT = 12;
/** 还不知道这一页分几栏时，先按这个范围画框。 */
export const DEFAULT_COLUMN: PageColumn = { x0: 50, x1: 950, gaps: [] };

const clamp = (value: number) => Math.min(1000, Math.max(0, value));
/** 夹在 0 到 1000 之间，再取整。框是拿鼠标位置换算成千分比来的，带着小数；
 *  后端要整数（千分之一以内也看不出差别），所以凡是拖出来的框，出口都过一遍这里。 */
const whole = (value: number) => Math.round(clamp(value));

export function columnAt(
  columns: PageColumn[] | null | undefined,
  x: number,
): PageColumn {
  return (
    columns?.find((column) => column.x0 <= x && x <= column.x1) ??
    columns?.[0] ??
    DEFAULT_COLUMN
  );
}

function snap(value: number, gaps: number[]): number {
  let best = value;
  let distance = SNAP;
  for (const gap of gaps) {
    const howFar = Math.abs(gap - value);
    if (howFar < distance) {
      distance = howFar;
      best = gap;
    }
  }
  return best;
}

/** 把拖动之后的框理顺：上下沿吸到最近的行间空白，太矮的撑到最小高度，四个数都取整。 */
export function tidyBox(box: number[], column: PageColumn | null): number[] {
  const [x0, rawTop, x1, rawBottom] = box.map(clamp);
  const gaps = column?.gaps ?? [];
  let top = snap(rawTop, gaps);
  let bottom = snap(rawBottom, gaps);
  if (bottom - top < MIN_HEIGHT) {
    if (top > 0 && rawTop - top >= bottom - rawBottom)
      top = bottom - MIN_HEIGHT;
    else bottom = top + MIN_HEIGHT;
  }
  return [x0, top, x1, bottom].map(whole);
}

/** 上下沿各挪到下一条（或上一条）行间空白上。挪不动就原样返回。 */
export function nudge(
  box: number[],
  edge: "top" | "bottom",
  direction: 1 | -1,
  column: PageColumn | null,
): number[] {
  const gaps = (column?.gaps ?? []).slice().sort((a, b) => a - b);
  const at = edge === "top" ? 1 : 3;
  const current = box[at];
  const next =
    direction > 0
      ? gaps.find((gap) => gap > current + 1)
      : [...gaps].reverse().find((gap) => gap < current - 1);
  if (next === undefined) return box;
  const moved = [...box];
  moved[at] = next;
  return tidyBox(moved, column);
}

/** 整个框上下挪。上沿离哪条行间空白最近就挪到哪条，下沿跟着挪，框的高度不变。四个数都取整。 */
export function moveBox(
  box: number[],
  delta: number,
  column: PageColumn | null,
): number[] {
  const gaps = column?.gaps ?? [];
  let best = delta;
  let distance = SNAP;
  for (const gap of gaps) {
    const howFar = Math.abs(gap - box[1] - delta);
    if (howFar < distance) {
      distance = howFar;
      best = gap - box[1];
    }
  }
  return [box[0], box[1] + best, box[2], box[3] + best].map(whole);
}

/** 在页面空白处拖出一个框：从哪拖到哪（千分比），左右按所在的那一栏。 */
export function drawBox(
  start: { x: number; y: number },
  end: { x: number; y: number },
  column: PageColumn | null,
): number[] {
  const left = Math.round((column?.x0 ?? DEFAULT_COLUMN.x0) + 6);
  const right = Math.round((column?.x1 ?? DEFAULT_COLUMN.x1) - 6);
  return tidyBox(
    [left, Math.min(start.y, end.y), right, Math.max(start.y, end.y)],
    column,
  );
}

/** 这道题在第几页上的框。没有就返回空。 */
export function boxOn(
  item: { boxes: PlacedBox[] },
  page: number,
): number[] | null {
  return item.boxes.find(([number]) => number === page)?.[1] ?? null;
}

/** 换掉这道题在某一页上的框；它在这一页原来没有框，就加上。 */
export function withBox(
  item: { boxes: PlacedBox[] },
  page: number,
  box: number[],
): PlacedBox[] {
  const rest = item.boxes.filter(([number]) => number !== page);
  return [...rest, [page, box] as PlacedBox].sort((a, b) => a[0] - b[0]);
}

/** 一个元素现在的宽度（像素）。窗口大小变了会跟着变。 */
export function useWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setWidth(element.getBoundingClientRect().width);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return width;
}

/** 窗口现在有多高。窗口大小变了会跟着变。 */
export function useViewportHeight() {
  const [height, setHeight] = useState(window.innerHeight);
  useEffect(() => {
    const measure = () => setHeight(window.innerHeight);
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, []);
  return height;
}

// 停在顶上的那一栏，除了缩略图还有上下别的东西要占的地方：调框的两行、底下的操作栏。
const STICKY_MARGIN = 540;

/** 缩略图跟着滚动停在顶上时最多占多高。
 *
 * 它停着不动，下面的字段从它底下滚过去；它太高的话字段全被盖住，改不了。
 * 屏幕矮的时候缩略图让出地方，底下始终给字段留着三百多像素。
 */
export function useStickyThumbCap() {
  return Math.max(200, Math.min(460, useViewportHeight() - STICKY_MARGIN));
}
