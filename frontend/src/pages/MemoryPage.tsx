// 作者: Niles Yang，商用必究
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../api";
import { useTierNames } from "../boot";
import { day, moment, tierLabel } from "../labels";
import { useStudent } from "../student";
import type {
  KpGrade,
  MemoryEditInput,
  MemoryItem,
  MemoryPage as Page,
  Student,
} from "../types";

const KINDS: Record<string, string> = {
  observation: "教练的观察",
  explanation: "管用的讲法",
  preference: "喜好和习惯",
  fact: "家长说的",
  conclusion: "长期结论",
  interest: "想弄明白的",
};

type Term = "长期" | "仅本周" | "30天内";

// 家长写的临时备注的有效期。
const TERMS: [Term, string][] = [
  ["长期", "一直有效"],
  ["仅本周", "只到这个星期天"],
  ["30天内", "30 天内"],
];

const KP_ID = /^([A-Z]\d{1,2}-\d{4})/;

/** 一条在改的记忆：说法，也可以改它是哪一科的、是哪一类、挂在哪几个知识点上。 */
interface Editing {
  id: number;
  draft: string;
  subject: string;
  kp: string;
  kind: "fact" | "preference";
}

export default function MemoryPage() {
  const { current, students } = useStudent();
  if (!current) {
    return (
      <>
        <h1 className="page-title">教练对孩子的了解</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案。"
            : "在左边选一个孩子。"}
        </section>
      </>
    );
  }
  // 按编号绑定：换了一个孩子，页面里的东西从头来。
  return <MemoryOf key={current.id} student={current} />;
}

