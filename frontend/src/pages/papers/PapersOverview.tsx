// 作者: Niles Yang，商用必究
import { Link } from "react-router-dom";
import { useTierNames } from "../../boot";
import { day, tierLabel } from "../../labels";
import { useStudent } from "../../student";
import type {
  ExamBasis,
  ExamProof,
  ExamSubject,
  ExamWeak,
  PapersOverview,
  Tier,
} from "../../types";
import ProofLink from "./ProofLink";
import {
  BASIS_NOTE,
  BASIS_WORD,
  moved,
  percent,
  practisedWord,
  tone,
} from "./examWords";

const ATTENTION_CLASS: Record<string, string> = {
  confirming: "warn",
  stalled: "danger",
  report_pending: "warn",
};

const FALLBACK_TITLE = "一份没起名字的卷子";

type Plotted = ExamSubject["trend"][number] & { index: number; value: number };

/** 涨落的那句话：和同一科上一张比，按哪个口径比的。 */
function compared(entry: ExamSubject): string {
  const compare = entry.compare;
  const previous = entry.previous;
  if (!compare || !previous) {
    return "这一科的第一份卷子：录了下一份，就能看出有没有长进。";
  }
  const earlier = `${day(previous.day)} 的《${previous.title || FALLBACK_TITLE}》`;
  const word = moved(compare.change);
  return word
    ? `和上一张比${word}（${BASIS_WORD[compare.basis]}）。上一张是 ${earlier}。`
    : `上一张是 ${earlier}。${BASIS_WORD[compare.basis]}的得分率有一份算不出来，这次比不了。`;
}

/** 各次考试的得分率，一份卷子一个点。算不出来的那一份不画点，线也在那里断开。 */
function Trend({
  points,
  basis,
}: {
  points: ExamSubject["trend"];
  basis: ExamBasis;
}) {
  const width = 320;
  const height = 104;
  const left = 26;
  const right = 26;
  const top = 20;
  const bottom = 24;
  const span = Math.max(points.length - 1, 1);
  const x = (index: number) => left + (index / span) * (width - left - right);
  const y = (value: number) => top + (1 - value) * (height - top - bottom);
  const drawn = points
    .map((point, index) => ({ ...point, index }))
    .filter((point): point is Plotted => point.value !== null);
  if (drawn.length === 0) {
    return (
      <p className="muted small">这些卷子上的题还没判对错，画不出趋势。</p>
    );
  }
  // 线段：遇到算不出的那一份就断开。
  const lines: string[][] = [];
  let line: string[] = [];
  points.forEach((point, index) => {
    if (point.value === null) {
      if (line.length > 1) lines.push(line);
      line = [];
    } else {
      line.push(`${x(index)},${y(point.value)}`);
    }
  });
  if (line.length > 1) lines.push(line);
  const first = drawn[0];
  const last = drawn[drawn.length - 1];
  const single = first.index === last.index;
  // 日子写在两头；卷子不多的时候每一份都写。
  const labelled = (index: number) =>
    points.length <= 5 || index === 0 || index === points.length - 1;
  return (
    <svg
      className="exam-trend"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`各次考试的得分率（${BASIS_WORD[basis]}）`}
    >
      <line
        className="exam-trend-base"
        x1={left - 10}
        y1={height - bottom}
        x2={width - right + 10}
        y2={height - bottom}
      />
      {lines.map((segment, at) => (
        <polyline
          key={at}
          className="exam-trend-line"
          points={segment.join(" ")}
        />
      ))}
      {drawn.map((point) => (
        <g key={point.paper_id}>
          <circle
            className="exam-trend-dot"
            cx={x(point.index)}
            cy={y(point.value)}
            r={4.5}
          >
            <title>
              {day(point.day)}：{percent(point.value)}（{BASIS_WORD[basis]}）
            </title>
          </circle>
          {labelled(point.index) && (
            <text
              className="exam-trend-label"
              x={x(point.index)}
              y={height - 7}
              textAnchor={
                single ? "middle" : point.index === 0 ? "start" : "end"
              }
            >
              {day(point.day)}
            </text>
          )}
        </g>
      ))}
      <text
        className="exam-trend-value"
        x={x(first.index)}
        y={y(first.value) - 9}
        textAnchor={single ? "middle" : "start"}
      >
        {percent(first.value)}
      </text>
      {!single && (
        <text
          className="exam-trend-value"
          x={x(last.index)}
          y={y(last.value) - 9}
          textAnchor="end"
        >
          {percent(last.value)}
        </text>
      )}
    </svg>
  );
}

function WeakRow({ row }: { row: ExamWeak }) {
  return (
    <li>
      <div className="row wrap">
        <strong>{row.name}</strong>
        <span
          className={row.status === "missing" ? "badge danger" : "badge warn"}
        >
          {row.status_word}
        </span>
        {row.settled && <span className="badge ok">练稳了</span>}
        <span className="muted small">
          《{row.paper_title || FALLBACK_TITLE}》{day(row.day)}考到的
        </span>
      </div>
      <div className="row wrap">
        {row.items.map((proof: ExamProof) => (
          <ProofLink key={proof.id} proof={proof} />
        ))}
        <span className="muted small">
          {row.settled
            ? "考完以后在练习里练稳了，等下一次考到再看。"
            : practisedWord(row.practised)}
        </span>
      </div>
    </li>
  );
}

