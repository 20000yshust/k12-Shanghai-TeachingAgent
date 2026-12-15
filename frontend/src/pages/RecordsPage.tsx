// 作者: Niles Yang，商用必究
import { Fragment, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, describeError } from "../api";
import RichText from "../components/RichText";
import { useBoot, useTierNames } from "../boot";
import { moment, readable, tierLabel } from "../labels";
import { useStudent } from "../student";
import type {
  BankOverview,
  ConfirmationRow,
  DecisionRow,
  Question,
  Tier,
} from "../types";

type Tab = "pending" | "decisions" | "questions";

const TABS: [Tab, string][] = [
  ["pending", "待确认"],
  ["decisions", "拦截记录"],
  ["questions", "题库抽检"],
];

/** 这一页自己那几栏记在 ?list= 上（?tab= 是外层“概览 / 待处理”用的）：从别的页面带着过来，直接落在那一栏上。 */
function firstTab(wanted: string | null): Tab {
  return TABS.find(([key]) => key === wanted)?.[0] ?? "pending";
}

// 公共库：谁都能练的；private：只留在某个孩子自己题库里的。
const SCOPES: [string, string][] = [
  ["", "全部"],
  ["public", "公共库"],
  ["private", "只留给自己"],
];

const SOURCES: [string, string][] = [
  ["", "全部来源"],
  ["coach", "教练出的"],
  ["paper", "卷子上录的"],
];

const KINDS: Record<string, string> = {
  work_read: "作答读得对不对",
  question_read: "题目读得对不对",
  grading: "请人判断对错",
};

const HANDLED: Record<string, string> = {
  accepted: "确认无误",
  edited: "改过后确认",
  rejected: "读错了，重来",
};

const DECISION_STATUS: [string, string][] = [
  ["", "全部"],
  ["rewritten", "被改写"],
  ["fallback", "用了兜底"],
  ["failed", "失败"],
  ["accepted", "采纳"],
];

const BADGE: Record<string, string> = {
  rewritten: "warn",
  fallback: "warn",
  failed: "danger",
  accepted: "ok",
};

const PURPOSES: Record<string, string> = {
  coaching: "教练回话",
  grading: "批改",
  reading: "读图",
  setting: "出题",
  summarising: "小结",
  tagging: "标注",
  verifying: "验题",
  diagnosing: "诊断",
  recommending: "推荐",
  planning: "商量周计划",
  review_order: "排讲评次序",
  consolidating: "整理长期记忆",
  lettering: "写月报",
  // 推荐员给拓展库里的材料写摘要、挂知识点。
  digesting: "写摘要",
};

export default function RecordsPage() {
  const [params, setParams] = useSearchParams();
  // 开着哪一栏照地址走，不另记一份：从别的页面带着 ?list= 过来就落在那一栏上，换了栏地址也跟着变。
  const tab = firstTab(params.get("list"));
  // 换栏只改 ?list=，地址上别的参数（外层开着哪一栏）留着；也不另占一格来历，按“后退”直接回到上一页。
  function pick(next: Tab) {
    const nextParams = new URLSearchParams(params);
    nextParams.set("list", next);
    setParams(nextParams, { replace: true });
  }

  return (
    <>
      <h1 className="page-title">练习记录</h1>
      <p className="muted">
        孩子练的时候，哪些事等他确认、模型哪些话被拦了下来、题库里有哪些题，都在这里。
      </p>
      <div className="segmented">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={tab === key ? "selected" : ""}
            onClick={() => pick(key)}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "pending" && <Pending />}
      {tab === "decisions" && <Decisions />}
      {tab === "questions" && <Questions />}
    </>
  );
}

function useNames() {
  const { students } = useStudent();
  return (id: number) =>
    students.find((student) => student.id === id)?.name ?? `档案 ${id}`;
}

