import { useEffect, useState, type CSSProperties } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, describeError } from "../../api";
import RichText from "../../components/RichText";
import Spinner from "../../components/Spinner";
import { useStudent } from "../../student";
import type {
  WorksheetItem,
  WorksheetQuestion,
  WorksheetView,
} from "../../types";

const POLL_MS = 1500;
// 大题的编号：一、二、三……
// 题干比这长的、和阅读作文这类成套的题，允许跨页：一页放不下，不许断的话它前后的纸全是空白。
const LONG = 500;
const HAN = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"];

type Ready = WorksheetItem & { question: WorksheetQuestion };

type Block = { code: string; name: string; items: [number, Ready][] };

/** 出好了的题按题型分成几块，照卷面上的先后；每块里是 (卷子上第几题, 题)。

 * 没出出来的不印，后面的往前排。没勾题型的卷子只有一块，没有标题。
 */
function blocks(ready: Ready[]): Block[] {
  const found = new Map<string, Block>();
  ready.forEach((item, at) => {
    const block = found.get(item.qtype) ?? {
      code: item.qtype,
      name: item.qtype_name,
      items: [],
    };
    block.items.push([at + 1, item]);
    found.set(item.qtype, block);
  });
  return [...found.values()];
}

/** 纸上作答的地方：照题型留一大块、几行横线，或者一篇作文的地方。 */
function Work({ item }: { item: Ready }) {
  if (item.work === "none") return null;
  const room = { "--lines": item.lines || 6 } as CSSProperties;
  if (item.work === "essay") {
    return <div className="sheet-essay" style={room} aria-hidden />;
  }
  return <div className={`sheet-work ${item.work}`} style={room} aria-hidden />;
}

