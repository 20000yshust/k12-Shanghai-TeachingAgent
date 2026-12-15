// 作者: Niles Yang，商用必究
import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, describeError } from "../../api";
import RichText from "../../components/RichText";
import Spinner from "../../components/Spinner";
import { isoDay } from "../../labels";
import { useStudent } from "../../student";
import type {
  MockInfo,
  MockView,
  WorksheetItem,
  WorksheetQuestion,
  WorksheetView,
} from "../../types";

const POLL_MS = 1500;
// 大题的编号：一、二、三……
// 题干比这长的、和阅读作文这类成套的题，允许跨页：一页放不下，不许断的话它前后的纸全是空白。
const LONG = 500;
const HAN = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"];
// 自己带序号的小标题（英语卷的 A、B、Section A）：不再编（一）（二）。
const OWN_NUMBER = /^[A-Z]$|^Section/;

type Ready = WorksheetItem & { question: WorksheetQuestion };

/** 一张卷子：练习卷，或者一场模拟考试的卷子（多带考试自己的事）。 */
type Sheet = WorksheetView | MockView;

/** 一个大题下面的一块：模拟卷上是带小标题的一块（“默写与运用”下面是第 1 题），练习卷上就是这一大题。 */
type Part = { label: string; items: [number, Ready][] };
type Block = {
  key: string;
  name: string;
  parts: Part[];
  items: [number, Ready][];
};

/** 练习卷：出好了的题按题型分成几块，照卷面上的先后；每块里是 (卷子上第几题, 题)。
 *
 * 没出出来的不印，后面的往前排。没勾题型的卷子只有一块，没有标题。
 */
function blocks(ready: Ready[]): Block[] {
  const found = new Map<string, Block>();
  ready.forEach((item, at) => {
    const block = found.get(item.qtype) ?? {
      key: item.qtype,
      name: item.qtype_name,
      parts: [],
      items: [],
    };
    block.items.push([at + 1, item]);
    found.set(item.qtype, block);
  });
  return [...found.values()].map((block) => ({
    ...block,
    parts: [{ label: "", items: block.items }],
  }));
}

/** 模拟卷：照开考时定的卷面排（见 backend/app/harness/mocks.py 的 blueprint）——分几大题、
 * 每大题里哪几道、哪几道带小标题。没出出来的不印，也不占题号：后面的往前排。
 * 整大题都没出出来，这一大题的标题也不印。
 */
function examBlocks(ready: Ready[], exam: MockInfo): Block[] {
  const printed = new Map<number, number>();
  ready.forEach((item, at) => printed.set(item.at, at + 1));
  const byAt = new Map(ready.map((item) => [item.at, item] as const));
  const out: Block[] = [];
  exam.sections.forEach((section, at) => {
    const parts: Part[] = [];
    section.parts.forEach((part) => {
      const item = byAt.get(part.at);
      if (item !== undefined) {
        parts.push({
          // 小标题和大题的标题是同一句话（地理卷：一个主题就是一大题）：不重复印。
          label: part.label === section.name ? "" : part.label,
          items: [[printed.get(part.at) ?? 0, item]],
        });
      }
    });
    if (parts.length > 0) {
      out.push({
        key: String(at),
        name: section.name,
        parts,
        items: parts.flatMap((part) => part.items),
      });
    }
  });
  return out;
}

/** 一串题号：连着三个以上的写成“19～22”，别的用顿号隔开。 */
function numbers(list: number[]): string {
  const parts: string[] = [];
  let start = 0;
  for (let at = 1; at <= list.length; at += 1) {
    if (at < list.length && list[at] === list[at - 1] + 1) continue;
    const last = list[at - 1];
    parts.push(
      last - list[start] >= 2
        ? `${list[start]}～${last}`
        : list.slice(start, at).join("、"),
    );
    start = at;
  }
  return parts.join("、");
}

