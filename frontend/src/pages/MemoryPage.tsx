import { useEffect, useState, type FormEvent } from "react";
import { api, describeError } from "../api";
import { useTierNames } from "../boot";
import { moment, tierLabel } from "../labels";
import { useStudent } from "../student";
import type { KpGrade, MemoryPage as Page, Student } from "../types";

const KINDS: Record<string, string> = {
  observation: "教练的观察",
  explanation: "管用的讲法",
  preference: "喜好和习惯",
  fact: "家长说的",
  conclusion: "长期结论",
};

const KP_ID = /^([A-Z]\d{1,2}-\d{4})/;

export default function MemoryPage() {
  const { current, students } = useStudent();
  if (!current) {
    return (
      <>
        <h1 className="page-title">教练对我的了解</h1>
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
  const [page, setPage] = useState<Page | null>(null);
  const [tree, setTree] = useState<KpGrade[]>([]);
  const [text, setText] = useState("");
  const [kind, setKind] = useState<"fact" | "preference">("fact");
  const [kp, setKp] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const studentId = student.id;

  useEffect(() => {
    api.memory
      .read(studentId)
      .then(setPage)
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
      });
      setText("");
      setKp("");
      setPage(await api.memory.read(studentId));
    });
  }

  function save(id: number) {
    const next = draft.trim();
    if (!next) return;
    void run(async () => {
      await api.memory.edit(id, next);
      setEditing(null);
      setPage(await api.memory.read(studentId));
    });
  }

  function remove(id: number) {
    if (!window.confirm("收起这一条？教练以后不再参考它。")) return;
    void run(async () => {
      await api.memory.remove(id);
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
      <h1 className="page-title">教练对{nick(student)}的了解</h1>
      <p className="muted">
        每次练完，教练把要紧的记在这里，下次接着用。记错了可以改，不该记的可以收起来。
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
            比如他喜欢的球队、容易分心的时间、希望教练怎么说话。教练出题和讲题时会参考。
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
          {page?.items.map((item) => (
            <li key={item.id} className="memory-row">
              <div className="row between wrap">
                <div>
                  <span className="badge muted">
                    {KINDS[item.kind] ?? item.kind}
                  </span>{" "}
                  <span className="muted small">{moment(item.created_at)}</span>
                </div>
                <div className="row">
                  <button
                    type="button"
                    className="button ghost"
                    disabled={busy}
                    onClick={() => {
                      setEditing(item.id);
                      setDraft(item.text);
                    }}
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
              {editing === item.id ? (
                <div className="stack compact">
                  <textarea
                    rows={3}
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                  />
                  <div className="row">
                    <button
                      type="button"
                      className="button primary"
                      disabled={busy || draft.trim() === ""}
                      onClick={() => save(item.id)}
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
                <p className="muted small">关于：{item.kp_names.join("、")}</p>
              )}
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}

function nick(student: { name: string; nickname: string }): string {
  return student.nickname || student.name;
}