export default function SheetPage() {
  const sheetId = Number(useParams().id);
  const { students } = useStudent();
  const navigate = useNavigate();
  const [sheet, setSheet] = useState<WorksheetView | null>(null);
  // 参考解答画不画在页面上：导出带答案的卷子之前先画上。
  const [answers, setAnswers] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // 点了“接着出”以后重新开始盯着进度。
  const [round, setRound] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    async function poll() {
      try {
        const next = await api.worksheets.get(sheetId);
        if (cancelled) return;
        setSheet(next);
        // 还在出：过一会儿再来看。
        if (next.status === "drafting") {
          timer = window.setTimeout(() => void poll(), POLL_MS);
        }
      } catch (reason) {
        if (!cancelled) setError(describeError(reason));
      }
    }
    void poll();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [sheetId, round]);

  const ready = (sheet?.items ?? []).filter(
    (item): item is Ready => item.question !== null,
  );
  const failed = (sheet?.items ?? []).filter(
    (item) => item.status === "failed",
  );
  const drafting = sheet?.status === "drafting";
  const who = students.find((student) => student.id === sheet?.student_id);
  const listed = blocks(ready);
  const listening = ready.some((item) => item.qtype === "listening");

  async function resume() {
    setBusy(true);
    setError("");
    try {
      setSheet(await api.worksheets.resume(sheetId));
      setRound((value) => value + 1);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function drop() {
    setBusy(true);
    try {
      await api.worksheets.remove(sheetId);
      navigate("/sheets");
    } catch (reason) {
      setError(describeError(reason));
      setBusy(false);
    }
  }

  function print(withAnswers: boolean) {
    setAnswers(withAnswers);
    // 等参考解答画到页面上，再调打印。
    window.setTimeout(() => window.print(), 250);
  }

  if (!sheet) {
    return (
      <div>
        <h1 className="page-title">练习卷</h1>
        {error ? (
          <p className="banner danger">{error}</p>
        ) : (
          <Spinner>正在读这张练习卷…</Spinner>
        )}
      </div>
    );
  }

  return (
    <div className="sheet">
      <div className="sheet-tools no-print">
        <Link to="/sheets">← 家长出题</Link>
        {drafting && (
          <p className="banner info">
            正在出题：出好了 {sheet.ok} / {sheet.total}{" "}
            道。可以先去别的页面，出好了卷子留在这里。
          </p>
        )}
        {sheet.status === "interrupted" && (
          <p className="banner warn">
            出到一半停了（应用关过，或者中途出错了）。
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void resume()}
            >
              接着出剩下的
            </button>
          </p>
        )}
        {failed.length > 0 && !drafting && (
          <details>
            <summary>有 {failed.length} 道没出出来</summary>
            <ul className="plain">
              {failed.map((item) => (
                <li key={item.at}>
                  第 {item.at} 题（{item.kp_name || item.qtype_name}）：
                  {item.note}
                </li>
              ))}
            </ul>
            <p className="muted small">
              没验过的题不进卷子。点“接着出剩下的”再试一次。
            </p>
          </details>
        )}
        <div className="row wrap">
          <button
            type="button"
            className="button primary"
            disabled={ready.length === 0 || drafting}
            onClick={() => print(false)}
          >
            导出 PDF（题目）
          </button>
          <button
            type="button"
            className="button"
            disabled={ready.length === 0 || drafting}
            onClick={() => print(true)}
          >
            导出 PDF（题目＋参考解答）
          </button>
          <button
            type="button"
            className="button ghost"
            disabled={ready.length === 0}
            onClick={() => setAnswers((shown) => !shown)}
          >
            {answers ? "收起参考解答" : "看参考解答"}
          </button>
          <span className="grow" />
          <button
            type="button"
            className="button ghost"
            disabled={busy}
            onClick={() => void drop()}
          >
            不要这张卷子了
          </button>
        </div>
        <p className="muted small">
          导出的办法：在弹出的打印窗口里选“另存为
          PDF”。孩子在纸上做；做完想批改，进“解题辅导”，
          把这一题拍进去，再点“拍我的作答”。作文、阅读这类答案不唯一的题，
          参考答案是给家长对照用的。
        </p>
        {error && <p className="banner danger">{error}</p>}
      </div>

      <article className="sheet-paper">
        <header className="sheet-head">
          <h1>{sheet.title}</h1>
          <p className="sheet-blanks">
            姓名 ________　日期 ________　用时 ______ 分钟
          </p>
          <p className="muted small">
            {who ? who.nickname || who.name : ""} · {sheet.subject_name} ·{" "}
            {drafting
              ? `已出好 ${sheet.ok} / ${sheet.total} 道`
              : `共 ${ready.length} 道`}
            {sheet.kps.length > 0 && (
              <>
                {" "}
                · 针对：
                {sheet.kps
                  .map((kp) => `${kp.name}（第 ${kp.tier} 档）`)
                  .join("、")}
              </>
            )}
          </p>
        </header>
        {ready.length === 0 && (
          <p className="sheet-empty">
            {drafting ? "第一道题还在出…" : "这张卷子一道题都没出出来。"}
          </p>
        )}
        {listed.map((block, at) => (
          <section
            className={`sheet-block${block.code === "writing" ? " sheet-writing" : ""}`}
            key={block.code || "all"}
          >
            {block.name && (
              <h2 className="sheet-section">
                {HAN[at] ?? at + 1}、{block.name}
              </h2>
            )}
            <ol className="sheet-questions">
              {block.items.map(([number, item]) => (
                <li
                  key={item.at}
                  className={`sheet-question${item.question.stem.length > LONG || (item.qtype && !item.kp_id) ? " long" : ""}`}
                >
                  <div className="sheet-stem">
                    <span className="sheet-no">{number}.</span>
                    <div className="sheet-body">
                      <div className="sheet-text">
                        <RichText text={item.question.stem} />
                        {item.focus && (
                          <p className="sheet-focus no-print">
                            （围绕：{item.focus}）
                          </p>
                        )}
                      </div>
                      <Work item={item} />
                    </div>
                  </div>
                </li>
              ))}
            </ol>
          </section>
        ))}
        {answers && ready.length > 0 && (
          <section className="sheet-answers">
            <h2>参考解答</h2>
            {listening && (
              <p className="muted small">
                听力材料在下面听力各题解答的第一步：家长照着读两遍。这一页不要给孩子看。
              </p>
            )}
            {ready.map((item, at) => (
              <div key={item.at} className="sheet-answer">
                <p>
                  <strong>{at + 1}.</strong>{" "}
                  {item.qtype_name && (
                    <span className="muted small">{item.qtype_name}　</span>
                  )}
                  <RichText text={item.question.final_answer} />
                </p>
                <RichText
                  text={item.question.solution_steps
                    .map((step) => `- ${step}`)
                    .join("\n")}
                />
              </div>
            ))}
          </section>
        )}
      </article>
    </div>
  );
}
