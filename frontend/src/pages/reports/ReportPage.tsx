import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, describeError } from "../../api";
import { day, span } from "../../labels";
import { useStudent } from "../../student";
import type { ReportKind, ReportView } from "../../types";
import { STATUS_CLASS } from "../papers/examWords";
import ExamSections from "./ExamSections";

type Row = {
  key: string;
  label: string;
  format?: (value: unknown, numbers: Record<string, unknown>) => string;
};

const tierWord = (value: unknown) => (value ? `第 ${value} 档` : "—");
const percent = (value: unknown) =>
  typeof value === "number" ? `${Math.round(value * 100)}%` : "—";

/** 报告里的数字各叫什么。按这个顺序列，没有的不列。 */
const NUMBERS: Record<ReportKind, Row[]> = {
  baseline: [
    { key: "items", label: "题数" },
    { key: "correct", label: "做对" },
    { key: "partial", label: "部分做对" },
    { key: "wrong", label: "做错" },
    { key: "blank", label: "没做" },
    { key: "unknown", label: "没判" },
    {
      key: "score",
      label: "得分",
      format: (value, numbers) => `${value} / ${numbers.total_score ?? "？"}`,
    },
    { key: "rate", label: "按题数算的得分率", format: percent },
    { key: "top_correct_tier", label: "做对的题最高到", format: tierWord },
  ],
  exam: [
    { key: "items", label: "题数" },
    { key: "correct", label: "做对" },
    { key: "partial", label: "部分做对" },
    { key: "wrong", label: "做错" },
    { key: "blank", label: "没做" },
    { key: "unknown", label: "没判" },
    {
      key: "score",
      label: "得分",
      format: (value, numbers) => `${value} / ${numbers.total_score ?? "？"}`,
    },
    { key: "rate", label: "按题数算的得分率", format: percent },
    { key: "top_correct_tier", label: "做对的题最高到", format: tierWord },
  ],
  weekly: [
    { key: "sessions", label: "次练习" },
    { key: "minutes", label: "分钟" },
    { key: "days", label: "天有练习" },
    { key: "practice", label: "次知识点练习" },
    { key: "review", label: "次错题复习" },
    { key: "diagnosis", label: "次补漏诊断" },
    { key: "help", label: "次解题辅导" },
    { key: "items", label: "道题" },
    { key: "solved", label: "道独立做对" },
    { key: "top_tier", label: "做对的题最高到", format: tierWord },
    { key: "reviews", label: "道错题重做了" },
    { key: "reviews_passed", label: "道过关" },
    { key: "reviews_failed", label: "道过几天再来" },
    { key: "mistakes_mastered", label: "道错题掌握了" },
    { key: "ups", label: "处升档" },
    { key: "downs", label: "处降档" },
    { key: "planned", label: "件事计划了" },
    { key: "planned_done", label: "件做完" },
    { key: "longest", label: "分钟单日最多" },
  ],
  monthly: [
    { key: "sessions", label: "次练习" },
    { key: "minutes", label: "分钟" },
  ],
  gap: [
    { key: "items", label: "个知识点" },
    { key: "mastered", label: "个稳" },
    { key: "shaky", label: "个不稳" },
    { key: "missing", label: "个不会" },
  ],
  bridge: [
    { key: "sessions", label: "次练习" },
    { key: "minutes", label: "分钟" },
    { key: "items", label: "道题" },
    { key: "solved", label: "道独立做对" },
    { key: "topics", label: "个知识点练过" },
    { key: "mastered", label: "个稳" },
    { key: "shaky", label: "个不稳" },
    { key: "missing", label: "个不会" },
  ],
};

const INTRO: Record<ReportKind, string> = {
  baseline: "数字由系统算，结论由诊断员写，都有卷子上的题作证。",
  exam: "数字由系统算，结论由诊断员写，都有卷子上的题作证。",
  weekly: "数字由系统从这一周的记录里算出来，每一条结论都能点回那几次练习。",
  monthly: "数字由系统从记录里算出来。",
  gap: "每个知识点做一道题，交一次就定。稳不稳由系统按这一道题来定，没有问模型。",
  bridge:
    "升年级的时候写的：上一学年各科练到哪儿了，数字由系统从记录里算出来，每一条都能点回练习。",
};

const EMPTY: Record<ReportKind, string> = {
  baseline:
    "诊断员这次没有下结论：多半是卷子上的题没挂知识点，可以去卷子里补上。",
  exam: "诊断员这次没有下结论：多半是卷子上的题没挂知识点，可以去卷子里补上。",
  weekly: "这一周没有练出结论来。",
  monthly: "还没有结论。",
  gap: "这次没有测出结论来。",
  bridge: "这一学年没有练出结论来。",
};

/** 得分要卷子填了总分才有得看。 */
function shown(row: Row, numbers: Record<string, unknown>) {
  if (row.key === "score")
    return numbers.score != null && numbers.total_score != null;
  return numbers[row.key] !== undefined && numbers[row.key] !== null;
}