function SubjectCard({
  entry,
  name,
  tiers,
}: {
  entry: ExamSubject;
  name: string;
  tiers: Tier[];
}) {
  const latest = entry.latest;
  return (
    <article className="card exam-subject">
      <div className="row between wrap">
        <h2>
          {name} <span className="muted small">录了 {entry.papers} 份</span>
        </h2>
        <Link className="link" to={`/papers/${latest.paper_id}`}>
          最近一次：《{latest.title || FALLBACK_TITLE}》→
        </Link>
      </div>
      <p className="muted small">
        {day(latest.day)}考的，一共 {latest.items} 道题。
      </p>
      <div className="row wrap stats">
        <div className="stat">
          <strong>{latest.score ?? "没填"}</strong>
          {latest.score !== null
            ? ` / ${latest.total_score ?? "？"} 分`
            : ""}{" "}
          卷面得分
        </div>
        <div className="stat">
          <strong>{percent(latest.points?.rate)}</strong> 按分值
        </div>
        <div className="stat">
          <strong>{percent(latest.rate)}</strong> 按题数
        </div>
        <div className="stat">
          <strong>
            {entry.solid_tier ? tierLabel(tiers, entry.solid_tier) : "还说不准"}
          </strong>{" "}
          {entry.solid_tier ? "稳到这里" : "稳到第几档"}
        </div>
      </div>
      <p>{compared(entry)}</p>
      {latest.points === null && (
        <p className="muted small">卷面上的题没有写分值，算不出“按分值”。</p>
      )}
      <Trend points={entry.trend} basis={entry.trend_basis} />

      {entry.weak.length > 0 && (
        <>
          <h3>到现在还不稳、不会的</h3>
          <ul className="exam-weak">
            {entry.weak.map((row) => (
              <WeakRow key={row.kp_id} row={row} />
            ))}
          </ul>
        </>
      )}
      {entry.chapters.length > 0 && (
        <>
          <h3>每一章最近一次考得怎么样</h3>
          <div className="row wrap">
            {entry.chapters.map((row) => (
              <span
                key={row.chapter}
                className={`exam-chapter ${tone(row.rate)}`}
                title={`《${row.paper_title || FALLBACK_TITLE}》${day(row.day)}：${row.items} 道题`}
              >
                {row.chapter} <strong>{percent(row.rate)}</strong>
              </span>
            ))}
          </div>
        </>
      )}
    </article>
  );
}

/** 试卷页最上面那块：要家长动手的卷子、各科到现在的状况、每一次考试。 */
export default function PapersOverview({ found }: { found: PapersOverview }) {
  const { subjectName } = useStudent();
  const tiersOf = useTierNames();
  if (found.subjects.length === 0 && found.attention.length === 0) {
    return (
      <p className="muted small exam-hint">
        录进来的卷子会在这里汇总：各科考得怎么样、和上一次比有没有长进。
      </p>
    );
  }
  return (
    <>
      {found.attention.length > 0 && (
        <div className="exam-attention">
          {found.attention.map((row) => (
            <Link
              key={row.paper_id}
              className={`banner ${ATTENTION_CLASS[row.what] ?? "warn"}`}
              to={`/papers/${row.paper_id}`}
            >
              {subjectName(row.subject)} · 《{row.title || FALLBACK_TITLE}》
              {row.word} →
            </Link>
          ))}
        </div>
      )}

      {found.subjects.length > 0 && (
        <div className="exam-subjects">
          {found.subjects.map((entry) => (
            <SubjectCard
              key={entry.subject}
              entry={entry}
              name={subjectName(entry.subject)}
              tiers={tiersOf(entry.subject)}
            />
          ))}
        </div>
      )}

      {found.history.length > 0 && (
        <section className="card">
          <h2>每一次考试</h2>
          <div className="exam-scroll">
            <table className="data exam-history">
              <thead>
                <tr>
                  <th>考试日期</th>
                  <th>科目</th>
                  <th>卷子</th>
                  <th>卷面得分</th>
                  <th>按分值</th>
                  <th>按题数</th>
                  <th>比上一张</th>
                  <th>报告</th>
                </tr>
              </thead>
              <tbody>
                {found.history.map((row) => (
                  <tr key={row.paper_id}>
                    <td>{day(row.day)}</td>
                    <td>{subjectName(row.subject)}</td>
                    <td>
                      <Link className="link" to={`/papers/${row.paper_id}`}>
                        {row.title || FALLBACK_TITLE}
                      </Link>
                    </td>
                    <td>
                      {row.score !== null
                        ? `${row.score} / ${row.total_score ?? "？"}`
                        : "没填"}
                    </td>
                    <td>
                      {row.points ? percent(row.points.rate) : "题上没写分值"}
                    </td>
                    <td>{percent(row.rate)}</td>
                    <td>
                      {row.change === null || row.change === undefined ? (
                        <span className="muted">第一份</span>
                      ) : (
                        <>
                          <span
                            className={
                              row.change > 0
                                ? "exam-up"
                                : row.change < 0
                                  ? "exam-down"
                                  : ""
                            }
                          >
                            {moved(row.change)}
                          </span>
                          <span className="muted small">
                            {" "}
                            {BASIS_WORD[row.basis ?? "items"]}
                          </span>
                        </>
                      )}
                    </td>
                    <td>
                      {row.report_id ? (
                        <Link className="link" to={`/reports/${row.report_id}`}>
                          看报告 →
                        </Link>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted small">{BASIS_NOTE}</p>
        </section>
      )}
    </>
  );
}
