// 作者: Niles Yang，商用必究
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../api";
import { day, isoDay, mondayOf, shiftDays, span, weekday } from "../labels";
import { useStudent } from "../student";
import type { WeekChange, WeekDay, WeekPlan, WeekSession } from "../types";

const KIND_CLASS: Record<string, string> = {
  review: "badge primary",
  diagnose: "badge warn",
  mix: "badge ok",
};

const VACATION_WORDS: Record<string, string> = {
  winter: "寒假",
  summer: "暑假",
};

export default function WeekPage() {
  const { current, students, subjectName } = useStudent();
  // 往前看一周、往回看几周。0 是这一周，-1 是下一周。
  const [back, setBack] = useState(0);
  const [week, setWeek] = useState<WeekPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const [addDay, setAddDay] = useState("");
  const [addKp, setAddKp] = useState("");
  // 商量和家长调整各忙各的，按钮上的字才对得上。
  const [busy, setBusy] = useState(false);
  const [talking, setTalking] = useState(false);
  const studentId = current?.id ?? null;
  const today = isoDay();
  const weekStart = shiftDays(mondayOf(today), -7 * back);

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    api.weeks
      .get(studentId, weekStart)
      .then((next) => {
        if (cancelled) return;
        setWeek(next);
        setError(null);
      })
      .catch((reason) => {
        if (cancelled) return;
        setWeek(null);
        setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, weekStart]);

  async function run(work: () => Promise<WeekPlan>, talk = false) {
    if (talk) setTalking(true);
    else setBusy(true);
    try {
      setWeek(await work());
      setError(null);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setTalking(false);
      setBusy(false);
    }
  }

  function say(event: FormEvent) {
    event.preventDefault();
    const message = text.trim();
    if (!week || !message) return;
    setText("");
    void run(() => api.weeks.talk(week.id, message), true);
  }

  function change(changes: WeekChange[]) {
    if (!week || !current) return;
    void run(() => api.weeks.adjust(week.id, current.id, changes));
  }

  if (!current) {
    return (
      <>
        <h1 className="page-title">周计划</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，才会有周计划。"
            : "正在读取档案……"}
          <div className="row wrap">
            <Link className="button primary" to="/family">
              去建档案
            </Link>
          </div>
        </section>
      </>
    );
  }

  const name = current.nickname || current.name;
  const coach = current.coach_name;
  // 换了一周之后，旧的先不显示，等新的取回来。
  const shown = week && week.week_start === weekStart ? week : null;
  // 这一周收账了：日子过完了，或者周报已经写出来（应用重新打开时会把上一周补上）。
  const finished =
    shown !== null && (shown.week_end < today || shown.status === "closed");
  // 这一周的事不止一科：每一项前面写上是哪一科，挑知识点时也带上学科。
  const tagged =
    shown !== null &&
    new Set(
      shown.days
        .flatMap((info) => info.sessions)
        .map((session) => session.subject ?? "")
        .filter(Boolean),
    ).size > 1;
  const topicsTagged =
    shown !== null &&
    new Set(shown.topics.map((topic) => topic.subject ?? "").filter(Boolean))
      .size > 1;

  return (
    <>
      <h1 className="page-title">{name}这一周的计划</h1>
      <div className="row wrap week-nav">
        <button
          type="button"
          className="button ghost"
          onClick={() => setBack(back + 1)}
        >
          上一周
        </button>
        {back > -1 && (
          <button
            type="button"
            className="button ghost"
            onClick={() => setBack(back - 1)}
          >
            下一周
          </button>
        )}
        {back !== 0 && (
          <button
            type="button"
            className="button ghost"
            onClick={() => setBack(0)}
          >
            回到这一周
          </button>
        )}
        <Link className="link" to="/today">
          今日
        </Link>
        {finished && shown.report && (
          <Link className="button primary" to={`/reports/${shown.report.id}`}>
            看这一周的周报
          </Link>
        )}
      </div>

      {error && (
        <section className="card">
          <p className="banner danger">{error}</p>
          {back > 0 && <p className="muted small">那一周没有排过计划。</p>}
        </section>
      )}
      {!shown && !error && <p className="muted">正在读这一周的计划……</p>}

      {shown && (
        <>
          <p className="muted">
            {span(shown.week_start, shown.week_end)} ·{" "}
            <span className="badge primary">{shown.status_word}</span> · 一共{" "}
            {shown.minutes} 分钟，每天按 {shown.days[0].limit} 分钟排
            {shown.vacation &&
              `（${VACATION_WORDS[shown.vacation] ?? "假期"}：一天可以排两项）`}
          </p>
          <section className="card">
            <h2>这一周的目标</h2>
            <p>{shown.goal}</p>
          </section>

          {finished && !shown.report && (
            <p className="banner info">
              {shown.status === "closed"
                ? "这一周没有练习记录，没有周报。"
                : "这一周过完了，周报还在写，稍等刷新一下。"}
            </p>
          )}

          <div className="week-grid">
            {shown.days.map((info) => (
              <DayCard
                key={info.day}
                info={info}
                tagged={tagged}
                days={shown.days}
                today={today}
                adjustable={shown.can_adjust}
                busy={busy}
                // 挪哪一项要说到是哪一科：同一天可能有几科的复习。
                onMove={(session, to) =>
                  change([
                    {
                      op: "move",
                      day: session.day,
                      kind: session.kind,
                      kp_id: session.kp_id,
                      subject: session.subject,
                      to,
                    },
                  ])
                }
                onDrop={(session) =>
                  change([
                    {
                      op: "skip",
                      day: session.day,
                      kind: session.kind,
                      kp_id: session.kp_id,
                      subject: session.subject,
                    },
                  ])
                }
              />
            ))}
          </div>

          {!finished && (
            <section className="card">
              <h2>和{coach}商量</h2>
              {shown.talk.length === 0 && shown.can_talk && (
                <p className="muted small">
                  想换个日子、少练一点、多练某个知识点，直接说。办得到的{coach}
                  会改，办不到的它会告诉你为什么。
                </p>
              )}
              {shown.talk.length > 0 && (
                <ul className="week-talk">
                  {shown.talk.map((entry, at) => (
                    <li key={at} className={`week-say ${entry.who}`}>
                      {entry.who === "student" && <p>{entry.text}</p>}
                      {entry.who === "coach" && (
                        <>
                          <p>
                            <strong>{coach}</strong>：{entry.text}
                          </p>
                          {entry.notes?.map((line) => (
                            <p key={line} className="muted small">
                              改了：{line}
                            </p>
                          ))}
                          {entry.refused?.map((line) => (
                            <p key={line} className="muted small">
                              没改成：{line}
                            </p>
                          ))}
                        </>
                      )}
                      {entry.who === "parent" && (
                        <p className="muted small">
                          家长调整了：{entry.notes?.join("；") || "没有改动"}
                          {entry.refused && entry.refused.length > 0 && (
                            <>（没改成：{entry.refused.join("；")}）</>
                          )}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {shown.can_talk ? (
                <form className="row wrap week-say-box" onSubmit={say}>
                  <input
                    className="grow"
                    value={text}
                    disabled={talking}
                    placeholder={`跟${coach}说，比如“周三要考试，那天别排”`}
                    onChange={(event) => setText(event.target.value)}
                  />
                  <button
                    type="submit"
                    className="button primary"
                    disabled={talking || text.trim() === ""}
                  >
                    {talking ? "教练在想…" : "发送"}
                  </button>
                </form>
              ) : (
                <p className="muted small">
                  {shown.confirmed_by === "student"
                    ? "这一周定下来了。想改，点下面的“重新商量”。"
                    : "家长定了计划。要改，请家长点“重新商量”。"}
                </p>
              )}
            </section>
          )}

          <details className="card week-parent" open={shown.can_confirm}>
            <summary>
              <strong>家长：调整和确认</strong>
            </summary>
            {shown.status === "confirmed" && (
              <p>
                已经定了。
                {shown.confirmed_by === "student"
                  ? "这一周是孩子自己定的。"
                  : ""}
                {shown.parent_note && `备注：${shown.parent_note}`}
                {!finished && (
                  <button
                    type="button"
                    className="button ghost"
                    disabled={busy}
                    onClick={() =>
                      void run(() => api.weeks.reopen(shown.id, current.id))
                    }
                  >
                    重新商量
                  </button>
                )}
              </p>
            )}
            {shown.can_adjust && (
              <>
                <p className="muted small">
                  哪一天的练习可以挪走或去掉，也可以加一项；错题复习只能挪。改完点“就这样定了”。
                </p>
                <div className="row wrap">
                  <label className="field inline">
                    <span>加一项</span>
                    <select
                      value={addKp}
                      onChange={(event) => setAddKp(event.target.value)}
                    >
                      <option value="">挑一个知识点</option>
                      {shown.topics.map((topic) => (
                        <option key={topic.kp_id} value={topic.kp_id}>
                          {topicsTagged && topic.subject_name
                            ? `${topic.subject_name}·${topic.kp_name}`
                            : topic.kp_name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field inline">
                    <span>排在</span>
                    <select
                      value={addDay}
                      onChange={(event) => setAddDay(event.target.value)}
                    >
                      <option value="">哪一天</option>
                      {shown.days
                        .filter((item) => item.day >= today)
                        .map((item) => (
                          <option key={item.day} value={item.day}>
                            {item.label}（{day(item.day)}）
                          </option>
                        ))}
                    </select>
                  </label>
                  <button
                    type="button"
                    className="button"
                    disabled={busy || addKp === "" || addDay === ""}
                    onClick={() =>
                      change([{ op: "add", day: addDay, kp_id: addKp }])
                    }
                  >
                    加进这一周
                  </button>
                </div>
                {shown.topics.length === 0 && (
                  <p className="muted small">
                    还不知道学校{subjectName(current.subjects[0])}
                    讲到哪了，加不了练习。
                    <Link to={`/start?subject=${current.subjects[0] ?? ""}`}>
                      去标一下
                    </Link>
                  </p>
                )}
              </>
            )}
            {shown.can_confirm && (
              <div className="row wrap">
                <input
                  placeholder="备注（可以不写）"
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                />
                <button
                  type="button"
                  className="button primary"
                  disabled={busy}
                  onClick={() =>
                    void run(() =>
                      api.weeks.confirm(shown.id, current.id, note.trim()),
                    )
                  }
                >
                  就这样定了
                </button>
                {/* 初中起孩子自己也能定：自主学习者阶梯的一步，家长的不替他点。 */}
                {shown.can_confirm_self && (
                  <>
                    <span className="muted small">或者让孩子自己来：</span>
                    <button
                      type="button"
                      className="button"
                      disabled={busy}
                      onClick={() =>
                        void run(() =>
                          api.weeks.confirm(
                            shown.id,
                            current.id,
                            note.trim(),
                            "student",
                          ),
                        )
                      }
                    >
                      我自己定了这一周
                    </button>
                  </>
                )}
              </div>
            )}
          </details>
        </>
      )}
    </>
  );
}

function DayCard({
  info,
  tagged,
  days,
  today,
  adjustable,
  busy,
  onMove,
  onDrop,
}: {
  info: WeekDay;
  /** 这一周的事不止一科：每一项前面写上是哪一科。 */
  tagged: boolean;
  days: WeekDay[];
  today: string;
  adjustable: boolean;
  busy: boolean;
  onMove: (session: WeekSession, to: string) => void;
  onDrop: (session: WeekSession) => void;
}) {
  const kind = info.today
    ? "week-day today"
    : info.past
      ? "week-day past"
      : "week-day";
  return (
    <section className={kind}>
      <div className="row between">
        <strong>{info.label}</strong>
        <span className="muted small">
          {day(info.day)}
          {info.today && " · 今天"}
        </span>
      </div>
      {info.sessions.length === 0 ? (
        <p className="muted small">{info.past ? "没有安排" : "空着"}</p>
      ) : (
        <ul className="week-items">
          {info.sessions.map((session) => (
            <li
              key={`${session.day}-${session.kind}-${session.subject ?? ""}-${session.kp_id}`}
              className="week-item"
            >
              <div>
                <span className={KIND_CLASS[session.kind] ?? "badge"}>
                  {session.kind_word}
                </span>{" "}
                {tagged && session.subject_name && (
                  <>
                    <span className="badge">{session.subject_name}</span>{" "}
                  </>
                )}
                {session.title}
                <span className="muted small"> {session.minutes} 分钟</span>
              </div>
              {session.reason && (
                <p className="muted small">{session.reason}</p>
              )}
              {adjustable && info.day >= today && (
                <div className="row wrap week-tools">
                  <select
                    value=""
                    aria-label="挪到哪一天"
                    disabled={busy}
                    onChange={(event) => {
                      if (event.target.value)
                        onMove(session, event.target.value);
                    }}
                  >
                    <option value="">挪到…</option>
                    {moveTargets(days, info, today).map((target) => (
                      <option key={target.value} value={target.value}>
                        {target.text}
                      </option>
                    ))}
                  </select>
                  {session.kind !== "review" && (
                    <button
                      type="button"
                      className="button ghost"
                      disabled={busy}
                      onClick={() => onDrop(session)}
                    >
                      去掉
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {info.sessions.length > 0 && (
        <p className="muted small">
          {weekday(info.day)} · {info.minutes} 分钟
        </p>
      )}
    </section>
  );
}

/** 这一项还能挪到哪几天：今天起的别的日子。 */
function moveTargets(days: WeekDay[], info: WeekDay, today: string) {
  return days
    .filter((item) => item.day >= today && item.day !== info.day)
    .map((item) => ({
      value: item.day,
      text: `${item.label}（${day(item.day)}）`,
    }));
}
