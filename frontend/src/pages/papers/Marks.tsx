// 作者: Niles Yang，商用必究
import type { Mark } from "../../types";

const MARK_CLASS: Record<Mark, string> = {
  correct: "badge ok",
  wrong: "badge danger",
  partial: "badge warn",
  blank: "badge muted",
  none: "badge muted",
};

const MARK_WORDS: Record<Mark, string> = {
  correct: "做对",
  wrong: "做错",
  partial: "部分对",
  blank: "没做",
  none: "没判",
};

/** 卷面上一道题的对错。 */
export default function MarkBadge({
  mark,
  word,
}: {
  mark: Mark;
  word?: string;
}) {
  return (
    <span className={MARK_CLASS[mark] ?? "badge"}>
      {word ?? MARK_WORDS[mark]}
    </span>
  );
}