/** 结论的依据。整句话是“知识点：状态。依据”，抬头已经写了知识点和状态，这里只留依据。 */
function reason(conclusion: ReportView["conclusions"][number]) {
  const lead = `${conclusion.kp_name}：${conclusion.status_word}。`;
  return conclusion.text.startsWith(lead)
    ? conclusion.text.slice(lead.length)
    : conclusion.text;
}

/** 证据点回哪里：卷子上的原题，或者那一次练习。不是这个学生的记录就没有入口。 */
function target(proof: ReportView["conclusions"][number]["evidence"][number]) {
  if (proof.path) return proof.path;
  if (proof.paper_id) return `/papers/${proof.paper_id}?item=${proof.id}`;
  return null;
}

export default function ReportPage() {
  const { id } = useParams();
  // 按编号绑定：换到另一份报告，页面里的状态从头来。
  return <ReportSheet key={id ?? "0"} id={Number(id)} />;
}

function ReportSheet({ id }: { id: number }) {
  const { current, subjectName } = useStudent();
  const [report, setReport] = useState<ReportView | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.reports
      .view(Number(id), current?.id)
      .then(setReport)
      .catch((reason) => setError(describeError(reason)));
  }, [id, current?.id]);

  if (error) {
    return (
      <>
        <h1 className="page-title">报告</h1>
        <p className="banner danger">{error}</p>
      </>
    );
  }
  if (!report) return <h1 className="page-title">报告</h1>;

  const numbers = report.numbers;
  const focus = report.conclusions.filter((conclusion) => conclusion.focus);
  const rows = NUMBERS[report.kind] ?? NUMBERS.monthly;
  const when =
    report.kind === "weekly"
      ? span(report.period_start, report.period_end)
      : day(report.period_end);

  return (
    <>
      <div className="row between wrap">
        <div>
          <h1 className="page-title">
            {report.kind_word}{" "}
            <span className="badge">{subjectName(report.subject)}</span>
            <span className="muted"> · {when}</span>
          </h1>
          <p className="muted">{INTRO[report.kind] ?? ""}</p>
        </div>
        <Link className="link" to="/growth?tab=reports">
          ← 所有的报告
        </Link>
      </div>

      <div className="row stats">
        {rows
          .filter((row) => shown(row, numbers))
          .map((row) => (
            <div className="stat" key={row.key}>
              <strong>
                {row.format
                  ? row.format(numbers[row.key], numbers)
                  : String(numbers[row.key])}
              </strong>{" "}
              {row.label}
            </div>
          ))}
      </div>

      <section className="card">
        {report.narrative.split("\n").map((line) => (
          <p key={line}>{line}</p>
        ))}
        {report.conclusions.length === 0 && (
          <p className="muted">{EMPTY[report.kind] ?? ""}</p>
        )}
      </section>

      {focus.length > 0 && (
        <section className="card">
          <h2>
            {report.kind === "weekly"
              ? "下周先练这几个"
              : report.kind === "bridge"
                ? "开学先补这几个"
                : "先补这几个"}
          </h2>
          <div className="row wrap">
            {focus.map((conclusion) => (
              <span
                key={conclusion.kp_id ?? conclusion.text}
                className="chip selected"
              >
                {conclusion.kp_name}
              </span>
            ))}
          </div>
        </section>
      )}

      {/* 卷子本身的账：和上一张比有没有长进，按档、按章、按题型考得怎么样。 */}
      {report.exam && <ExamSections exam={report.exam} numbers={numbers} />}

      <section className="card">
        <h2>每一条结论</h2>
        <ul className="findings">
          {report.conclusions.map((conclusion, at) => (
            <li key={at}>
              <div className="row wrap">
                <strong>{conclusion.kp_name}</strong>
                <span
                  className={STATUS_CLASS[conclusion.status ?? ""] ?? "badge"}
                >
                  {conclusion.status_word}
                </span>
                {typeof conclusion.start_tier === "number" && (
                  <span className="badge primary">
                    从第 {conclusion.start_tier} 档练起
                  </span>
                )}
              </div>
              {reason(conclusion) && <p>{reason(conclusion)}</p>}
              {conclusion.evidence.length > 0 && (
                <div className="proofs">
                  {conclusion.evidence.map((proof, index) => {
                    const to = target(proof);
                    return to ? (
                      <Link
                        key={`${proof.kind}-${proof.id}-${index}`}
                        className="proof"
                        to={to}
                        title={`回到${proof.label}`}
                      >
                        {proof.url ? <img src={proof.url} alt="" /> : null}
                        <span>{proof.label}</span>
                      </Link>
                    ) : (
                      <span
                        key={`${proof.kind}-${proof.id}-${index}`}
                        className="proof"
                      >
                        <span>{proof.label}</span>
                      </span>
                    );
                  })}
                </div>
              )}
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}