function scoreWord(score: number): string {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

/** 模拟卷一大题的标题，照真题的写法：每题分数都一样就只说一句；不一样的把哪几题几分说清楚。 */
function examHeading(name: string, items: [number, Ready][]): string {
  const scores = items.map(([, item]) => item.score ?? 0);
  const full = scores.reduce((sum, score) => sum + score, 0);
  // 这一大题只有一道（作文、地理的一个主题）：照真题说“本题共几分”。
  if (items.length === 1) return `${name}（本题共 ${scoreWord(full)} 分）`;
  const counts = `本大题共 ${items.length} 题`;
  const total = `满分 ${full} 分`;
  if (new Set(scores).size === 1) {
    return `${name}（${counts}，每题 ${scoreWord(scores[0])} 分，${total}）`;
  }
  // 分数一样的题归成一组，照第一次出现的先后说。
  const groups = new Map<number, number[]>();
  items.forEach(([number, item]) => {
    const score = item.score ?? 0;
    groups.set(score, [...(groups.get(score) ?? []), number]);
  });
  const said = [...groups]
    .map(([score, list]) =>
      list.length === 1
        ? `第 ${list[0]} 题 ${scoreWord(score)} 分`
        : `第 ${numbers(list)} 题每题 ${scoreWord(score)} 分`,
    )
    .join("，");
  return `${name}（${counts}，${total}，${said}）`;
}

/** 这一大题里每题的分值是不是都一样：不一样的（高考卷的填空、中考卷的解答）在题号后面也标上分。 */
function uneven(block: Block): boolean {
  return new Set(block.items.map(([, item]) => item.score)).size > 1;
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

/** 练习卷的页面。mock 是模拟考试的卷子：卷面照真题，只管导出去打印，不在应用里做。 */
export default function SheetPage({ mock = false }: { mock?: boolean }) {
  const sheetId = Number(useParams().id);
  const { students } = useStudent();
  const navigate = useNavigate();
  const [sheet, setSheet] = useState<Sheet | null>(null);
  // 参考解答画不画在页面上：导出带答案的卷子之前先画上。
  const [answers, setAnswers] = useState(false);
  const [error, setError] = useState(() =>
    // 地址里的编号不是数字（/mocks/abc）：不去问接口，照实说一声。
    Number.isInteger(sheetId) ? "" : "地址里的编号不是数字",
  );
  const [busy, setBusy] = useState(false);
  // 点了“接着出”以后重新开始盯着进度。
  const [round, setRound] = useState(0);

  useEffect(() => {
    if (!Number.isInteger(sheetId)) return;
    let cancelled = false;
    let timer: number | undefined;
    async function poll() {
      try {
        const next = mock
          ? await api.mocks.get(sheetId)
          : await api.worksheets.get(sheetId);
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
  }, [sheetId, round, mock]);

  const ready = (sheet?.items ?? []).filter(
    (item): item is Ready => item.question !== null,
  );
  const failed = (sheet?.items ?? []).filter(
    (item) => item.status === "failed",
  );
  const drafting = sheet?.status === "drafting";
  const who = students.find((student) => student.id === sheet?.student_id);
  const exam: MockInfo | null = sheet && "mock" in sheet ? sheet.mock : null;
  // 模拟卷照开考时定的卷面排；开完以后卷面结构改过版的，退回照题型分块。
  const listed =
    exam !== null && exam.sections.length > 0
      ? examBlocks(ready, exam)
      : blocks(ready);
  const listening = ready.some((item) => item.qtype === "listening");
  // 模拟卷现在卷面上一共几分：没出出来的题不印，也不算分。
  const full = ready.reduce((sum, item) => sum + (item.score ?? 0), 0);
  const holes = exam === null ? 0 : (sheet?.total ?? 0) - ready.length;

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
      if (mock) await api.mocks.remove(sheetId);
      else await api.worksheets.remove(sheetId);
      navigate(mock ? "/papers?tab=mocks" : "/papers?tab=sheets");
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
        <h1 className="page-title">{mock ? "模拟考试" : "练习卷"}</h1>
        {error ? (
          <p className="banner danger">{error}</p>
        ) : (
          <Spinner>
            {mock ? "正在读这场模拟考试…" : "正在读这张练习卷…"}
          </Spinner>
        )}
      </div>
    );
  }

  return (
    <div className="sheet">
      <div className="sheet-tools no-print">
        <Link to={mock ? "/papers?tab=mocks" : "/papers?tab=sheets"}>
          {mock ? "← 所有的模拟考试" : "← 所有的练习卷"}
        </Link>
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
        {/* 模拟卷按题号给分：没出出来的那道空在卷子上，卷面满分跟着少。 */}
        {holes > 0 && !drafting && exam && (
          <p className="banner warn">
            有 {holes} 道没出出来，没印在卷子上：现在这张卷子满分 {full}{" "}
            分（照卷面应该是 {exam.total_score} 分）。点“接着出剩下的”可以再试。
          </p>
        )}
        {failed.length > 0 && !drafting && (
          <details>
            <summary>有 {failed.length} 道没出出来</summary>
            <ul className="plain">
              {failed.map((item) => (
                <li key={item.at}>
                  第 {item.at} 题（
                  {item.combo.length > 0
                    ? `组合：${item.combo.join("、")}`
                    : item.focus || item.kp_name || item.qtype_name}
                  ）：
                  {item.note}
                </li>
              ))}
            </ul>
            <p className="muted small">
              没验过的题不进卷子。点“接着出剩下的”再试一次。
            </p>
          </details>
        )}
        {exam?.basis && <p className="muted small">这份卷面{exam.basis}。</p>}
        {/* 押题卷的依据只给家长看，不印在卷子上：孩子看到“这一道考的是圆”就等于提示了。 */}
        {exam?.predict && (
          <details className="sheet-predict">
            <summary>这份卷子是怎么押的</summary>
            <p className="muted small">
              每一道考什么，是照题库里
              {exam.papers
                .map(
                  (paper) =>
                    `${paper.year} 年${paper.season}的卷子（${paper.kind}）`,
                )
                .join("、")}
              的排法和历年卷面的规律定的；题目是新出的，不是原题。押题是把最可能考的排进来，
              不保证考到。这一栏不印在卷子上。
            </p>
            <ol className="plain">
              {exam.reasons.map((reason, at) => (
                <li key={at}>
                  第 {at + 1} 题：{reason}
                </li>
              ))}
            </ol>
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
            导出 PDF（题目＋参考答案）
          </button>
          <button
            type="button"
            className="button ghost"
            disabled={ready.length === 0}
            onClick={() => setAnswers((shown) => !shown)}
          >
            {answers ? "收起参考答案" : "看参考答案"}
          </button>
          <span className="grow" />
          <button
            type="button"
            className="button ghost"
            disabled={busy}
            onClick={() => void drop()}
          >
            {mock ? "不要这场考试了" : "不要这张卷子了"}
          </button>
        </div>
        {mock ? (
          <p className="muted small">
            导出的办法：在弹出的打印窗口里选“另存为
            PDF”，印给孩子，照着卷首写的时间限时做。
            带参考答案的那一份留着自己对答案
            {listening ? "，听力材料也在那几页" : ""}。
            孩子做完的卷子想入库、想看复盘，
            和学校考的卷子一样，进“试卷”一栏录进去。
          </p>
        ) : (
          <p className="muted small">
            导出的办法：在弹出的打印窗口里选“另存为
            PDF”。孩子在纸上做；做完了，在下面“回填”里把每道题的对错填进来，
            一键录成一份卷子：做错的进错题本，画像和报告照卷子记。只想讲其中一道的，
            进“解题辅导”，把这一题拍进去，再点“拍我的作答”。
          </p>
        )}
        {/* 练习卷：做完了一键回填。回填过的指去那份卷子，不再给表（一张练习卷只录一份）。 */}
        {!mock &&
          "paper_id" in sheet &&
          (sheet.paper_id != null ? (
            <p className="banner info">
              这张练习卷已经回填过了。
              <Link className="button" to={`/papers/${sheet.paper_id}`}>
                去看那份卷子
              </Link>
            </p>
          ) : (
            sheet.status !== "drafting" &&
            ready.length > 0 && (
              <SheetFill key={sheet.id} sheet={sheet} ready={ready} />
            )
          ))}
        {error && <p className="banner danger">{error}</p>}
      </div>

      <article className="sheet-paper">
        {/* 模拟卷的卷首照真题：标题、考试时间和满分都居中。 */}
        <header className={`sheet-head${exam ? " is-mock" : ""}`}>
          <h1>{sheet.title}</h1>
          {exam && (
            <p className="sheet-blanks sheet-examline">
              （考试时间：{exam.minutes} 分钟　满分 {full} 分）
            </p>
          )}
          {exam?.note && <p className="sheet-examnote">{exam.note}</p>}
          {exam?.predict && (
            <p className="sheet-examnote">
              押题卷：每道题考什么，是照
              {exam.papers.length > 0
                ? ` ${exam.papers.map((paper) => String(paper.year)).join("、")} 年${exam.style}卷的排法`
                : ` 历年${exam.style}卷的排法`}
              定的；题目是新出的。
            </p>
          )}
          <p className="sheet-blanks">
            姓名 ________　日期 ________　用时 ______ 分钟
          </p>
          <p className="muted small">
            {who ? who.nickname || who.name : ""} · {sheet.subject_name} ·{" "}
            {drafting
              ? `已出好 ${sheet.ok} / ${sheet.total} 道`
              : `共 ${ready.length} 道`}
            {exam === null && sheet.kps.length > 0 && (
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
        {listed.map((block, at) => {
          // 带小标题的块按先后编（一）（二）；自己带序号的（A、B、Section A）和单题不编号。
          const titled = block.parts.filter(
            (part) => part.label && !OWN_NUMBER.test(part.label),
          );
          const scoresDiffer = exam !== null && uneven(block);
          let opening = true;
          return (
            <section
              className={`sheet-block${block.items.some(([, item]) => item.qtype === "writing") ? " sheet-writing" : ""}`}
              key={block.key}
            >
              {block.parts.map((part, index) => {
                // 大题的标题（和交代的那句话）只印在第一块前面。
                const heads = opening ? (
                  <>
                    {block.name && (
                      <h2 className="sheet-section">
                        {HAN[at] ?? at + 1}、
                        {exam
                          ? examHeading(block.name, block.items)
                          : block.name}
                      </h2>
                    )}
                    {exam &&
                      block.items.every(
                        ([, item]) => item.qtype === "listening",
                      ) && (
                        <p className="sheet-note">
                          听力材料印在参考答案那几页：请家长照着读两遍，孩子听的时候做这一部分。
                        </p>
                      )}
                  </>
                ) : null;
                opening = false;
                // 标题和它下面第一道题的题干放在同一个不许拆开的块里（见 Questions），分页时标题永远跟着题走。
                const [only] = part.items;
                return (
                  <Questions
                    key={index}
                    items={part.items}
                    exam={exam}
                    uneven={scoresDiffer}
                    heads={
                      <>
                        {heads}
                        {part.label && (
                          <h3 className="sheet-part">
                            {OWN_NUMBER.test(part.label)
                              ? ""
                              : `（${HAN[titled.indexOf(part)] ?? ""}）`}
                            {part.label}
                            {only !== undefined &&
                              part.items.length === 1 &&
                              only[1].score != null &&
                              `（${scoreWord(only[1].score)} 分）`}
                          </h3>
                        )}
                      </>
                    }
                  />
                );
              })}
            </section>
          );
        })}
        {answers && ready.length > 0 && (
          <section className="sheet-answers">
            <h2>{exam ? "参考答案与评分标准" : "参考解答"}</h2>
            {listening && (
              <p className="muted small">
                听力材料在下面听力各题解答的第一步：家长照着读两遍。这一部分不要给孩子看。
              </p>
            )}
            {ready.map((item, at) => (
              <div key={item.at} className="sheet-answer">
                <p>
                  <strong>{at + 1}.</strong>{" "}
                  {(item.qtype_name || item.combo.length > 0) && (
                    <span className="muted small">
                      {item.combo.length > 0
                        ? `${item.qtype_name}（${item.combo.join("、")}）　`
                        : `${item.qtype_name}　`}
                    </span>
                  )}
                  {exam && item.score != null && (
                    <span className="muted small">
                      （{scoreWord(item.score)} 分）　
                    </span>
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

type FillMark = "correct" | "partial" | "wrong" | "blank";

const FILL_MARKS: [FillMark, string][] = [
  ["correct", "做对"],
  ["partial", "半对"],
  ["wrong", "做错"],
  ["blank", "没做"],
];

/** 题干的开头一截：认出是哪道题就够了（公式记号去掉）。 */
function head(stem: string): string {
  return stem
    .replace(/\$[^$]*\$/g, "（式子）")
    .replace(/\\[a-zA-Z]+|[{}^_]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 36);
}

/** 练习卷做完了：把每道题的对错填进来，一键录成一份卷子（做错的进错题本、记进画像、写报告）。
 *  作文、阅读这类答案不唯一的题，把孩子的作答打进来，按采分点逐条批；改一稿再交（升格）在卷子页上。 */
function SheetFill({ sheet, ready }: { sheet: WorksheetView; ready: Ready[] }) {
  const navigate = useNavigate();
  // 按卷面上的题号记（从 0 数）：对错、得分、满分、作答。
  const [marks, setMarks] = useState<Record<number, FillMark | "">>({});
  const [scores, setScores] = useState<Record<number, string>>({});
  const [fulls, setFulls] = useState<Record<number, string>>({});
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [minutes, setMinutes] = useState("");
  const [examDate, setExamDate] = useState(isoDay());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const filled = ready.filter(
    (_, at) => marks[at] || scores[at]?.trim() || answers[at]?.trim(),
  ).length;

  async function fill() {
    // 至少给一样的题才发；题号用卷面上的（没出出来的不印，后面的往前排，所以不是它自己的编号）。
    const items = ready.flatMap((item, at) => {
      const mark = marks[at];
      const score = scores[at]?.trim() ?? "";
      const answer = answers[at]?.trim() ?? "";
      if (!mark && !score && !answer) return [];
      return [
        {
          at: item.at,
          ...(mark ? { mark } : {}),
          ...(score ? { score_got: Number(score) } : {}),
          ...(fulls[at]?.trim() ? { score_full: Number(fulls[at]) } : {}),
          ...(answer ? { answer_text: answer } : {}),
        },
      ];
    });
    if (items.length === 0) {
      setError("先填至少一道题的对错。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const view = await api.worksheets.fill(sheet.id, {
        items,
        minutes: minutes ? Number(minutes) : undefined,
        exam_date: examDate,
      });
      // 主观题要按采分点批，入库在后台走：到卷子页上等着看。
      navigate(`/papers/${view.paper.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="sheet-predict sheet-fill">
      <summary>孩子做完了？把对错填进来，一键录成卷子</summary>
      <p className="muted small">
        做错的会进错题本、记进画像，报告照卷子写。标着“按采分点批”的题（作文、阅读、简答），
        把孩子的作答打进来、得分留空，就一条一条采分点地批；家长自己给过分的，直接填得分。
      </p>
      <div className="row wrap">
        <label className="field inline">
          <span>做了多久</span>
          <input
            type="number"
            min={1}
            max={600}
            value={minutes}
            placeholder="分钟"
            onChange={(event) => setMinutes(event.target.value)}
          />
        </label>
        <label className="field inline">
          <span>哪天做的</span>
          <input
            type="date"
            value={examDate}
            onChange={(event) => setExamDate(event.target.value)}
          />
        </label>
      </div>
      <ol className="sheet-fill-list">
        {ready.map((item, at) => (
          <li key={item.at}>
            <div className="sheet-fill-head">
              <strong>第 {at + 1} 题</strong>
              <span className="muted small">{head(item.question.stem)}</span>
              {item.subjective && <span className="badge">按采分点批</span>}
            </div>
            <div className="row wrap">
              {FILL_MARKS.map(([mark, word]) => (
                <label key={mark} className="sheet-radio">
                  <input
                    type="radio"
                    name={`fill-${at}`}
                    checked={marks[at] === mark}
                    onChange={() =>
                      setMarks((previous) => ({ ...previous, [at]: mark }))
                    }
                  />
                  {word}
                </label>
              ))}
              {item.subjective && (
                <>
                  <label className="field inline number">
                    <span>得分</span>
                    <input
                      type="number"
                      min={0}
                      max={1000}
                      step={0.5}
                      value={scores[at] ?? ""}
                      placeholder="没给就留空"
                      onChange={(event) =>
                        setScores((previous) => ({
                          ...previous,
                          [at]: event.target.value,
                        }))
                      }
                    />
                  </label>
                  <label className="field inline number">
                    <span>满分</span>
                    <input
                      type="number"
                      min={0.5}
                      max={1000}
                      step={0.5}
                      value={fulls[at] ?? ""}
                      placeholder="10"
                      onChange={(event) =>
                        setFulls((previous) => ({
                          ...previous,
                          [at]: event.target.value,
                        }))
                      }
                    />
                  </label>
                </>
              )}
            </div>
            {item.subjective && (
              <textarea
                rows={3}
                value={answers[at] ?? ""}
                placeholder="把孩子的作答打进来（照纸上的抄一遍）"
                onChange={(event) =>
                  setAnswers((previous) => ({
                    ...previous,
                    [at]: event.target.value,
                  }))
                }
              />
            )}
          </li>
        ))}
      </ol>
      <div className="row wrap sheet-start">
        <button
          type="button"
          className="button primary"
          disabled={busy || filled === 0}
          onClick={() => void fill()}
        >
          {busy ? "正在录入…" : `回填入库（已填 ${filled} 道）`}
        </button>
        <span className="muted small">没填的题记成“没做”。</span>
      </div>
      {error && <p className="banner danger">{error}</p>}
    </details>
  );
}

/** 一块里的题：题号、题干、作答的地方。模拟卷里这一大题每题分数不一样的，题号后面标上分。
 *
 * heads 是这一块前面的标题（大题的标题、小标题）：它和第一道题的题干放在同一个不许拆开的块里，
 * 打印分页时标题永远跟着题走。作答的地方另起一行排在题干下面：题干放得下、横线放不下的时候，
 * 横线接着排到下一页，不把整道题推走，把这一页让空。横线和题干左对齐：照着看不见的题号留出左边。
 */
function Questions({
  items,
  exam,
  uneven,
  heads,
}: {
  items: [number, Ready][];
  exam: MockInfo | null;
  uneven: boolean;
  heads?: ReactNode;
}) {
  return (
    <ol className="sheet-questions">
      {items.map(([number, item], at) => {
        const no = (
          <>
            {number}.
            {exam && uneven && item.score != null && (
              <span className="sheet-score">
                （本题 {scoreWord(item.score)} 分）
              </span>
            )}
          </>
        );
        const body = (
          <div className="sheet-body">
            <div className="sheet-text">
              <RichText text={item.question.stem} />
              {item.focus && (
                <p className="sheet-focus no-print">（围绕：{item.focus}）</p>
              )}
              {/* 组合题串了哪几个知识点：只给家长看，不印在卷子上。 */}
              {item.combo.length > 0 && (
                <p className="sheet-focus no-print">
                  （组合：{item.combo.join("、")}）
                </p>
              )}
            </div>
          </div>
        );
        return (
          <li
            key={item.at}
            className={`sheet-question${item.question.stem.length > LONG || (item.qtype && !item.kp_id) ? " long" : ""}`}
          >
            <div className="sheet-keep">
              {at === 0 && heads}
              <div className="sheet-stem">
                <span className="sheet-no">{no}</span>
                {body}
              </div>
            </div>
            {/* 真卷的选择题旁边不留作答的地方；本来就不用作答的题（听力、选词填空）也不留。 */}
            {!(exam && item.qtype === "choice") && item.work !== "none" && (
              <div className="sheet-stem sheet-tail">
                <span className="sheet-no sheet-blank" aria-hidden>
                  {no}
                </span>
                <div className="sheet-body">
                  <Work item={item} />
                </div>
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}
