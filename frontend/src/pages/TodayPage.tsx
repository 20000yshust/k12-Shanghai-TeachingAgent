// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../api";
import { useBoot, useFeatures, useTierNames } from "../boot";
import PlanList, { type BeginInput } from "../components/PlanList";
import RecommendCard from "../components/RecommendCard";
import {
  day,
  doneWords,
  gradeToShow,
  isoDay,
  moment,
  tierLabel,
  weekday,
} from "../labels";
import { useStudent } from "../student";
import type {
  Combo,
  KpChapter,
  KpGrade,
  KpPoint,
  KpState,
  SessionInfo,
  TodayPlan,
  WeekPlan,
} from "../types";

// 组合题至少串两个知识点；最多几个不设限，跨科也行。和后端的规矩一样。
const COMBO_LEAST = 2;

/** 挑进组合的一个知识点。名字和哪一科的一起记着：换到别的科以后，底条上还得写得出来。 */
type Picked = { id: string; name: string; subject: string };

/** “今日”页的“今天”一栏：最上面是没练完的那一次，然后是今天做这几件、“还想练别的”（原来“练习”页的挑知识点和组合题）、
 *  两张去问教练的入口卡、这周的课外推荐、练过的。 */
export default function TodayPage() {
  const navigate = useNavigate();
  const { current, students, subject, subjectName } = useStudent();
  const boot = useBoot();
  // 今天的事各科都有：档位的名字照每一件事自己的学科叫。
  const tiersOf = useTierNames();
  // 组合题是能关的功能：关着的时候不推荐、也加不进组合。
  const comboOn = useFeatures()("combo");
  const [plan, setPlan] = useState<TodayPlan | null>(null);
  const [week, setWeek] = useState<WeekPlan | null>(null);
  const [history, setHistory] = useState<SessionInfo[]>([]);
  // 这一科的知识地图。还没读回来是 null；读回来了还是空的，才说“还没载入”。
  const [tree, setTree] = useState<KpGrade[] | null>(null);
  // 每个知识点现在练第几档。
  const [states, setStates] = useState<KpState[]>([]);
  // 没练完的那一次（不分科）。
  const [open, setOpen] = useState<SessionInfo | null>(null);
  // 推荐几组可以搭在一起练组合题的知识点。
  const [suggested, setSuggested] = useState<Combo[]>([]);
  // 没自己挑过年级，就看这个孩子念几年级。
  const [picked, setPicked] = useState<number | null>(null);
  const [needle, setNeedle] = useState("");
  // 页面最上面的错（读不出今天的事、今天的事开不了）；挑知识点、开组合题出的错写在“还想练别的”里，手边看得见。
  const [error, setError] = useState<string | null>(null);
  const [pickError, setPickError] = useState<string | null>(null);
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
      api.students.today(studentId),
      // 周计划取不到不影响今天的事。
      api.weeks.get(studentId).catch(() => null),
      api.sessions.history(studentId),
      // 知识地图读不回来不算错：今天的事照样能练，只是自己挑不了知识点。
      api.kb.tree(subject).catch(() => [] as KpGrade[]),
      // 读不到“现在练第几档”，这一句就不写。
      api.memory
        .read(studentId)
        .then((page) => page.kp_states)
        .catch(() => [] as KpState[]),
      // 推荐不出组合也不算错：自己挑就是了。功能关着就不去问。
      comboOn
        ? api.students.combos(studentId, subject).catch(() => [] as Combo[])
        : Promise.resolve([] as Combo[]),
    ])
      .then(
        ([
          nextPlan,
          nextWeek,
          nextHistory,
          nextTree,
          nextStates,
          nextSuggested,
        ]) => {
          if (cancelled) return;
          setPlan(nextPlan);
          setWeek(nextWeek);
          setHistory(nextHistory);
          setTree(nextTree);
          setStates(nextStates);
          // 没练完的那一次不分科，都得让孩子找得回来。
          setOpen(
            nextHistory.find((session) => session.status !== "ended") ?? null,
          );
          setSuggested(nextSuggested);
          setError(null);
          setPickError(null);
        },
      )
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, subject, comboOn]);

  async function loadSubject() {
    try {
      await api.kb.load(subject);
      setTree(await api.kb.tree(subject));
      setPickError(null);
    } catch (reason) {
      setPickError(describeError(reason));
    }
  }

  /** 开一次练习。从今天的事开的，错了写在页面最上面；从“还想练别的”开的，错写在那里。 */
  async function begin(input: BeginInput, from: "plan" | "pick") {
    if (studentId === null) return;
    setStarting(true);
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        ...input,
      });
      navigate(`/practice/${view.session.id}`);
    } catch (reason) {
      if (from === "plan") setError(describeError(reason));
      else setPickError(describeError(reason));
    } finally {
      setStarting(false);
    }
  }

  if (!current) {
    return (
      <>
        <h1 className="page-title">今日</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，才会有每天的计划。"
            : "正在读取档案……"}
          <div className="row wrap">
            <Link className="button primary" to="/family">
              去建档案
            </Link>
            {/* 第一次用：先看一眼使用指导，知道从哪儿下手。 */}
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
  const coach = current.coach_name;
  // 档位的名字照这一科的学科包说：“还想练别的”里挑的是这一科的知识点。
  const tiers =
    boot?.subjects.find((item) => item.id === subject)?.difficulty_tiers ?? [];
  const today = isoDay();
  const used = plan ? Math.round(plan.used_today / 60) : 0;
  // 一天排了多少分钟：只是排计划的量，练超了不拦。
  const planned = plan ? Math.round(plan.limit_today / 60) : 0;
  const allDone = plan !== null && plan.total > 0 && plan.done >= plan.total;
  const grades = tree ?? [];
  const grade = gradeToShow(
    grades.map((item) => item.grade),
    current.grade,
    picked,
  );
  const tierOf = (kpId: string) => states.find((state) => state.kp_id === kpId);
  // 这次组合是哪个孩子的。换了人，原先挑的就不算了。
  const trayKey = `${studentId}`;
  const inTray = tray.key === trayKey ? tray.items : [];
  const comboIds = inTray.map((item) => item.id);
  const crosses = new Set(inTray.map((item) => item.subject)).size > 1;
  const names = new Map(
    grades.flatMap((item) =>
      item.chapters.flatMap((chapter) =>
        chapter.points.map((point) => [point.id, point.name] as const),
      ),
    ),
  );
  const searched = needle.trim().toLowerCase();
  const matches = (point: KpPoint) =>
    point.name.toLowerCase().includes(searched) ||
    point.id.toLowerCase().includes(searched);
  // 今天练完的那几次。今天的计划不分科：别科练的也得在这张单子上看得见（原来“今天练过的”那一张）。
  const endedToday = (session: SessionInfo) =>
    session.ended_at !== null && day(session.ended_at) === day(today);
  // “练过的”：这一科的全列；今天别的科练的也列，标上是哪一科。新的在前，今天的一定在最上面。
  const finished = history.filter(
    (session) => session.subject === subject || endedToday(session),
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
          {comboOn && (
            <button
              type="button"
              className={chosen ? "button" : "button ghost"}
              title="加进组合：和别的知识点串在一道题里出。几个都行，切到别的科还能接着挑"
              disabled={starting}
              onClick={() => toggle(point.id)}
            >
              {chosen ? "✓ 已加入" : "＋ 组合"}
            </button>
          )}
          <button
            type="button"
            className="button"
            disabled={starting}
            onClick={() => void begin({ kp_id: point.id }, "pick")}
          >
            练这个
          </button>
        </div>
      </li>
    );
  }

  function chapterBlock(chapter: KpChapter, index: number) {
    return (
      <details key={chapter.label} className="chapter" open={index === 0}>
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
    <div className="today-page">
      <h1 className="page-title">{name}的今天</h1>
      <p className="muted">
        {day(today)} {weekday(today)}
        {plan && (
          <>
            {" "}
            · 排了 {plan.total} 件事，做完 {plan.done} 件 · 练了 {used}{" "}
            分钟（每日上限 {planned} 分钟）
          </>
        )}
      </p>
      {error && <p className="banner danger">{error}</p>}

      {/* 刚过完的那个月，教练写了封信：最上面给个入口。 */}
      {plan?.letter && (
        <p className="banner info">
          {coach}给上个月的你写了一封信。{" "}
          <Link className="link" to={`/reports/${plan.letter.id}`}>
            看这封信
          </Link>
        </p>
      )}

      {/* 初始化：还没开始过的请他做一遍；做过一半的，只请他把还不知道讲到哪的那几科标一下。同一件事只说一次。 */}
      {current.onboarding_state === "created" && (
        <p className="banner info onboarding-hint">
          还没告诉{coach}
          学校讲到哪了。花几分钟做一遍初始化，它出题会更对路；不做也能直接练。
          <Link className="button" to={`/start?subject=${subject}`}>
            去做初始化
          </Link>
        </p>
      )}
      {current.onboarding_state !== "created" && plan?.needs_progress && (
        <p className="banner info onboarding-hint">
          {plan.progress_missing.length > 0
            ? `还不知道学校${plan.progress_missing
                .map((id) => subjectName(id))
                .join("、")}讲到哪了，这几科排不出对路的计划。`
            : "还不知道学校讲到哪了，排不出对路的计划。"}
          <Link
            className="button"
            to={`/start?subject=${plan.progress_missing[0] ?? ""}`}
          >
            去标一下
          </Link>
        </p>
      )}
      {/* 上次没练完的那一次，最先提：接着练，做过的题才会记进去。 */}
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

      {/* 宽屏上左边是今天的事和“还想练别的”，右边上下叠着两张入口卡、课外推荐和“练过的”；
          窄屏上这几个外壳不参与排版（见样式表里的 display: contents），从上往下一件挨一件。 */}
      <div className="today-body">
        <div className="today-main">
          <section className="card today">
            <div className="row between wrap">
              <h2>
                {allDone
                  ? "今天的都做完了"
                  : plan && plan.total === 0
                    ? "今天没有特别要练的"
                    : "今天做这几件"}
              </h2>
              {week && <Link to="/today?tab=week">这一周的计划</Link>}
            </div>
            {week && week.goal && (
              <p className="muted small">这一周：{week.goal}</p>
            )}
            {plan && (
              <PlanList
                entries={plan.entries}
                tiers={tiers}
                tiersOf={tiersOf}
                disabled={starting}
                onBegin={(input) => void begin(input, "plan")}
              />
            )}
            {plan && plan.note && !plan.needs_progress && (
              <p className="muted small">{plan.note}</p>
            )}
          </section>

          {tree !== null && tree.length === 0 && (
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

          {/* 还想练别的：原来“练习”页上的那两样——自己挑一个知识点练，把几个知识点串成组合题。 */}
          <div className="start-grid">
            <section className="card">
              <h2>还想练别的</h2>
              <p className="muted small">
                练一个知识点：选年级，找到它，点“练这个”就开始，做对了就往上升一档，
                一直练到拔高拓展。想把几个知识点串在一起练，点它右边的“＋组合”。
              </p>
              {pickError && <p className="banner danger">{pickError}</p>}
              <div className="row wrap">
                <label className="field inline">
                  <span>年级</span>
                  <select
                    value={grade}
                    onChange={(event) => setPicked(Number(event.target.value))}
                  >
                    {grades.map((item) => (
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
                  {grades.flatMap((item) =>
                    item.chapters.flatMap((chapter) =>
                      chapter.points
                        .filter(matches)
                        .map((point) => pointRow(point, item)),
                    ),
                  )}
                </ul>
              ) : (
                <div className="kp-scroll">
                  {grades
                    .find((item) => item.grade === grade)
                    ?.chapters.map((chapter, index) =>
                      chapterBlock(chapter, index),
                    )}
                </div>
              )}
            </section>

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
          </div>
        </div>

        <div className="today-side">
          {/* 两张入口卡：带一道题、带一个问题去找教练，都在“问教练”那一页里。 */}
          <section className="card">
            <h2>有一道题不会做？</h2>
            <p className="muted small">
              作业里、卷子上卡住的题，交给{coach}
              ：拍下来、传 PDF，或者打出来，它带你一步一步想，不直接告诉你答案。
            </p>
            <Link className="button primary" to="/coach">
              去解题辅导
            </Link>
          </section>

          <section className="card">
            <h2>有一个问题想知道为什么？</h2>
            <p className="muted small">
              上课没来得及问的，拿来和{coach}
              聊。没有题、不打分，聊完它记住你对什么着迷。
            </p>
            <Link className="button" to="/coach?tab=explore">
              去课外探索
            </Link>
          </section>

          {/* 课外推荐：推荐员从家长的拓展库里挑的。库里挑不出来、或者还在挑，这张卡不占地方。 */}
          <RecommendCard studentId={current.id} />

          <section className="card">
            <h2>练过的</h2>
            {finished.length === 0 && <p className="muted small">还没练过。</p>}
            <ul className="history">
              {finished.map((session) => (
                <li key={session.id}>
                  <Link to={`/practice/${session.id}`} className="history-row">
                    <span className="row">
                      <span className="muted small">
                        {moment(session.started_at)}
                      </span>
                      {endedToday(session) && (
                        <span className="badge primary">今天</span>
                      )}
                      {session.subject !== subject && (
                        <span className="badge">
                          {subjectName(session.subject)}
                        </span>
                      )}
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
        </div>
      </div>

      {/* 挑了知识点以后的底条：挑了哪几个、什么时候能开始。 */}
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
            onClick={() => void begin({ kp_ids: comboIds }, "pick")}
          >
            开始组合练习
          </button>
        </div>
      )}
    </div>
  );
}
