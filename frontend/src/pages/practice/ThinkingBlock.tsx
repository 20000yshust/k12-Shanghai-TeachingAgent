// 作者: Niles Yang，商用必究
import { useEffect, useRef, useState } from "react";
import type { Thought } from "../../types";
import { atWorkPhrase } from "./workingPhrase";

function lasted(seconds: number): string {
  return seconds >= 60
    ? `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`
    : `${seconds} 秒`;
}

/** 它最近想到的那一句：取最后一行有字的。 */
function latestLine(text: string): string {
  const lines = text.split("\n");
  for (let at = lines.length - 1; at >= 0; at--) {
    const line = lines[at].trim();
    if (line) return line;
  }
  return "";
}

/** 模型在想的时候摆的一块缩略的“在想……”：一行是谁、想了多久、想了多少字，
 *  底下糊着它最近想到的一句——看得出它在动，看不清想了什么（里面可能就有答案）。
 *  点一下才摊开，看它想到哪了。和 ZCode 里那段收着的思考是一回事。 */
export default function ThinkingBlock({ thought }: { thought: Thought }) {
  const [open, setOpen] = useState(false);
  const body = useRef<HTMLPreElement>(null);
  const doing = atWorkPhrase(thought, "");

  // 摊开着的时候，新想到的字出来就跟着滚到底。
  useEffect(() => {
    const element = body.current;
    if (open && element) element.scrollTop = element.scrollHeight;
  }, [open, thought.text]);

  return (
    <div className={open ? "thought open" : "thought"}>
      <button
        type="button"
        className="thought-head"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="dots" aria-hidden />
        <strong>{doing}</strong>
        <span className="muted">
          已经想了 {lasted(thought.seconds)}
          {thought.chars > 0 &&
            ` · ${thought.chars.toLocaleString("zh-CN")} 字`}
        </span>
        <span className="thought-toggle">{open ? "收起" : "看它在想什么"}</span>
      </button>
      {open ? (
        <div className="thought-body">
          <p className="muted small">
            这是模型自己的想法，里面可能就有答案。先自己想，实在卡住了再看。
          </p>
          {/* 它想的时候一段一段往外吐，没有排过版：原样摆着，跟着滚。 */}
          <pre ref={body}>{thought.text || "……"}</pre>
        </div>
      ) : (
        <button
          type="button"
          className="thought-preview"
          tabIndex={-1}
          aria-hidden
          onClick={() => setOpen(true)}
        >
          {latestLine(thought.text) || "……"}
        </button>
      )}
    </div>
  );
}
