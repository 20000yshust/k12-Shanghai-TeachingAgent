// 作者: Niles Yang，商用必究
import { day } from "../../labels";
import type {
  ExamCounts,
  ExamGroup,
  LossLedger,
  ReportView,
} from "../../types";
import ProofLink from "../papers/ProofLink";
import {
  BASIS_NOTE,
  BASIS_WORD,
  moved,
  percent,
  STATUS_CLASS,
} from "../papers/examWords";

type Shape = NonNullable<ReportView["exam"]>["shape"];
type Compare = Exclude<NonNullable<ReportView["exam"]>["compare"], null>;

const GROUP_WORDS: Record<ExamGroup, string> = {
  improved: "从不稳、不会到稳了",
  regressed: "原来稳的，这次不稳了",
  new_weak: "这次考到，不稳、不会",
  still_weak: "两次都不稳、不会",
  not_tested: "上次不稳、不会，这次没考到",
  unjudged: "这次考到了，诊断员还没下结论",
  solid: "两次都稳",
};
// 最要紧的先说：进步的、退步的，然后是这次新暴露的、一直没会的。
const GROUP_ORDER: ExamGroup[] = [
  "improved",
  "regressed",
  "new_weak",
  "still_weak",
  "not_tested",
  "unjudged",
  "solid",
];

const FALLBACK_TITLE = "一份没起名字的卷子";

/** 涨落的颜色。 */
function deltaClass(delta: number): string {
  return delta > 0 ? "exam-up" : delta < 0 ? "exam-down" : "";
}

const MARKS = [
  ["correct", "对", "badge ok"],
  ["partial", "部分对", "badge warn"],
  ["wrong", "错", "badge danger"],
  ["blank", "没做", "badge muted"],
] as const;

/** 一行里的对错：只列有数的那几种。 */
function Marks({ row }: { row: ExamCounts }) {
  const shown = MARKS.filter(([mark]) => row[mark] > 0);
  return (
    <span className="exam-marks">
      {shown.length === 0 ? (
        <span className="muted">—</span>
      ) : (
        shown.map(([mark, word, className]) => (
          <span key={mark} className={className}>
            {word} {row[mark]}
          </span>
        ))
      )}
    </span>
  );
}

