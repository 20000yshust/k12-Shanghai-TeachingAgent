// 作者: Niles Yang，商用必究
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ToggleEvent,
} from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../api";
import RichText from "../components/RichText";
import Spinner from "../components/Spinner";
import type { AskAnswer, AskPassage, Health } from "../types";

// 还没开口时先摆几句常问的：点一下就能问。
const QUICK = [
  "第一次用先做什么",
  "怎么把孩子的卷子录进来",
  "一次练多久",
  "出题要等多久",
  "组合题怎么开",
  "我下一步该做什么",
];
const KEPT = "tutor.ask"; // 这段对话记在这里，关掉再打开还在
const MOST = 24; // 最多记几句
const ASK_MAX = 300; // 字，和后端一致

type Line = { who: "parent" | "guide"; text: string; answer?: AskAnswer };
type Saved = { thread: string; lines: Line[] };

function read(): Saved {
  try {
    const raw = localStorage.getItem(KEPT);
    const saved = raw ? (JSON.parse(raw) as Partial<Saved>) : null;
    if (saved && Array.isArray(saved.lines) && typeof saved.thread === "string")
      return { thread: saved.thread, lines: saved.lines.slice(-MOST) };
  } catch {
    // 记下的东西读不出来：当没问过。
  }
  return { thread: "", lines: [] };
}

/** 使用指导的原文里【】里的是这一项的小标题，排成粗体。 */
function shown(text: string): string {
  return text.replace(/【(.+?)】/g, "**$1**");
}

function Passage({
  passage,
  startOpen,
}: {
  passage: AskPassage;
  startOpen: boolean;
}) {
  const [open, setOpen] = useState(startOpen);
  return (
    <details
      className="ask-passage"
      open={open}
      onToggle={(event: ToggleEvent<HTMLDetailsElement>) =>
        setOpen(event.currentTarget.open)
      }
    >
      <summary>
        {passage.heading
          ? `${passage.title} › ${passage.heading}`
          : passage.title}
      </summary>
      <RichText text={shown(passage.text)} />
      <Link className="ask-more" to={`/guide#${passage.id}`}>
        在使用指导里看全的
      </Link>
    </details>
  );
}

/** 一条回答后面跟着的：依据哪几节（点过去）、相关的几段原文。 */
function Extras({ answer }: { answer: AskAnswer }) {
  return (
    <div className="ask-extras">
      {answer.notes.map((note, at) => (
        <p key={at} className="muted small">
          {note}
        </p>
      ))}
      {answer.sections.length > 0 && (
        <p className="ask-links">
          <span>依据使用指导：</span>
          {answer.sections.map((section) => (
            <Link key={section.id} className="tap" to={`/guide#${section.id}`}>
              {section.title}
            </Link>
          ))}
        </p>
      )}
      {answer.passages.map((passage, at) => (
        <Passage
          key={`${passage.id}-${at}`}
          passage={passage}
          // 没用上模型的那条，回答本身就是“请看下面几段”：第一段直接展开。
          startOpen={answer.fallback && at === 0}
        />
      ))}
    </div>
  );
}

export default function AskPage() {
  const [saved, setSaved] = useState<Saved>(read);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [health, setHealth] = useState<Health | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api
      .health()
      .then(setHealth)
      .catch(() => {});
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [saved.lines, busy]);

  useEffect(() => {
    try {
      localStorage.setItem(KEPT, JSON.stringify(saved));
    } catch {
      // 存不下就不记，这一页里照样接着问。
    }
  }, [saved]);

  async function send(question: string) {
    const asking = question.trim();
    if (!asking || busy) return;
    setSaved((previous) => ({
      ...previous,
      lines: [...previous.lines, { who: "parent", text: asking }],
    }));
    setText("");
    setBusy(true);
    setError("");
    try {
      const answer = await api.usage.ask(asking, saved.thread);
      setSaved((previous) => ({
        thread: answer.thread_id,
        lines: [
          ...previous.lines,
          { who: "guide" as const, text: answer.reply, answer },
        ].slice(-MOST),
      }));
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void send(text);
  }

  function restart() {
    setSaved({ thread: "", lines: [] });
    setError("");
  }

  return (
    <div className="ask">
      <h1 className="page-title">问怎么用</h1>
      <p className="muted">
        哪个按钮在哪、一件事该去哪里做、下一步先做什么，直接问。回答只照“使用指导”来，
        每条后面都指着它依据的那一节。
      </p>
      {health?.is_mock && (
        <p className="banner info">
          现在用的是模拟模型：这里先给你使用指导里相关的几段原文。接上模型（见“开始之前”）
          之后才会用话回答。
        </p>
      )}

      {saved.lines.length === 0 ? (
        <section className="card ask-intro">
          <h2>想先问哪一句</h2>
          <div className="ask-quick">
            {QUICK.map((question) => (
              <button
                key={question}
                type="button"
                className="chip"
                onClick={() => void send(question)}
              >
                {question}
              </button>
            ))}
          </div>
        </section>
      ) : (
        <div className="ask-thread">
          {saved.lines.map((line, at) =>
            line.who === "parent" ? (
              <div key={at} className="bubble student">
                {line.text}
              </div>
            ) : (
              <div key={at} className="row talk-row">
                <span className="bubble-avatar" aria-hidden>
                  📖
                </span>
                <div className="ask-answer">
                  <div className="bubble coach">
                    <span className="muted small">向导</span>
                    <RichText text={line.text} />
                  </div>
                  {line.answer && <Extras answer={line.answer} />}
                </div>
              </div>
            ),
          )}
          {busy && <Spinner>正在翻使用指导…</Spinner>}
          <div ref={end} />
        </div>
      )}

      {error && (
        <p className="banner danger">
          {error}
          {saved.lines.at(-1)?.who === "parent" &&
            " 这一句没答上来，再发一次就好。"}
        </p>
      )}

      <form className="composer" onSubmit={submit}>
        <textarea
          value={text}
          rows={2}
          maxLength={ASK_MAX}
          placeholder="比如：卷子录错了怎么改？"
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            // 和跟教练说话一样：回车发送，Shift+回车换行。
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void send(text);
            }
          }}
        />
        <button
          type="submit"
          className="button"
          disabled={busy || !text.trim()}
        >
          发送
        </button>
        {saved.lines.length > 0 && (
          <button type="button" className="button ghost" onClick={restart}>
            新开一段
          </button>
        )}
      </form>
      <p className="muted small">
        它只讲这个应用怎么用，不回答学科问题，也看不到孩子的练习内容。解题去“解题辅导”，
        从头看一遍去<Link to="/guide">使用指导</Link>。
      </p>
    </div>
  );
}
