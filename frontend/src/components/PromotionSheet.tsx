// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, describeError } from "../api";
import { useBoot } from "../boot";
import { day } from "../labels";
import { useStudent } from "../student";
import type { PromotionPreview, PromotionResult, Student } from "../types";

const STATUS_CLASS: Record<string, string> = {
  mastered: "badge ok",
  shaky: "badge warn",
  missing: "badge danger",
};

const minutes = (value: number) => `${value} 分钟`;

/** 升年级：先给家长看会变什么、留着什么、开学先补什么，点了确认才升。 */
export default function PromotionSheet({
  student,
  onDone,
  onClose,
}: {
  student: Student;
  /** 升完了：档案列表和左侧栏要重读一遍。 */
  onDone: () => Promise<void>;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const { choose } = useStudent();
  const boot = useBoot();
  const [preview, setPreview] = useState<PromotionPreview | null>(null);
  // 新开的课里勾了要加的。没读出来之前是空的，读出来的时候照默认全勾。
  const [picked, setPicked] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PromotionResult | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.students
      .promotion(student.id)
      .then((next) => {
        if (cancelled) return;
        setPreview(next);
        setPicked(next.opening);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [student.id]);

  const subjectName = (id: string) =>
    boot?.subjects.find((subject) => subject.id === id)?.name ?? id;
  const gradeName = (grade: number) =>
    boot?.grades.find((option) => option.value === grade)?.name ??
    `${grade} 年级`;
  // 接下来的几页都是这个孩子的：先把他换成“现在是谁在练”，再去。
  function go(path: string) {
    choose(student.id);
    navigate(path);
  }

  async function takeBack() {
    if (
      !window.confirm(
        `撤回上一次升年级？${student.name}换回${gradeName(preview?.undo.from_grade ?? 0)}，当时加进名单的新课去掉。`,
      )
    )
      return;
    setBusy(true);
    try {
      await api.students.undoPromotion(student.id);
      setError(null);
      await onDone();
      const next = await api.students.promotion(student.id);
      setPreview(next);
      setPicked(next.opening);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function promote() {
    const target = preview?.to_label ?? "高一个年级";
    if (
      !window.confirm(
        `给${student.name}升到${target}？升完以后要给每一科重新标一次学校讲到哪了。`,
      )
    )
      return;
    setBusy(true);
    try {
      const next = await api.students.promote(student.id, {
        subjects: picked,
        note,
      });
      setResult(next);
      setError(null);
      await onDone();
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  if (result) {
    const to = preview?.to_label ?? "";
    return (
      <section className="card">
        <h2>
          {student.name}升到{to}了
        </h2>
        <p className="muted">
          上一学年的练习、错题、掌握度、记忆都留着。开学前还有三件事：
        </p>
        <ol className="steps">
          <li>
            给每一科重新标一次学校讲到哪了，教练才知道这学期从哪里出题。{" "}
            <button type="button" className="link" onClick={() => go("/start")}>
              去标一下
            </button>
          </li>
          <li>
            学年衔接报告写好了：上一学年各科到哪儿了，开学先补哪几个。{" "}
            <button
              type="button"
              className="link"
              onClick={() => go(`/reports/${result.report_id}`)}
            >
              看报告
            </button>
          </li>
          <li>
            这一周的计划重新出了草案，定了才算数。{" "}
            <button
              type="button"
              className="link"
              onClick={() => go("/today?tab=week")}
            >
              去周计划
            </button>
          </li>
        </ol>
        <p className="muted small">
          升错了不怕：只要还没开始练，再点一次卡片上的“升年级”，里面能撤回。
        </p>
        <div className="row">
          <button type="button" className="button" onClick={onClose}>
            知道了
          </button>
        </div>
      </section>
    );
  }

  const from = preview?.stage?.from;
  const to = preview?.stage?.to;
  const year = preview?.year;
  // 这一学年练过的各科一条一条列；没练过的并成一句。
  const practised = (preview?.subjects ?? []).filter(
    (subject) => subject.topics > 0,
  );
  const untouched = (preview?.subjects ?? []).filter(
    (subject) => subject.topics === 0,
  );
  return (
    <section className="card">
      <div className="row between wrap">
        <h2>
          给{student.name}升年级：{preview?.from_label ?? "…"} →{" "}
          {preview?.to_label ?? "…"}
        </h2>
        <button type="button" className="button ghost" onClick={onClose}>
          先不升
        </button>
      </div>
      <p className="muted small">
        期末考完、暑假里升最合适。下面这些只是给你看的，点了最后那个按钮才算升。
      </p>
      {error && <p className="banner danger">{error}</p>}
      {!preview && !error && <p className="muted">正在算上一学年的情况……</p>}
      {preview && from && to && (
        <>
          <p>
            <strong>学段</strong>从“{from.name}”换成“{to.name}”
            {from.daily_limit !== to.daily_limit &&
              `，一天排的量从 ${minutes(from.daily_limit)}变成${minutes(to.daily_limit)}`}
            {from.session_max !== to.session_max &&
              `，一次练习从 ${minutes(from.session_max)}变成${minutes(to.session_max)}`}
            。孩子自己练的时候会看到这些变化。
          </p>

          {year && (
            <div className="row stats">
              <div className="stat">
                <strong>{year.sessions}</strong> 次练习
              </div>
              <div className="stat">
                <strong>{year.minutes}</strong> 分钟
              </div>
              <div className="stat">
                <strong>{year.items}</strong> 道题
              </div>
              <div className="stat">
                <strong>{year.solved}</strong> 道独立做对
              </div>
            </div>
          )}

          <h3>上一学年各科到哪儿了</h3>
          {practised.length === 0 && (
            <p className="muted small">
              这一学年还没有练过的知识点，开学先做一遍初始化。
            </p>
          )}
          <ul className="findings">
            {practised.map((subject) => (
              <li key={subject.id}>
                <div className="row wrap">
                  <strong>{subject.name}</strong>
                  <span className="muted small">
                    练过 {subject.topics} 个知识点：稳 {subject.mastered}、不稳{" "}
                    {subject.shaky}、不会 {subject.missing}
                  </span>
                </div>
                {subject.bridge.length > 0 && (
                  <p>
                    开学先补：{" "}
                    {subject.bridge.map((point) => (
                      <span
                        key={point.id}
                        className={STATUS_CLASS[point.status] ?? "badge"}
                      >
                        {point.name}·{point.status_word}
                      </span>
                    ))}
                  </p>
                )}
              </li>
            ))}
          </ul>
          {untouched.length > 0 && (
            <p className="muted small">
              {untouched.map((subject) => subject.name).join("、")}
              这一年还没练过。
            </p>
          )}

          <h3>升级会做什么</h3>
          <ul>
            <li>
              档案换成{preview.to_label}，学段跟着换。
              {preview.opening.length > 0 &&
                (preview.pinned
                  ? ` 新开的课（${preview.opening.map(subjectName).join("、")}）按下面勾的加。`
                  : ` 新开的课（${preview.opening
                      .map(subjectName)
                      .join("、")}）自动加进“练哪几科”。`)}
            </li>
            <li>
              留着：掌握度和档位、错题本（{preview.keeps.mistakes}{" "}
              道还在复习）、记忆（
              {preview.keeps.memory} 条）、以前的 {preview.keeps.reports}{" "}
              份报告。
            </li>
            <li>重排：今天的计划；这一周的计划撤掉重新出草案，定了才算数。</li>
            <li>新写一份学年衔接报告：开学先补的知识点会排在计划的最前面。</li>
            <li>
              要重新做：每一科标一次学校讲到哪了。上一学年标的是旧年级的，新学年要重新标。
            </li>
          </ul>

          {preview.pinned && preview.opening.length > 0 && (
            <div className="field">
              <span>新开的课，加进“练哪几科”</span>
              <div className="row wrap">
                {preview.opening.map((id) => (
                  <label key={id} className="checkbox">
                    <input
                      type="checkbox"
                      checked={picked.includes(id)}
                      onChange={(event) =>
                        setPicked((current) =>
                          event.target.checked
                            ? [...current, id]
                            : current.filter((item) => item !== id),
                        )
                      }
                    />
                    {subjectName(id)}
                  </label>
                ))}
              </div>
              <span className="muted small">
                不勾的以后在卡片上“练哪几科”里还能加上。
              </span>
            </div>
          )}

          <label className="field">
            <span>备注（可不写）</span>
            <input
              value={note}
              maxLength={300}
              placeholder="比如：九月开学升八年级"
              onChange={(event) => setNote(event.target.value)}
            />
          </label>

          <div className="row">
            <button
              type="button"
              className="button primary"
              disabled={busy || !preview.can}
              onClick={() => void promote()}
            >
              {busy ? "正在升……" : `确认升到${preview.to_label}`}
            </button>
            <span className="muted small">
              升错了能撤回：只要升完还没开始练，再点一次“升年级”就能撤。
            </span>
          </div>

          {preview.undo.created_at && (
            <p className="muted small">
              上一次：{day(preview.undo.created_at)}{" "}
              {gradeName(preview.undo.from_grade ?? 0)}升
              {gradeName(preview.undo.to_grade ?? 0)}。{" "}
              {preview.undo.ok ? (
                <>
                  升完还没开始练，可以撤回。{" "}
                  <button
                    type="button"
                    className="link"
                    disabled={busy}
                    onClick={() => void takeBack()}
                  >
                    撤回这次升级
                  </button>
                </>
              ) : (
                `撤不回去了：${preview.undo.why}。`
              )}
            </p>
          )}
          {preview.moves.length > 1 && (
            <p className="muted small">
              更早升过：
              {preview.moves
                .slice(1)
                .map(
                  (move) =>
                    `${day(move.created_at)} ${gradeName(move.from_grade)}升${gradeName(
                      move.to_grade,
                    )}`,
                )
                .join("；")}
              。
            </p>
          )}
        </>
      )}
    </section>
  );
}
