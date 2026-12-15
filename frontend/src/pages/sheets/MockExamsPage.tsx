// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../../api";
import { moment } from "../../labels";
import { useStudent } from "../../student";
import type { MockForm, MockRow } from "../../types";

const STATUS: Record<string, [string, string]> = {
  drafting: ["正在出", "primary"],
  ready: ["卷子出好了", "ok"],
  interrupted: ["出到一半停了", "warn"],
};

type Loaded = { key: string; form: MockForm };

/** 列表里这场考试到哪一步了。出完了可是一道都没出出来的（比如没接密钥时的模拟模型），照实说。 */
function stateOf(row: MockRow): [string, string] {
  if (row.status === "ready" && row.total > 0 && row.failed === row.total) {
    return ["没出出来", "warn"];
  }
  return STATUS[row.status] ?? [row.status, ""];
}

function scoreWord(score: number): string {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

/** 钱数留两位小数，末尾的 0 去掉：1.75 元、0.9 元。 */
function money(value: number): string {
  return String(Number(value.toFixed(2)));
}

/** 一大题：每题分数都一样就只说一句；不一样的（现代文两篇、听力的几节）一道一道列出来。 */
function sectionWord(
  section: NonNullable<MockForm["sections"]>[number],
): string {
  const scores = section.scores.map(scoreWord);
  if (scores.length > 1 && new Set(scores).size === 1) {
    return `${section.name} ${section.count} 道，每题 ${scores[0]} 分`;
  }
  if (scores.length === 1) return `${section.name} ${scores[0]} 分`;
  return `${section.name} ${section.count} 道（依次 ${scores.join("、")} 分）`;
}

export default function MockExamsPage() {
  const { current, subject, subjectName } = useStudent();
  const navigate = useNavigate();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  // 开过的模拟考试跟着孩子走，不看侧栏选的哪一科：侧栏停在语文上，数学的模拟考也要列出来。
  const [listed, setListed] = useState<{ studentId: number; exams: MockRow[] }>(
    {
      studentId: 0,
      exams: [],
    },
  );
  // 哪个孩子的列表没读到。记着是哪个孩子：换了孩子，新的一次还在读的时候不能挂着“没读到”。
  const [failedFor, setFailedFor] = useState<number | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [stretch, setStretch] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const studentId = current?.id ?? null;
  // 开哪一科的卷子：侧栏选的那一科。
  const looking = subject;
  // 表单是哪个孩子、哪一科的。换了人或者换了科，读齐了才算数。
  const key = `${studentId}:${looking}`;
  const shown = loaded !== null && loaded.key === key ? loaded : null;
  const form = shown?.form ?? null;
  const exams = listed.studentId === studentId ? listed.exams : [];
  const listFailed = studentId !== null && failedFor === studentId;

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    const asked = `${studentId}:${looking}`;
    api.mocks
      .form(studentId, looking)
      .then((found) => {
        if (cancelled) return;
        setLoaded({ key: asked, form: found });
        setPicked([]);
        setStretch(false);
        setError("");
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, looking]);

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    api.mocks
      .list(studentId)
      .then((found) => {
        if (!cancelled) setListed({ studentId, exams: found });
      })
      .catch((reason) => {
        if (cancelled) return;
        // 没读到就说没读到，不能一直挂着“正在读”。
        setFailedFor(studentId);
        setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId]);

  async function start(predict: boolean) {
    if (studentId === null || form === null || !form.available) return;
    setBusy(true);
    setError("");
    try {
      const exam = await api.mocks.create({
        student_id: studentId,
        subject: form.subject,
        chapters: picked,
        stretch,
        predict,
      });
      // 接口回来的是整张卷子（卷子有自己的编号）加上 mock：这一场的编号在 mock 里。
      // 出过练习卷以后两个编号就错开了，拿错了会落到“没有这场模拟考试”。
      navigate(`/mocks/${exam.mock.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  function toggle(key: string) {
    setPicked((previous) =>
      previous.includes(key)
        ? previous.filter((id) => id !== key)
        : [...previous, key],
    );
  }

  const chapters = form?.chapters ?? [];
  const missing = chapters.filter((chapter) => chapter.kps === 0).length;
  const said =
    form === null || !form.available || form.cost_est === undefined
      ? ""
      : `出题通常 ${form.minutes_est} 分钟上下（几十道同时出，等的是最慢的那一道），全都要新出的话大约 ${money(form.cost_est)} 元：每道题先从题库里找他没见过的，找到了就不花钱，没有才请出题员出、验题员独立核对。可以先离开，卷子留在这里。`;

  return (
    <div className="sheets">
      <h1 className="page-title">模拟考试</h1>
      <p className="muted">
        照上海中考、高考卷的题型、题量、分值出一份整卷，导出成 PDF
        打印，孩子在纸上限时做。语数英理化生地史政九科都有（地理、生命科学
        只有高考那一份）。
        卷子前面的容易、后面的难。这里只管出卷：孩子做完想入库、看复盘，
        和学校考的卷子一样，进“试卷”一栏录进去。
      </p>

      <section className="card">
        <h2>开一场模拟考试</h2>
        {studentId === null ? (
          <p className="banner info">
            还没有档案。<Link to="/family">先给孩子建一个</Link>。
          </p>
        ) : shown === null ? (
          error ? (
            <p className="banner danger">{error}</p>
          ) : (
            <p className="muted">正在读{subjectName(looking)}的卷面…</p>
          )
        ) : !form?.available ? (
          <p className="banner info">{form?.reason}</p>
        ) : (
          <>
            <p>
              卷面照上海{form.style}卷：
              <strong>
                {form.questions} 道，满分 {form.total_score} 分，限时{" "}
                {form.minutes} 分钟
              </strong>
              ；{form.sections?.map(sectionWord).join("；")}。
            </p>
            {form.note && <p className="muted">{form.note}</p>}
            <p className="muted small">
              这份卷面{form.basis}。一篇阅读、一篇完形算一道题，小问在题里。
            </p>

            <div className="row between wrap">
              <h3>考哪几章</h3>
              <div className="row">
                <button
                  type="button"
                  className="link"
                  onClick={() =>
                    setPicked(chapters.map((chapter) => chapter.key))
                  }
                >
                  全选
                </button>
                <button
                  type="button"
                  className="link"
                  onClick={() => setPicked([])}
                >
                  清空（默认考全部）
                </button>
              </div>
            </div>
            <p className="muted small">
              一章都不勾就是这一年级的全部都考。
              {form.known
                ? "你说过的学校讲到哪了，只考学过的；刚开学、学过的太少出不成一份时，才把没学的也带上。"
                : "还没说过学校讲到哪了（在“档案”里能说），这一年级的知识点都当学过的。"}
              薄弱的知识点排在前面，保证卷子上考到。
            </p>
            {form.scope && <p className="muted small">{form.scope}</p>}
            <ul className="sheet-picks">
              {chapters.map((chapter) => (
                <li key={chapter.key}>
                  <label>
                    <input
                      type="checkbox"
                      checked={picked.includes(chapter.key)}
                      onChange={() => toggle(chapter.key)}
                    />
                    <span className="sheet-pick-name">
                      {chapter.name}
                      {chapter.grade && (
                        <span className="badge">{chapter.grade}</span>
                      )}
                    </span>
                    <span className="muted small">
                      {form.known
                        ? `学过 ${chapter.taught} / ${chapter.kps} 个知识点`
                        : `${chapter.kps} 个知识点`}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
            {missing > 0 && (
              <p className="muted small">
                有 {missing}{" "}
                章在知识地图里还没有知识点，勾了也出不了题；要补的话进“知识地图”。
              </p>
            )}

            <div className="field sheet-radios">
              <span>出多难</span>
              <label className="sheet-radio">
                <input
                  type="radio"
                  name="mock-level"
                  checked={!stretch}
                  onChange={() => setStretch(false)}
                />
                照真题的难易（前面的容易，往后越来越难）
              </label>
              <label className="sheet-radio">
                <input
                  type="radio"
                  name="mock-level"
                  checked={stretch}
                  onChange={() => setStretch(true)}
                />
                拔高：每一道都高一档
              </label>
            </div>

            <div className="row wrap sheet-start">
              <button
                type="button"
                className="button primary"
                disabled={busy}
                onClick={() => void start(false)}
              >
                开始出卷
              </button>
              {form.predict && (
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => void start(true)}
                >
                  出一份押题卷
                </button>
              )}
              <span className="muted small">{said}</span>
            </div>
            {form.predict && (
              <p className="muted small">
                <strong>押题卷</strong>
                是模拟卷的另一种出法：每一道考什么、怎么考，先照真题的排法定下来，
                再请出题员出新题，花费和平常的模拟卷一样。{form.predict_basis}
                哪一道为什么这么押，出好以后在卷子上逐题写着。
              </p>
            )}
          </>
        )}
        {shown !== null && error && <p className="banner danger">{error}</p>}
      </section>

      <section className="card">
        <h2>开过的模拟考试</h2>
        {studentId === null ? (
          <p className="muted" />
        ) : listed.studentId !== studentId ? (
          <p className="muted">
            {listFailed ? "开过的考试没读到，刷新页面再试。" : "正在读…"}
          </p>
        ) : exams.length === 0 ? (
          <p className="muted">还没开过。</p>
        ) : (
          <ul className="sheet-list">
            {exams.map((row) => (
              <li key={row.id}>
                <Link to={`/mocks/${row.id}`}>{row.title}</Link>
                <span className="badge">{subjectName(row.subject)}</span>
                {row.predict && <span className="badge">押题</span>}
                <span className="muted small">
                  {moment(row.created_at)}
                  {row.status !== "ready"
                    ? ` · 出好了 ${row.ready} / ${row.total} 道`
                    : ""}
                  {row.status === "ready" && row.failed > 0
                    ? ` · ${row.failed} 道没出出来`
                    : ""}
                </span>
                <span className={`badge ${stateOf(row)[1]}`}>
                  {stateOf(row)[0]}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
