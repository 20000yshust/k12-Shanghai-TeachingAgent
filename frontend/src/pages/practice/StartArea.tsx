import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../../api";
import { useBoot, useTierNames } from "../../boot";
import PlanList, { type BeginInput } from "../../components/PlanList";
import { doneWords, moment, tierLabel } from "../../labels";
import { useStudent } from "../../student";
import type {
  Combo,
  KpChapter,
  KpGrade,
  KpPoint,
  KpState,
  SessionInfo,
  TodayPlan,
} from "../../types";

// 组合题至少串两个知识点；最多几个不设限，跨科也行。和后端的规矩一样。
const COMBO_LEAST = 2;

/** 挑进组合的一个知识点。名字和哪一科的一起记着：换到别的科以后，底条上还得写得出来。 */
type Picked = { id: string; name: string; subject: string };

export default function StartArea() {
  const navigate = useNavigate();
  const { current, students, subject, subjectName } = useStudent();
  const boot = useBoot();
  // “今天建议先做这些”里各科的事都有：档位的名字照每一件事自己的学科叫。
  const tiersOf = useTierNames();
  const [tree, setTree] = useState<KpGrade[]>([]);
  const [states, setStates] = useState<KpState[]>([]);
  const [history, setHistory] = useState<SessionInfo[]>([]);
  // 没练完的那一次（不分科）。
  const [open, setOpen] = useState<SessionInfo | null>(null);
  // 今天先练什么：到期的复习、报告点名的重点、正在学的。由后端按记录排好。
  const [plan, setPlan] = useState<TodayPlan | null>(null);
  // 推荐几组可以搭在一起练组合题的知识点。
  const [suggested, setSuggested] = useState<Combo[]>([]);
  // 没自己挑过年级，就看这个孩子念几年级。
  const [picked, setPicked] = useState<number | null>(null);
  const [needle, setNeedle] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  // 挑进组合的知识点。换了孩子就对不上了，所以连着“谁的”一起记。换学科不清空：跨科的组合就是切过去再挑。
  const [tray, setTray] = useState<{ key: string; items: Picked[] }>({
    key: "",
    items: [],
  });
  const studentId = current?.id ?? null;

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    Promise.all([
      api.kb.tree(subject).catch(() => [] as KpGrade[]),
      api.memory.read(studentId),
      api.sessions.history(studentId),
      // 建议排不出来不算错：孩子照样可以自己挑知识点。
      api.students.today(studentId).catch(() => null),
      // 推荐不出组合也不算错：自己挑就是了。
      api.students.combos(studentId, subject).catch(() => [] as Combo[]),
    ])
      .then(([nextTree, memoryPage, nextHistory, nextPlan, nextSuggested]) => {
        if (cancelled) return;
        setTree(nextTree);
        setStates(memoryPage.kp_states);
        // “练过的”只列这一科的；没练完的那一次不分科，都得让孩子找得回来。
        setHistory(
          nextHistory.filter((session) => session.subject === subject),
        );
        setOpen(
          nextHistory.find((session) => session.status !== "ended") ?? null,
        );
        setPlan(nextPlan);
        setSuggested(nextSuggested);
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, subject]);

  const grade = picked ?? current?.grade ?? 6;
  // 档位的名字照这一科的学科包说。
  const tiers =
    boot?.subjects.find((item) => item.id === subject)?.difficulty_tiers ?? [];
  const tierOf = (kpId: string) => states.find((state) => state.kp_id === kpId);
  const finished = history;
  const missing = plan?.progress_missing ?? [];
  // 这次组合是哪个孩子的。换了人，原先挑的就不算了。
  const trayKey = `${studentId}`;
  const inTray = tray.key === trayKey ? tray.items : [];
  const comboIds = inTray.map((item) => item.id);
  const crosses = new Set(inTray.map((item) => item.subject)).size > 1;
  const names = new Map(
    tree.flatMap((item) =>
      item.chapters.flatMap((chapter) =>
        chapter.points.map((point) => [point.id, point.name] as const),
      ),
    ),
  );
  function toggle(kpId: string) {
    setTray((previous) => {
      const items = previous.key === trayKey ? previous.items : [];
      const without = items.filter((item) => item.id !== kpId);
      return {
        key: trayKey,
        items:
          without.length !== items.length
            ? without
            : [...items, { id: kpId, name: names.get(kpId) ?? kpId, subject }],
      };
    });
  }
  async function loadSubject() {
    try {
      await api.kb.load(subject);
      setTree(await api.kb.tree(subject));
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  async function begin(input: BeginInput) {
    if (studentId === null) return;
    setStarting(true);
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        ...input,
      });
      navigate(`/practice/${view.session.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setStarting(false);
    }
  }

  if (!current) {
    return (
      <>
        <h1 className="page-title">练习</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，再来练习。"
            : "正在读取档案……"}
          <div className="row wrap">
            <Link className="button primary" to="/students">
              去建档案
            </Link>
            {students.length === 0 && (
              <Link className="button" to="/guide">
                第一次用？看使用指导
              </Link>
            )}
          </div>
        </section>
      </>
    );
  }

  const name = current.nickname || current.name;
  const searched = needle.trim().toLowerCase();
  const matches = (point: KpPoint) =>
    point.name.toLowerCase().includes(searched) ||
    point.id.toLowerCase().includes(searched);

  function pointRow(point: KpPoint, showGrade?: KpGrade) {
    const state = tierOf(point.id);
    const cap = point.tier_cap ? tierLabel(tiers, point.tier_cap) : "";
    const notes = [
      showGrade?.name,
      cap && `最高练到 ${cap}`,
      state && `现在练第 ${state.tier} 档`,
    ].filter(Boolean);
    const chosen = comboIds.includes(point.id);
    return (
      <li key={point.id} className={chosen ? "kp-row selected" : "kp-row"}>
        <div className="kp-text">
          <span className="kp-name">{point.name}</span>
          {notes.length > 0 && (
            <span className="muted small">{notes.join(" · ")}</span>
          )}
        </div>
        <div className="kp-actions">
          <button
            type="button"
            className={chosen ? "button" : "button ghost"}
            title="加进组合：和别的知识点串在一道题里出。几个都行，切到别的科还能接着挑"
            disabled={starting}
            onClick={() => toggle(point.id)}
          >
            {chosen ? "✓ 已加入" : "＋ 组合"}
          </button>
          <button
            type="button"
            className="button"
            disabled={starting}
            onClick={() => void begin({ kp_id: point.id })}
          >
            练这个
          </button>
        </div>
      </li>
    );
  }

  function chapterBlock(chapter: KpChapter) {
    return (
      <details key={chapter.label} className="chapter" open>
        <summary>
          {chapter.label}
          <span className="muted small"> {chapter.points.length} 个知识点</span>
        </summary>
        <ul className="kp-list">
          {chapter.points.map((point) => pointRow(point))}
        </ul>
      </details>
    );
  }

  return (
    <>
      <h1 className="page-title">
        {name}，今天练点什么？{" "}
        <span className="badge">{subjectName(subject)}</span>
      </h1>
      <p className="muted">
        {current.coach_name}
        已经准备好了。挑一个知识点，做对了就往上升一档，一直练到拔高拓展；想把几个知识点串在一起练，点知识点右边的“＋
        组合”。
      </p>
      {tree.length === 0 && (
        <p className="banner info">
          {subjectName(subject)}的知识库还没载入，先载入才能挑知识点。
          <button
            type="button"
            className="button"
            onClick={() => void loadSubject()}
          >
            载入
          </button>
        </p>
      )}
      {current.onboarding_state === "created" && (
        <p className="banner info onboarding-hint">
          还没告诉{current.coach_name}
          学校讲到哪了。花几分钟做一遍初始化，它出题会更对路；不做也能直接练。
          <Link className="button" to={`/start?subject=${subject}`}>
            去做初始化
          </Link>
        </p>
      )}
      {current.onboarding_state !== "created" && missing.length > 0 && (
        <p className="banner info onboarding-hint">
          还不知道学校{missing.map(subjectName).join("、")}
          讲到哪了。标一下讲到哪几章，{current.coach_name}才会推荐正在学的内容。
          <Link className="button" to={`/start?subject=${missing[0]}`}>
            去标一下
          </Link>
        </p>
      )}
      {error && <p className="banner danger">{error}</p>}

      {open && (
        <section className="card">
          <div className="row between wrap">
            <div>
              <strong>上次还有一次没练完</strong>
              <p className="muted small">
                {moment(open.started_at)}开始的。接着练，做过的题才会记进去。
              </p>
            </div>
            <Link className="button primary" to={`/practice/${open.id}`}>
              接着练
            </Link>
          </div>
        </section>
      )}

      {plan && plan.entries.length > 0 && (
        <section className="card today">
          <div className="row between wrap">
            <h2>
              {plan.done >= plan.total && plan.total > 0
                ? "今天的都做完了"
                : "今天建议先做这些"}
            </h2>
            <span className="muted small">
              {plan.total > 0
                ? `${plan.total} 件事，做完 ${plan.done} 件，大约 ${plan.estimated} 分钟`
                : ""}
              <Link to="/today"> 今日</Link>
            </span>
          </div>
          <PlanList
            entries={plan.entries}
            tiers={tiers}
            tiersOf={tiersOf}
            subject={subject}
            disabled={starting}
            onBegin={(input) => void begin(input)}
          />
          {plan.note && (
            <p className="muted small">
              {plan.note}
              {plan.needs_progress && (
                <>
                  {" "}
                  <Link to={`/start?subject=${plan.progress_missing[0] ?? ""}`}>
                    去标一下
                  </Link>
                </>
              )}
            </p>
          )}
        </section>
      )}

      <div className="start-grid">
        <section className="card">
          <h2>练一个知识点</h2>
          <div className="row wrap">
            <label className="field inline">
              <span>年级</span>
              <select
                value={grade}
                onChange={(event) => setPicked(Number(event.target.value))}
              >
                {tree.map((item) => (
                  <option key={item.grade} value={item.grade}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field inline grow">
              <span>找知识点</span>
              <input
                value={needle}
                placeholder="输入名字，或者编号里的几个字"
                onChange={(event) => setNeedle(event.target.value)}
              />
            </label>
          </div>

          {searched ? (
            <ul className="kp-list">
              {tree.flatMap((item) =>
                item.chapters.flatMap((chapter) =>
                  chapter.points
                    .filter(matches)
                    .map((point) => pointRow(point, item)),
                ),
              )}
            </ul>
          ) : (
            <div className="kp-scroll">
              {tree
                .find((item) => item.grade === grade)
                ?.chapters.map((chapter) => chapterBlock(chapter))}
            </div>
          )}
        </section>

        <aside className="stack">
          <section className="card">
            <h2>组合题：把几个知识点串起来</h2>
            <p className="muted small">
              考试里拉分的是这种题：每个知识点单拎出来会还不够，还得看得出先做哪一步、后做哪一步。
              点知识点右边的“＋组合”，挑两个以上，几个都行，跨章、跨年级、跨科都可以，出一道把它们串起来的题；
              做对了照样一档一档往上升，最高到第 6 档。
            </p>
            {suggested.length > 0 && (
              <>
                <p className="muted small">不知道怎么搭？试试这些：</p>
                <ul className="combo-list">
                  {suggested.map((combo) => (
                    <li key={combo.kp_ids.join("+")}>
                      <div>
                        <strong>{combo.names.join(" ＋ ")}</strong>
                        <span className="muted small">{combo.reason}</span>
                      </div>
                      <button
                        type="button"
                        className="button"
                        disabled={starting}
                        onClick={() =>
                          setTray({
                            key: trayKey,
                            items: combo.kp_ids.map((id) => ({
                              id,
                              name: names.get(id) ?? id,
                              subject,
                            })),
                          })
                        }
                      >
                        用这组
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>

          <section className="card">
            <h2>有一道题不会做？</h2>
            <p className="muted small">
              作业里、卷子上卡住的题，交给{current.coach_name}：拍下来、传
              PDF，或者打出来， 它带你一步一步想，不直接告诉你答案。
            </p>
            <Link className="button primary" to="/help">
              去解题辅导
            </Link>
          </section>

          <section className="card">
            <h2>有一个问题想知道为什么？</h2>
            <p className="muted small">
              上课没来得及问的，拿来和{current.coach_name}
              聊。没有题、不打分，聊完它记住你对什么着迷。
            </p>
            <Link className="button" to="/explore">
              去课外探索
            </Link>
          </section>

          <section className="card">
            <h2>练过的</h2>
            {finished.length === 0 && <p className="muted small">还没练过。</p>}
            <ul className="history">
              {finished.map((session) => (
                <li key={session.id}>
                  <Link to={`/practice/${session.id}`} className="history-row">
                    <span className="muted small">
                      {moment(session.started_at)}
                    </span>
                    <span>
                      {session.title ||
                        session.summary?.what_practised.join("、") ||
                        "一次练习"}
                    </span>
                    {session.summary && (
                      <span className="muted small">{doneWords(session)}</span>
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        </aside>
      </div>

      {inTray.length > 0 && (
        <div className="combo-bar" role="region" aria-label="组合题">
          <span className="combo-lead">组合题</span>
          {inTray.map((item) => (
            <span key={item.id} className="combo-chip">
              {crosses && (
                <span className="combo-subject">
                  {subjectName(item.subject)}
                </span>
              )}
              {item.name}
              <button
                type="button"
                aria-label={`把${item.name}拿出组合`}
                disabled={starting}
                onClick={() => toggle(item.id)}
              >
                ×
              </button>
            </span>
          ))}
          <span className="muted small">
            {inTray.length < COMBO_LEAST
              ? "再选一个知识点"
              : crosses
                ? "可以开始了：跨科的组合题照第一个知识点那一科来"
                : "可以开始了，也可以再加；想跨科，切到别的科接着挑"}
          </span>
          <span className="grow" />
          <button
            type="button"
            className="button ghost"
            disabled={starting}
            onClick={() => setTray({ key: trayKey, items: [] })}
          >
            清空
          </button>
          <button
            type="button"
            className="button primary"
            disabled={starting || inTray.length < COMBO_LEAST}
            onClick={() => void begin({ kp_ids: comboIds })}
          >
            开始组合练习
          </button>
        </div>
      )}
    </>
  );
}
