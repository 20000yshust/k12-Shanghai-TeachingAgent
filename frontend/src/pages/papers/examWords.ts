// 作者: Niles Yang，商用必究
import type { ExamBasis } from "../../types";

/** 得分率写成百分数：0.743 → 74%。算不出来的写“—”。 */
export const percent = (value: number | null | undefined): string =>
  typeof value === "number" ? `${Math.round(value * 100)}%` : "—";

export const BASIS_WORD: Record<ExamBasis, string> = {
  points: "按分值",
  items: "按题数",
};

export const BASIS_NOTE =
  "卷面得分是你填的总分；按分值是卷面上写了分值的题加起来算，大题小题各按各的分值；按题数是每道题做对算 1、部分对算半。两份卷子都写了分值就按分值比，不然按题数比。";

/** 这段时间里练了多少。 */
export function practisedWord(
  count: { items: number; clean: number },
  lead = "考完以后",
): string {
  return count.items > 0
    ? `${lead}练了 ${count.items} 道，独立做对 ${count.clean} 道。`
    : `${lead}还没练过它。`;
}

/** 涨了、落了还是没变，按百分点说。 */
export function moved(change: number | null | undefined): string {
  if (change === null || change === undefined) return "";
  if (change > 0) return `涨了 ${change} 个百分点`;
  if (change < 0) return `落了 ${-change} 个百分点`;
  return "没有变化";
}

/** 得分率的高低：八成以上、一半到八成、不到一半。 */
export function tone(
  value: number | null | undefined,
): "ok" | "warn" | "danger" {
  if (value === null || value === undefined) return "warn";
  return value >= 0.8 ? "ok" : value >= 0.5 ? "warn" : "danger";
}

export const STATUS_CLASS: Record<string, string> = {
  mastered: "badge ok",
  shaky: "badge warn",
  missing: "badge danger",
};
