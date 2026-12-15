// 作者: Niles Yang，商用必究
import { useEffect, useRef, type MouseEvent } from "react";
import type { Item } from "../../types";
import { figureUrl, type FigureState } from "./figureFlow";

type Figure = NonNullable<Item["figure"]>;

const MARKS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳";

function mark(at: number): string {
  return MARKS[at - 1] ?? `${at}.`;
}

/** 对话里的一张图：上面一句话说它是什么，点图看大的。 */
export function ChatFigure({
  figure,
  state,
  from = 0,
  onOpen,
  onShown,
}: {
  figure: Figure;
  state: FigureState;
  // 这张图之前，对话里摆过的画到了第几步：图上说明写的是这中间加的线。
  from?: number;
  onOpen: () => void;
  // 图加载进来、撑开高度了：对话区好接着贴着底。
  onShown?: () => void;
}) {
  const question = state === "question";
  const added = question
    ? []
    : figure.notes
        .slice(from, state)
        .map((note, at) => `${mark(from + at + 1)} ${note}`);
  const title = question ? "这道题的图" : "提示里的图";
  const said = question
    ? "应用照题目画的。"
    : `${from === 0 ? "图上加了" : "这一步又加了"}：${added.join("；") || "线"}。深红的是这一步加的，浅红的是前面加的。`;
  return (
    <figure className="chat-figure">
      <figcaption className="chat-figure-bar">
        <span className="bubble-avatar" aria-hidden>
          🧭
        </span>
        <span>
          <strong>{title}</strong> <span className="muted small">{said}</span>
        </span>
      </figcaption>
      <button
        type="button"
        className="chat-figure-open"
        title="点开看大图"
        onClick={onOpen}
      >
        <img src={figureUrl(figure, state)} alt={title} onLoad={onShown} />
      </button>
    </figure>
  );
}

/** 图还在后台画：先在它将来的位置上说一声。 */
export function FigureWaiting() {
  return (
    <p className="note-line chat-figure-wait">
      <span className="dots" aria-hidden />
      正在给这道题画图，画好了摆在这里。可以先和教练聊着。
    </p>
  );
}

/**
 * 盖住整页的大图。解答图有一步加线就有一个样子，上面一排能换来换去（键盘的左右键也行），
 * 图下面一句话说这一步加了什么。点空白处、点“关掉”、按 Esc 都能关掉。
 */
export function FigureLightbox({
  figure,
  at,
  onPick,
  onClose,
}: {
  figure: Figure;
  at: FigureState;
  onPick: (next: FigureState) => void;
  onClose: () => void;
}) {
  const shutButton = useRef<HTMLButtonElement>(null);
  const count = figure.notes.length;
  // 只要解答图的（照片里本来就有图）：底图不单独摆给人看，看图从第一步起。
  const first = figure.need === "solution" ? 1 : 0;
  const now =
    at === "question" || at < 1 ? first : Math.min(Math.max(at, first), count);
  const labels = figure.notes.map((_, index) => mark(index + 1));
  const notes = figure.notes.map(
    (note, index) => `第 ${mark(index + 1)} 步：${note}`,
  );
  if (first === 0) {
    labels.unshift("题目图");
    notes.unshift("题目原来的样子，应用照题目画的。");
  }

  // 开着的时候：按 Esc 关掉，左右键换一步。
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
      const move =
        event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
      const next = now + move;
      if (!move || next < first || next > count) return;
      event.preventDefault();
      onPick(next);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, onPick, now, count, first]);

  // 焦点挪到“关掉”上。
  useEffect(() => {
    shutButton.current?.focus();
  }, [onClose]);

  const inside = (event: MouseEvent) => event.stopPropagation();
  return (
    <div
      className="lightbox"
      role="dialog"
      aria-modal="true"
      aria-label="这道题的图"
      onClick={onClose}
    >
      <div className="lightbox-steps" onClick={inside}>
        {labels.map((label, index) => (
          <button
            key={index}
            type="button"
            className={index + first === now ? "selected" : ""}
            onClick={() => onPick(index + first)}
          >
            {label}
          </button>
        ))}
      </div>
      <img
        src={figureUrl(figure, now === 0 ? "question" : now)}
        alt="这道题的图"
        onClick={inside}
      />
      <p className="lightbox-note" onClick={inside}>
        {notes[now]}
        {labels.length > 1 && (
          <span className="muted small">（按左右键换一步）</span>
        )}
      </p>
      <button
        ref={shutButton}
        type="button"
        className="button lightbox-shut"
        onClick={onClose}
      >
        关掉（Esc）
      </button>
    </div>
  );
}