/** 按难度档、按章、按题型的一张小表。standing 有值的那张多一列“稳不稳”。 */
function ShapeTable({
  title,
  first,
  rows,
}: {
  title: string;
  first: string;
  rows: {
    key: string;
    name: string;
    counts: ExamCounts;
    few?: boolean;
    standing?: string;
  }[];
}) {
  const judged = rows.some((row) => row.standing !== undefined);
  return (
    <div>
      <h3>{title}</h3>
      <table className="data exam-table">
        <thead>
          <tr>
            <th>{first}</th>
            <th>题数</th>
            <th>对错</th>
            <th>得分率</th>
            {judged && <th>稳不稳</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}>
              <td>{row.name}</td>
              <td>{row.counts.items}</td>
              <td>
                <Marks row={row.counts} />
              </td>
              <td>{percent(row.counts.rate)}</td>
              {judged && (
                <td>
                  {row.standing === "稳" ? (
                    <span className="badge ok">稳</span>
                  ) : row.standing === "不稳" ? (
                    <span className="badge warn">不稳</span>
                  ) : (
                    <span
                      className="muted"
                      title={
                        row.few
                          ? "这一档只考了一道，说明不了什么"
                          : "考了两三道，对得不够多，说明不了什么"
                      }
                    >
                      说不准
                    </span>
                  )}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ShapeTables({ shape }: { shape: Shape }) {
  return (
    <div className="exam-scroll">
      <div className="exam-tables">
        <ShapeTable
          title="按难度档"
          first="档位"
          rows={shape.tiers.map((row) => ({
            key: String(row.tier),
            name: row.name,
            counts: row,
            few: row.few,
            standing: row.word ?? (row.steady ? "稳" : "说不准"),
          }))}
        />
        <ShapeTable
          title="按章"
          first="章"
          rows={shape.chapters.map((row) => ({
            key: row.chapter,
            name: row.chapter,
            counts: row,
          }))}
        />
        <ShapeTable
          title="按题型"
          first="题型"
          rows={shape.kinds.map((row) => ({
            key: row.kind,
            name: row.name,
            counts: row,
          }))}
        />
      </div>
    </div>
  );
}

function CompareSection({ compare }: { compare: Compare }) {
  const done = Object.values(compare.practice);
  const practised = done.reduce((sum, entry) => sum + entry.items, 0);
  const clean = done.reduce((sum, entry) => sum + entry.clean, 0);
  const word = moved(compare.change);
  return (
    <section className="card">
      <h2>和上一张卷子比</h2>
      <p>
        上一张是 {day(compare.previous.day)} 的《
        {compare.previous.title || FALLBACK_TITLE}》，隔了 {compare.days} 天。
        {BASIS_WORD[compare.basis]}的得分率：{percent(compare.before_rate)} →{" "}
        {percent(compare.now_rate)}
        {word ? (
          <>
            ，
            <strong className={deltaClass(compare.change ?? 0)}>{word}</strong>
            。
          </>
        ) : (
          "。有一份算不出来，这次比不了。"
        )}
      </p>
      <p className="muted small">
        {practised > 0
          ? `两次考试之间，这一科练了 ${practised} 道题，独立做对 ${clean} 道。`
          : "两次考试之间没有练过这一科。"}
      </p>

      {GROUP_ORDER.map((group) => {
        const rows = compare.groups[group] ?? [];
        if (rows.length === 0) return null;
        return (
          <div className="exam-group" key={group}>
            <h3>{GROUP_WORDS[group]}</h3>
            <ul className="findings">
              {rows.map((row) => (
                <li key={row.kp_id}>
                  <div className="row wrap">
                    <strong>{row.name}</strong>
                    {row.before_word && (
                      <span
                        className={STATUS_CLASS[row.before ?? ""] ?? "badge"}
                      >
                        {row.before_word}
                      </span>
                    )}
                    {row.before_word && <span className="muted">→</span>}
                    <span
                      className={STATUS_CLASS[row.now ?? ""] ?? "badge muted"}
                    >
                      {row.now_word || "这次没考到"}
                    </span>
                    {row.practised.items > 0 && (
                      <span className="badge muted">
                        中间练了 {row.practised.items} 道
                      </span>
                    )}
                  </div>
                  {(row.before_items.length > 0 ||
                    row.now_items.length > 0) && (
                    <div className="row wrap">
                      {row.before_items.length > 0 && (
                        <span className="muted small">上次：</span>
                      )}
                      {row.before_items.map((proof) => (
                        <ProofLink
                          key={proof.id}
                          proof={proof}
                          title="回到上一张卷子上的这道题"
                        />
                      ))}
                      {row.now_items.length > 0 && (
                        <span className="muted small">这次：</span>
                      )}
                      {row.now_items.map((proof) => (
                        <ProofLink key={proof.id} proof={proof} />
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </div>
        );
      })}

      {compare.chapters.length > 0 && (
        <>
          <h3>每一章，上次和这次</h3>
          <table className="data">
            <thead>
              <tr>
                <th>章</th>
                <th>上次</th>
                <th>这次</th>
                <th>变化</th>
              </tr>
            </thead>
            <tbody>
              {compare.chapters.map((row) => {
                const delta =
                  row.before === null || row.now === null
                    ? null
                    : Math.round((row.now - row.before) * 100);
                return (
                  <tr key={row.chapter}>
                    <td>{row.chapter}</td>
                    <td>{percent(row.before)}</td>
                    <td>{percent(row.now)}</td>
                    <td>
                      {delta === null ? (
                        "—"
                      ) : (
                        <span className={deltaClass(delta)}>
                          {delta > 0 ? `+${delta}` : delta} 个百分点
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}

const scoreWord = (score: number) =>
  Number.isInteger(score) ? String(score) : score.toFixed(1);

/** 失分结构账：丢的分落在底盘、中档还是上限，哪种错因丢得多，有几分是书写规范丢的。
 *  同样丢 20 分，丢在底盘和丢在压轴，接下来该练的正好相反。 */
function LedgerSection({ ledger }: { ledger: LossLedger }) {
  return (
    <section className="card">
      <h2>分丢在哪</h2>
      <div className="row wrap stats">
        <div className="stat">
          <strong>{scoreWord(ledger.lost)}</strong> 分没拿到
        </div>
        {ledger.minutes !== null && ledger.minutes > 0 && (
          <div className="stat">
            <strong>{ledger.minutes}</strong> 分钟做完
          </div>
        )}
        <div className="stat">
          <strong>{scoreWord(ledger.standard_lost)}</strong> 分是书写规范丢的
        </div>
      </div>
      <div className="profile-aspects">
        {ledger.tiers.map((row) => (
          <div key={row.code} className="profile-bar">
            <div className="row between">
              <span>{row.name}</span>
              <span className="muted small">
                {scoreWord(row.lost)} 分 · {percent(row.share)}
              </span>
            </div>
            <div className="bar">
              <span style={{ width: `${Math.round(row.share * 100)}%` }} />
            </div>
            <span className="muted small">{row.note}</span>
          </div>
        ))}
      </div>
      {ledger.errors.length > 0 && (
        <div className="row wrap">
          <span className="muted small">按错因：</span>
          {ledger.errors.map((row) => (
            <span key={row.error_type} className="chip static">
              {row.name} {scoreWord(row.lost)} 分
            </span>
          ))}
        </div>
      )}
      {!ledger.by_points && (
        <p className="muted small">
          这份卷子的题没写分值，按题数算：没做对一道算丢一道，半对算半道。
        </p>
      )}
      <p>{ledger.advice}</p>
    </section>
  );
}

/** 起点报告、考后复盘里，卷子本身的账：分丢在哪、按档、按章、按题型考得怎么样，和上一张比怎么样。 */
export default function ExamSections({
  exam,
  numbers,
}: {
  exam: NonNullable<ReportView["exam"]>;
  numbers: Record<string, unknown>;
}) {
  const shape = exam.shape;
  const score = typeof numbers.score === "number" ? numbers.score : null;
  const total =
    typeof numbers.total_score === "number" ? numbers.total_score : null;
  const rate = typeof numbers.rate === "number" ? numbers.rate : null;
  return (
    <>
      {exam.ledger && <LedgerSection ledger={exam.ledger} />}
      {exam.compare ? (
        <CompareSection compare={exam.compare} />
      ) : (
        <section className="card">
          <h2>和上一张卷子比</h2>
          <p className="muted">
            这是这一科的第一份卷子。录了下一份，这里会列出每个知识点是进步了、退步了，还是一直没会。
          </p>
        </section>
      )}

      <section className="card">
        <h2>这张卷子的样子</h2>
        <div className="row wrap stats">
          <div className="stat">
            <strong>{score ?? "没填"}</strong>
            {score !== null ? ` / ${total ?? "？"}` : ""} 卷面得分
          </div>
          <div className="stat">
            <strong>{percent(shape.points?.rate)}</strong> 按分值
            {shape.points ? `（${shape.points.items} 道题写了分值）` : ""}
          </div>
          <div className="stat">
            <strong>{percent(rate)}</strong> 按题数
          </div>
        </div>
        <p className="muted small">{BASIS_NOTE}</p>
        <ShapeTables shape={shape} />
      </section>
    </>
  );
}
