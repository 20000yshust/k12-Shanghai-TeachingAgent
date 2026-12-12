import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../api";
import { useBoot, useTierNames } from "../boot";
import PlanList, { type BeginInput } from "../components/PlanList";
import RecommendCard from "../components/RecommendCard";
import { day, doneWords, isoDay, moment, weekday } from "../labels";
import { useStudent } from "../student";
import type { SessionInfo, TodayPlan, WeekPlan } from "../types";

export default function TodayPage() {
  const navigate = useNavigate();
  const { current, students, subjectName } = useStudent();
  const boot = useBoot();
  // 今天的事各科都有：档位的名字照每一件事自己的学科叫。
  const tiersOf = useTierNames();
  const [plan, setPlan] = useState<TodayPlan | null>(null);
  const [week, setWeek] = useState<WeekPlan | null>(null);
  const [history, setHistory] = useState<SessionInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const studentId = current?.id ?? null;

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    Promise.all([
      api.students.today(studentId),
      // 周计划取不到不影响今天的事。
      api.weeks.get(studentId).catch(() => null),
      api.sessions.history(studentId),
    ])
      .then(([nextPlan, nextWeek, nextHistory]) => {
        if (cancelled) return;
        setPlan(nextPlan);
        setWeek(nextWeek);
        setHistory(nextHistory);
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId]);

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
        <h1 className="page-title">今日</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，才会有每天的计划。"
            : "正在读取档案……"}
          <div className="row wrap">
            <Link className="button primary" to="/students">
              去建档案
            </Link>
          </div>
        </section>
      </>
    );
  }

  const name = current.nickname || current.name;
  const coach = current.coach_name;
  const tiers = boot?.subjects[0]?.difficulty_tiers ?? [];
  const today = isoDay();
  const used = plan ? Math.round(plan.used_today / 60) : 0;
  const limit = plan ? Math.round(plan.limit_today / 60) : 0;
  const todays = history.filter(
    (session) => session.ended_at && day(session.ended_at) === day(today),
  );
  const allDone = plan !== null && plan.total > 0 && plan.done >= plan.total;

  return (
    <>
      <h1 className="page-title">{name}的今天</h1>
      <p className="muted">
        {day(today)} {weekday(today)}
        {plan && (
          <>
            {" "}
            · 排了 {plan.total} 件事，做完 {plan.done} 件 · 练了 {used}{" "}
            分钟，一天最多 {limit} 分钟
          </>
        )}
      </p>
      {error && <p className="banner danger">{error}</p>}

      {plan && plan.needs_progress && (
        <p className="banner info">
          {plan.progress_missing.length > 0
            ? `还不知道学校${plan.progress_missing
                .map((id) => subjectName(id))
                .join("、")}讲到哪了，这几科排不出对路的计划。`
            : "还不知道学校讲到哪了，排不出对路的计划。"}
          <Link to={`/start?subject=${plan.progress_missing[0] ?? ""}`}>
            去标一下
          </Link>
        </p>
      )}
      {plan && used >= limit && (
        <p className="banner info">今天练得够多了，歇一歇，明天再来。</p>
      )}

      <section className="card today">
        <div className="row between wrap">
          <h2>
            {allDone
              ? "今天的都做完了"
              : plan && plan.total === 0
                ? "今天没有特别要练的"
                : "今天做这几件"}
          </h2>
          {week && <Link to="/week">这一周的计划</Link>}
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
            onBegin={(input) => void begin(input)}
          />
        )}
        {plan && plan.note && <p className="muted small">{plan.note}</p>}
      </section>

      {/* 课外推荐：推荐员从家长的拓展库里挑的。库里挑不出来、或者还在挑，这张卡不占地方。 */}
      <RecommendCard studentId={current.id} />

      <div className="start-grid">
        <section className="card">
          <h2>还想练别的</h2>
          <p className="muted small">
            自己挑一个知识点开始，带一道不会的题来找{coach}
            ，或者拿一个想知道“为什么”的问题来聊。
          </p>
          <div className="row wrap">
            <Link className="button" to="/practice">
              挑知识点练
            </Link>
            <Link className="button" to="/help">
              解题辅导
            </Link>
            <Link className="button" to="/explore">
              课外探索
            </Link>
          </div>
        </section>
        <section className="card">
          <h2>今天练过的</h2>
          {todays.length === 0 && <p className="muted small">今天还没练过。</p>}
          <ul className="history">
            {todays.map((session) => (
              <li key={session.id}>
                <Link to={`/practice/${session.id}`} className="history-row">
                  <span className="muted small">
                    {moment(session.ended_at ?? session.started_at)}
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
    </>
  );
}