function Pending() {
  const name = useNames();
  const [rows, setRows] = useState<ConfirmationRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.confirmations
      .list()
      .then(setRows)
      .catch((reason) => setError(describeError(reason)));
  }, []);

  const waiting = (rows ?? []).filter((row) => row.status === "pending");
  const handled = (rows ?? [])
    .filter((row) => row.status !== "pending")
    .slice(0, 20);

  return (
    <>
      {error && <p className="banner danger">{error}</p>}
      {rows && waiting.length === 0 && (
        <p className="banner ok">没有等你确认的事。</p>
      )}
      <div className="cards">
        {waiting.map((row) => {
          const photo = row.payload.artifact_id
            ? api.files.url(row.payload.artifact_id)
            : "";
          return (
            <article key={row.id} className="student-card">
              <div className="row between wrap">
                <h2>{name(row.student_id)}</h2>
                <span className="muted small">{moment(row.created_at)}</span>
              </div>
              <span className="badge warn">{KINDS[row.kind] ?? row.kind}</span>
              {row.payload.lines && (
                <ul className="muted small">
                  {row.payload.lines.map((line, index) => (
                    <li key={index}>{line}</li>
                  ))}
                </ul>
              )}
              {row.payload.stem !== undefined && (
                <p className="muted small">
                  {row.payload.stem || "（没读出题目）"}
                </p>
              )}
              <div className="row wrap">
                {photo && (
                  <a href={photo} target="_blank" rel="noreferrer">
                    看照片
                  </a>
                )}
                {row.session_id && (
                  <Link
                    className="button primary"
                    to={`/practice/${row.session_id}`}
                  >
                    去练习页处理
                  </Link>
                )}
              </div>
            </article>
          );
        })}
      </div>
      {handled.length > 0 && (
        <section className="card">
          <h2>最近处理过的</h2>
          <ul className="history">
            {handled.map((row) => (
              <li key={row.id} className="row between wrap">
                <span>
                  {name(row.student_id)} · {KINDS[row.kind] ?? row.kind}
                </span>
                <span className="muted small">
                  {moment(row.created_at)} · {HANDLED[row.status] ?? row.status}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function Decisions() {
  const name = useNames();
  const { students } = useStudent();
  const [who, setWho] = useState("");
  const [status, setStatus] = useState("");
  const [role, setRole] = useState("");
  const [rows, setRows] = useState<DecisionRow[]>([]);
  const [total, setTotal] = useState(0);
  const [roles, setRoles] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .decisions({
        student_id: who ? Number(who) : undefined,
        status,
        role,
        limit: 100,
      })
      .then((page) => {
        if (cancelled) return;
        setRows(page.rows);
        setTotal(page.total);
        setRoles(page.roles);
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [who, status, role]);

  return (
    <>
      {error && <p className="banner danger">{error}</p>}
      <div className="row wrap toolbar">
        <label className="field inline">
          <span>孩子</span>
          <select value={who} onChange={(event) => setWho(event.target.value)}>
            <option value="">全部</option>
            {students.map((student) => (
              <option key={student.id} value={student.id}>
                {student.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field inline">
          <span>角色</span>
          <select
            value={role}
            onChange={(event) => setRole(event.target.value)}
          >
            <option value="">全部</option>
            {Object.entries(roles).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <div className="row wrap">
          {DECISION_STATUS.map(([value, label]) => (
            <button
              key={value}
              type="button"
              className={status === value ? "chip selected" : "chip"}
              onClick={() => setStatus(value)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <p className="muted small">
        共 {total}{" "}
        条。模型说的每一句话都要过一道关卡：越线的会被改写，说不出来的有固定的兜底话。点一行看前后对比。
      </p>
      {rows.length === 0 ? (
        <p className="muted">没有记录。</p>
      ) : (
        <table className="data">
          <thead>
            <tr>
              <th>时间</th>
              <th>孩子</th>
              <th>角色</th>
              <th>结果</th>
              <th>在做什么</th>
              <th>耗时</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <Fragment key={row.id}>
                <tr
                  className="clickable"
                  onClick={() => setOpen(open === row.id ? null : row.id)}
                >
                  <td>{moment(row.ts)}</td>
                  <td>{name(row.student_id)}</td>
                  <td>{row.role}</td>
                  <td>
                    <span className={`badge ${BADGE[row.status] ?? "muted"}`}>
                      {row.status_label}
                    </span>
                  </td>
                  <td>{PURPOSES[row.purpose] ?? row.purpose}</td>
                  <td>
                    {(row.latency_ms / 1000).toFixed(1)} 秒
                    {row.attempts > 1 ? `（试了 ${row.attempts} 次）` : ""}
                  </td>
                </tr>
                {open === row.id && (
                  <tr className="detail">
                    <td colSpan={6}>
                      {row.error && (
                        <p className="banner danger">{row.error}</p>
                      )}
                      {row.changes.length > 0 && (
                        <ul className="notes">
                          {row.changes.map((change, index) => (
                            <li key={index}>
                              <strong>{change.rule}</strong>：{change.note}
                            </li>
                          ))}
                        </ul>
                      )}
                      <div className="grid-2">
                        <div>
                          <p className="muted small">模型原本说的</p>
                          <pre>{readable(row.proposal)}</pre>
                        </div>
                        <div>
                          <p className="muted small">最后用的</p>
                          <pre>{readable(row.final)}</pre>
                        </div>
                      </div>
                      {row.session_id && (
                        <Link
                          className="button ghost"
                          to={`/practice/${row.session_id}`}
                        >
                          打开那次练习
                        </Link>
                      )}
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

const SHOWN = 200;

function Questions() {
  const boot = useBoot();
  const { students } = useStudent();
  const tiers: Tier[] = boot?.subjects[0]?.difficulty_tiers ?? [];
  // 题库里各科的题都有：档位的名字照每道题自己的学科说。
  const tiersOf = useTierNames();
  const [subject, setSubject] = useState("");
  const [status, setStatus] = useState("active");
  const [scope, setScope] = useState("");
  const [owner, setOwner] = useState("");
  const [tag, setTag] = useState("");
  const [source, setSource] = useState("");
  const [tier, setTier] = useState("");
  const [rows, setRows] = useState<Question[]>([]);
  const [total, setTotal] = useState(0);
  const [tags, setTags] = useState<BankOverview["tags"]>([]);
  const [overview, setOverview] = useState<BankOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  // 下架、改标签之后让清单重新读一遍。
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api.questions.list({
        status,
        scope,
        student_id: owner ? Number(owner) : undefined,
        tag,
        source,
        subject,
        tier: tier ? Number(tier) : undefined,
        limit: SHOWN,
      }),
      api.questions.tags(),
      api.questions.overview(),
    ])
      .then(([page, nextTags, nextOverview]) => {
        if (cancelled) return;
        setRows(page.rows);
        setTotal(page.total);
        setTags(nextTags);
        setOverview(nextOverview);
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [status, scope, owner, tag, source, subject, tier, refresh]);

  async function retire(question: Question) {
    const reason = window.prompt(
      "这道题哪里有问题？写一句，以后你看得懂就行。",
    );
    if (reason === null) return;
    try {
      await api.questions.retire(question.id, reason);
      setNotice("已下架，以后不再出给任何孩子。");
      setRefresh((count) => count + 1);
    } catch (reason2) {
      setError(describeError(reason2));
    }
  }

  async function saveTags(question: Question) {
    try {
      await api.questions.editTags(
        question.id,
        draft.split(/[,，、\s]+/).filter(Boolean),
      );
      setEditing(null);
      setNotice("标签改好了。");
      setRefresh((count) => count + 1);
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  return (
    <>
      {error && (
        <p className="banner danger">
          {error}
          <button
            type="button"
            className="button ghost"
            onClick={() => setError(null)}
          >
            知道了
          </button>
        </p>
      )}
      {notice && (
        <p className="banner ok">
          {notice}
          <button
            type="button"
            className="button ghost"
            onClick={() => setNotice("")}
          >
            知道了
          </button>
        </p>
      )}
      <div className="row wrap toolbar">
        <div className="segmented">
          {SCOPES.map(([value, label]) => (
            <button
              key={value}
              type="button"
              className={scope === value ? "selected" : ""}
              onClick={() => setScope(value)}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="segmented">
          <button
            type="button"
            className={status === "active" ? "selected" : ""}
            onClick={() => setStatus("active")}
          >
            在用
          </button>
          <button
            type="button"
            className={status === "retired" ? "selected" : ""}
            onClick={() => setStatus("retired")}
          >
            已下架
          </button>
        </div>
        <label className="field inline">
          <span>为谁出的</span>
          <select
            value={owner}
            onChange={(event) => setOwner(event.target.value)}
          >
            <option value="">全部</option>
            {students.map((student) => (
              <option key={student.id} value={student.id}>
                {student.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field inline">
          <span>来源</span>
          <select
            value={source}
            onChange={(event) => setSource(event.target.value)}
          >
            {SOURCES.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="field inline">
          <span>学科</span>
          <select
            value={subject}
            onChange={(event) => setSubject(event.target.value)}
          >
            <option value="">全部</option>
            {boot?.subjects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field inline">
          <span>档位</span>
          <select
            value={tier}
            onChange={(event) => setTier(event.target.value)}
          >
            <option value="">全部</option>
            {tiers.map((item) => (
              <option key={item.id} value={item.id}>
                第 {item.id} 档
              </option>
            ))}
          </select>
        </label>
      </div>
      {tags.length > 0 && (
        <div className="row wrap">
          <span className="muted small">标签</span>
          <button
            type="button"
            className={tag === "" ? "chip selected" : "chip"}
            onClick={() => setTag("")}
          >
            全部
          </button>
          {tags.map((item) => (
            <button
              key={item.tag}
              type="button"
              className={tag === item.tag ? "chip selected" : "chip"}
              onClick={() => setTag(tag === item.tag ? "" : item.tag)}
              title={`带着这个标签的题有 ${item.count} 道`}
            >
              {item.tag} {item.count}
            </button>
          ))}
        </div>
      )}
      <p className="muted small">
        共 {total} 道
        {total > rows.length &&
          `，只列出最新的 ${rows.length} 道，要找更早的先筛一筛`}
        {overview &&
          `。在用的题里，谁都能练的 ${overview.public + overview.shared} 道，只留在孩子自己题库里的 ${overview.private} 道。`}
        教练出的题，验题员独立做过、答案对上了才存进来；卷子上的题是你核对过的。发现不对劲就下架。
      </p>
      {rows.length === 0 && <p className="muted">这样的题还没有。</p>}
      <ul className="bank">
        {rows.map((question) => (
          <li key={question.id} className="card">
            <div className="row between wrap">
              <div className="row wrap">
                <span className="badge">{question.subject_name}</span>
                <span className="badge muted">
                  {tierLabel(
                    tiersOf(question.subject),
                    question.difficulty_tier,
                  )}
                </span>
                <span className={`badge ${question.shared ? "muted" : "warn"}`}>
                  {question.owner === null
                    ? "公共的"
                    : question.shared
                      ? `${question.owner.name}贡献`
                      : `只留给${question.owner.name}`}
                </span>
                <span className="muted small">
                  {question.kp_names.join("、")} · 出过 {question.times_used} 次
                  · {moment(question.created_at)}
                </span>
              </div>
              <div className="row">
                {status === "active" && (
                  <button
                    type="button"
                    className="button ghost danger-text"
                    onClick={() => void retire(question)}
                  >
                    这道题有问题
                  </button>
                )}
              </div>
            </div>
            {question.origin && (
              <p className="muted small">{question.origin}</p>
            )}
            <RichText text={question.stem} />
            {editing === question.id ? (
              <div className="row wrap">
                <label className="field">
                  <span>标签（用逗号隔开，最多 8 个，每个不超过 20 个字）</span>
                  <input
                    autoFocus
                    value={draft}
                    placeholder="期中，2025"
                    onChange={(event) => setDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") void saveTags(question);
                    }}
                  />
                </label>
                <button
                  type="button"
                  className="button"
                  onClick={() => void saveTags(question)}
                >
                  保存
                </button>
                <button
                  type="button"
                  className="button ghost"
                  onClick={() => setEditing(null)}
                >
                  不改了
                </button>
              </div>
            ) : (
              <div className="row wrap">
                {question.tags.map((item) => (
                  <button
                    key={item}
                    type="button"
                    className={tag === item ? "chip selected" : "chip"}
                    onClick={() => setTag(tag === item ? "" : item)}
                  >
                    {item}
                  </button>
                ))}
                {status === "active" && (
                  <button
                    type="button"
                    className="button ghost"
                    onClick={() => {
                      setDraft(question.tags.join("，"));
                      setEditing(question.id);
                    }}
                  >
                    {question.tags.length > 0 ? "改标签" : "加标签"}
                  </button>
                )}
              </div>
            )}
            <details>
              <summary>参考解答</summary>
              <RichText
                text={question.solution_steps
                  .map((step, index) => `${index + 1}. ${step}`)
                  .join("\n")}
              />
              <p>
                <strong>答案：</strong>
                <RichText text={question.final_answer} />
              </p>
            </details>
          </li>
        ))}
      </ul>
    </>
  );
}