function MemoryOf({ student }: { student: Student }) {
  // 这个孩子的每一科都有可能被记一笔：档位的名字照每个知识点自己的学科说。
  const tiersOf = useTierNames();
  const { subjectName } = useStudent();
  const who = nick(student);
  const [page, setPage] = useState<Page | null>(null);
  const [tree, setTree] = useState<KpGrade[]>([]);
  const [text, setText] = useState("");
  const [kind, setKind] = useState<"fact" | "preference">("fact");
  const [kp, setKp] = useState("");
  const [subject, setSubject] = useState("");
  const [term, setTerm] = useState<Term>("长期");
  const [editing, setEditing] = useState<Editing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const studentId = student.id;

  useEffect(() => {
    api.memory
      .read(studentId)
      // 后端还没重启时没有“他平时怎么做题”“收起来的”这两项：当成空的，别让页面白屏。
      .then((next) =>
        setPage({
          ...next,
          habits: next.habits ?? [],
          hidden: next.hidden ?? [],
        }),
      )
      .catch((reason) => setError(describeError(reason)));
  }, [studentId]);

  // 家长添一条了解时能挂的知识点：这个孩子学的每一科的知识地图合在一起。
  useEffect(() => {
    Promise.all(
      student.subjects.map((subject) => api.kb.tree(subject).catch(() => [])),
    )
      .then((trees) => setTree(trees.flat()))
      .catch(() => {
        // 没有知识地图就选不了知识点，其余照常。
      });
  }, [student.subjects]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  function add(event: FormEvent) {
    event.preventDefault();
    const trimmed = text.trim();
    if (!trimmed) return;
    const picked = kp.trim();
    const match = KP_ID.exec(picked);
    if (picked && !match) {
      setError("知识点要从列表里选，或者留空。");
      return;
    }
    void run(async () => {
      await api.memory.add({
        student_id: studentId,
        kind,
        text: trimmed,
        kp_ids: match ? [match[1]] : [],
        // 挂着知识点的跟着知识点走，不用另说。
        subject: match ? "" : subject,
        expires: term,
      });
      setText("");
      setKp("");
      setTerm("长期");
      setPage(await api.memory.read(studentId));
    });
  }

  function save() {
    if (!editing) return;
    const next = editing.draft.trim();
    if (!next) return;
    const picked = editing.kp.trim();
    const match = KP_ID.exec(picked);
    if (picked && !match) {
      setError("知识点要从列表里选，或者留空。");
      return;
    }
    const input: MemoryEditInput = {
      text: next,
      subject: match ? "" : editing.subject,
      kp_ids: match ? [match[1]] : [],
    };
    // 教练记下来的那几类（观察、讲法、结论）不能改成别的类；家长自己写的两类可以换。
    const was = page?.items.find((item) => item.id === editing.id)?.kind;
    if (
      was &&
      (was === "fact" || was === "preference") &&
      editing.kind !== was
    ) {
      input.kind = editing.kind;
    }
    void run(async () => {
      await api.memory.edit(editing.id, input);
      setEditing(null);
      setPage(await api.memory.read(studentId));
    });
  }

  function startEditing(item: MemoryItem) {
    setEditing({
      id: item.id,
      draft: item.text,
      subject: item.subject,
      kp: item.kp_ids[0] ? `${item.kp_ids[0]} ${item.kp_names[0]}` : "",
      kind: item.kind === "preference" ? "preference" : "fact",
    });
  }

  function remove(id: number) {
    if (!window.confirm("收起这一条？教练以后不再参考它。")) return;
    void run(async () => {
      await api.memory.remove(id);
      setPage(await api.memory.read(studentId));
    });
  }

  function restore(id: number) {
    void run(async () => {
      await api.memory.restore(id);
      setPage(await api.memory.read(studentId));
    });
  }

  const options = tree.flatMap((grade) =>
    grade.chapters.flatMap((chapter) =>
      chapter.points.map((point) => `${point.id} ${point.name}`),
    ),
  );
  return (
    <>
      <h1 className="page-title">教练对{who}的了解</h1>
      <p className="muted">
        每次练完、问完题、录完一份卷子，教练把要紧的记在这里，下次接着用：讲题时带着，
        出题时贴着{who}
        喜欢的情境，商量计划时参考家长写的作息。记错了可以改，不该记的可以收起，
        收起来的在页面最底下留着，觉得收错了能恢复。
      </p>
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

      {/* 程序按记录算的，不是教练写的。只列做过练习题的科。 */}
      {page && page.habits.length > 0 && (
        <section className="card">
          <h2>{who}平时怎么做题</h2>
          <p className="muted small">
            按{who}
            最近自己做过的练习题算的，练完自己会更新。解题辅导里带的题不算：那是不会才带来的。
          </p>
          {page.habits.map((habit) => (
            <div key={habit.subject} className="stack compact">
              {page.habits.length > 1 && <h3>{habit.subject_name}</h3>}
              {habit.lines.map((line) => (
                <p key={line}>{line}</p>
              ))}
            </div>
          ))}
        </section>
      )}

      <div className="start-grid">
        <section className="card">
          <h2>练到了哪一档</h2>
          {page && page.kp_states.length === 0 && (
            <p className="muted small">还没练过。</p>
          )}
          {page && page.kp_states.length > 0 && (
            <table className="data">
              <thead>
                <tr>
                  <th>知识点</th>
                  <th>现在练</th>
                  <th>做过</th>
                  <th>做对</th>
                </tr>
              </thead>
              <tbody>
                {page.kp_states.map((state) => (
                  <tr key={state.kp_id}>
                    <td>
                      {state.kp_name}
                      {student.subjects.length > 1 && (
                        <>
                          {" "}
                          <span className="badge">{state.subject_name}</span>
                        </>
                      )}
                    </td>
                    <td>{tierLabel(tiersOf(state.subject), state.tier)}</td>
                    <td>{state.attempts} 次</td>
                    <td>{state.correct} 次</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <section className="card">
          <h2>补充一条</h2>
          <p className="muted small">
            比如{who}
            喜欢的球队、容易分心的时间、希望教练怎么说话。教练出题和讲题时会参考。
          </p>
          <form onSubmit={add} className="stack compact">
            <label className="field">
              <span>这是哪一类</span>
              <select
                value={kind}
                onChange={(event) =>
                  setKind(event.target.value as "fact" | "preference")
                }
              >
                <option value="fact">{KINDS.fact}</option>
                <option value="preference">{KINDS.preference}</option>
              </select>
            </label>
            <SubjectSelect
              value={subject}
              subjects={student.subjects}
              nameOf={subjectName}
              onChange={setSubject}
            />
            <label className="field">
              <span>内容</span>
              <textarea
                rows={3}
                value={text}
                placeholder="写一件具体的事，别写评价"
                onChange={(event) => setText(event.target.value)}
              />
            </label>
            <label className="field">
              <span>跟哪个知识点有关（可以留空）</span>
              <input
                list="kp-options"
                value={kp}
                placeholder="输入名字，从列表里选"
                onChange={(event) => setKp(event.target.value)}
              />
              <datalist id="kp-options">
                {options.map((option) => (
                  <option key={option} value={option} />
                ))}
              </datalist>
            </label>
            <label className="field">
              <span>有效到什么时候</span>
              <select
                value={term}
                onChange={(event) => setTerm(event.target.value as Term)}
              >
                {TERMS.map(([value, word]) => (
                  <option key={value} value={value}>
                    {word}
                  </option>
                ))}
              </select>
            </label>
            <div className="row">
              <button
                type="submit"
                className="button primary"
                disabled={busy || text.trim() === ""}
              >
                记下
              </button>
            </div>
          </form>
        </section>
      </div>

      <section className="card">
        <h2>教练记得的</h2>
        {page && page.items.length === 0 && (
          <p className="muted small">还没有记录。</p>
        )}
        <ul className="memory-list">
          {page?.items.map((item) => {
            // 家长自己写的两类才能换类；教练记的不能。
            const mine = item.kind === "fact" || item.kind === "preference";
            const changes =
              editing !== null &&
              editing.id === item.id &&
              (editing.draft.trim() !== item.text ||
                editing.subject !== item.subject ||
                (editing.kp ? editing.kp.split(" ")[0] : "") !==
                  (item.kp_ids[0] ?? "") ||
                (mine && editing.kind !== item.kind));
            return (
              <li key={item.id} className="memory-row">
                <div className="row between wrap">
                  <div>
                    <span className="badge muted">
                      {KINDS[item.kind] ?? item.kind}
                    </span>{" "}
                    {item.subject && student.subjects.length > 1 && (
                      <>
                        <span className="badge">{item.subject_name}</span>{" "}
                      </>
                    )}
                    {item.expires_at && (
                      <>
                        <span className="badge warn">
                          到{day(item.expires_at)}为止
                        </span>{" "}
                      </>
                    )}
                    <span className="muted small">
                      {item.source_session_id ? (
                        <Link to={`/practice/${item.source_session_id}`}>
                          {moment(item.created_at)}那一场
                        </Link>
                      ) : (
                        moment(item.created_at)
                      )}
                      {item.evidence_count > 1 &&
                        ` · 见过 ${item.evidence_count} 回`}
                    </span>
                  </div>
                  <div className="row">
                    <button
                      type="button"
                      className="button ghost"
                      disabled={busy}
                      onClick={() => startEditing(item)}
                    >
                      改
                    </button>
                    <button
                      type="button"
                      className="button ghost danger-text"
                      disabled={busy}
                      onClick={() => remove(item.id)}
                    >
                      收起
                    </button>
                  </div>
                </div>
                {editing?.id === item.id ? (
                  <div className="stack compact">
                    <textarea
                      rows={3}
                      value={editing.draft}
                      onChange={(event) =>
                        setEditing({ ...editing, draft: event.target.value })
                      }
                    />
                    {mine && (
                      <label className="field">
                        <span>这是哪一类</span>
                        <select
                          value={editing.kind}
                          onChange={(event) =>
                            setEditing({
                              ...editing,
                              kind: event.target.value as "fact" | "preference",
                            })
                          }
                        >
                          <option value="fact">{KINDS.fact}</option>
                          <option value="preference">{KINDS.preference}</option>
                        </select>
                      </label>
                    )}
                    <SubjectSelect
                      value={editing.subject}
                      subjects={student.subjects}
                      nameOf={subjectName}
                      onChange={(subject) =>
                        setEditing({ ...editing, subject })
                      }
                    />
                    <label className="field">
                      <span>跟哪个知识点有关（可以留空）</span>
                      <input
                        list="kp-options"
                        value={editing.kp}
                        placeholder="输入名字，从列表里选"
                        onChange={(event) =>
                          setEditing({ ...editing, kp: event.target.value })
                        }
                      />
                    </label>
                    <div className="row">
                      <button
                        type="button"
                        className="button primary"
                        disabled={
                          busy || editing.draft.trim() === "" || !changes
                        }
                        onClick={save}
                      >
                        保存
                      </button>
                      <button
                        type="button"
                        className="button ghost"
                        onClick={() => setEditing(null)}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                ) : (
                  <p>{item.text}</p>
                )}
                {item.kp_names.length > 0 && (
                  <p className="muted small">
                    关于：{item.kp_names.join("、")}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      </section>

      {/* 收起来的不真删：说得出为什么收的，觉得收错了能恢复。 */}
      {page && page.hidden.length > 0 && (
        <details className="card memory-hidden">
          <summary>收起来的（{page.hidden.length} 条），点开能恢复</summary>
          <ul className="memory-list">
            {page.hidden.map((item) => (
              <li key={item.id} className="memory-row">
                <div className="row between wrap">
                  <div>
                    <span className="badge muted">
                      {KINDS[item.kind] ?? item.kind}
                    </span>{" "}
                    {item.subject && student.subjects.length > 1 && (
                      <>
                        <span className="badge">{item.subject_name}</span>{" "}
                      </>
                    )}
                    <span className="muted small">
                      {item.hidden_at && `${moment(item.hidden_at)}收起`}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="button ghost"
                    disabled={busy}
                    onClick={() => restore(item.id)}
                  >
                    恢复
                  </button>
                </div>
                <p>{item.text}</p>
                <p className="muted small">为什么收起来：{item.hidden_why}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

/** 一条记忆说的是哪一科的事。空着是各科都带着（关于这个孩子的）。 */
function SubjectSelect({
  value,
  subjects,
  nameOf,
  onChange,
}: {
  value: string;
  subjects: string[];
  nameOf: (id: string) => string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="field">
      <span>说的是哪一科的事</span>
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">各科都带着</option>
        {subjects.map((id) => (
          <option key={id} value={id}>
            {nameOf(id)}
          </option>
        ))}
      </select>
    </label>
  );
}

function nick(student: { name: string; nickname: string }): string {
  return student.nickname || student.name;
}
