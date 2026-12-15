// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../api";
import { useBoot } from "../boot";
import RichText from "../components/RichText";
import { day, dueWord, tierLabel } from "../labels";
import { useStudent } from "../student";
import type { MistakeBook, MistakeEntry, MistakeStatus, Tier } from "../types";

const TABS: { key: MistakeStatus; label: string }[] = [
  { key: "open", label: "在复习" },
  { key: "mastered", label: "已掌握" },
  { key: "retired", label: "已收起" },
];

const EMPTY: MistakeBook = {
  status: "open",
  counts: { open: 0, due: 0, mastered: 0, retired: 0 },
  upcoming: [],
  rows: [],
};

const EMPTY_WORDS: Record<MistakeStatus, string> = {
  open: "错题本还是空的。练习里没做出来的题、卷子上做错的题，会自己收进来。",
  mastered:
    "还没有过关收起来的错题。手误一类的换个数再做两回、没学会一类的五次都过关，就收在这里。",
  retired: "没有收起的错题。",
};

export default function MistakesPage() {
  const navigate = useNavigate();
  const { current, students, subject, subjectName } = useStudent();
  const boot = useBoot();
  // 错题本是按科分开的：只列现在选的这一科，档位的名字也照这一科说。
  const tiers =
    boot?.subjects.find((item) => item.id === subject)?.difficulty_tiers ?? [];
  const [status, setStatus] = useState<MistakeStatus>("open");
  const [book, setBook] = useState<MistakeBook>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // 收起、放回之后要重读一遍：动一下这个数，下面取数的那一段就再跑一次。
  const [tick, setTick] = useState(0);
  const studentId = current?.id ?? null;

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    api.mistakes
      .list(studentId, status, subject)
      .then((next) => {
        if (cancelled) return;
        setBook(next);
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, status, subject, tick]);

  async function startReview() {
    if (studentId === null) return;
    setBusy(true);
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        review: true,
        subject,
      });
      navigate(`/practice/${view.session.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function act(entry: MistakeEntry, work: "retire" | "restore") {
    if (
      work === "retire" &&
      !window.confirm(
        "把这道错题收起来，不再排复习？题目和记录都留着，以后能放回来。",
      )
    ) {
      return;
    }
    setBusy(true);
    try {
      if (work === "retire") await api.mistakes.retire(entry.id, "");
      else await api.mistakes.restore(entry.id);
      setTick((value) => value + 1);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  if (!current) {
    return (
      <>
        <h1 className="page-title">错题本</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，才会有错题本。"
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
  const { counts, rows, upcoming } = book;
  const due = counts.due;

  return (
    <>
      <h1 className="page-title">
        {name}的错题本 <span className="badge">{subjectName(subject)}</span>
      </h1>
      <p className="muted">
        做错的题过几天换个样子再考一次，走哪条路看错因：手误一类的（轻量复核）同一档换个数，第
        1、10
        天各做一回；没学会一类的（专项拆解）头一回先降一档、把题拆开一点，第
        1、3、7、15、30
        天各做一回，后面换成结构不一样的题。一次做对才算过关；没过关的从第一天再来一轮。错题本是按科分开的，要看别的科，在左侧栏
        “练哪一科”里换一科。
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

      {due > 0 && (
        <section className="card review-call">
          <div className="row between wrap">
            <div>
              <strong>今天有 {due} 道错题到期</strong>
              <p className="muted small">
                {name}以前做错的题，换个样子再做一遍。一次最多五道，大约{" "}
                {4 * Math.min(due, 5)} 分钟。
              </p>
            </div>
            <button
              type="button"
              className="button primary"
              disabled={busy}
              onClick={() => void startReview()}
            >
              开始复习
            </button>
          </div>
        </section>
      )}

      <div className="row wrap">
        <div className="segmented">
          {TABS.map((tab) => (
            <button
              key={tab.key}
              type="button"
              className={status === tab.key ? "selected" : ""}
              onClick={() => setStatus(tab.key)}
            >
              {tab.label}
              <span className="tab-count">
                {tab.key === "open" ? counts.open : counts[tab.key]}
              </span>
            </button>
          ))}
        </div>
        {status === "open" && upcoming.length > 0 && (
          <span className="muted small">
            接下来：
            {upcoming
              .slice(0, 3)
              .map((slot) => `${dueWord(slot.due_day)} ${slot.count} 道`)
              .join("、")}
          </span>
        )}
      </div>

      {!error && rows.length === 0 && (
        <p className="muted">{EMPTY_WORDS[status]}</p>
      )}
      <div className="stack">
        {rows.map((entry) => (
          <MistakeCard
            key={entry.id}
            entry={entry}
            tiers={tiers}
            busy={busy}
            act={act}
          />
        ))}
      </div>
    </>
  );
}

function MistakeCard({
  entry,
  tiers,
  busy,
  act,
}: {
  entry: MistakeEntry;
  tiers: Tier[];
  busy: boolean;
  act: (entry: MistakeEntry, work: "retire" | "restore") => Promise<void>;
}) {
  const open = entry.status === "open";
  return (
    <section
      className={
        open && entry.next?.overdue ? "card mistake due" : "card mistake"
      }
    >
      <div className="row between wrap">
        <div>
          <strong>{entry.origin}</strong>
          <span className="muted small">
            {" "}
            {day(entry.created_at)} · {tierLabel(tiers, entry.tier)}
          </span>
        </div>
        <div className="row wrap">
          {entry.kp_names.map((name) => (
            <span key={name} className="chip static">
              {name}
            </span>
          ))}
          {entry.error_name && (
            <span className="chip static">{entry.error_name}</span>
          )}
          {/* 按错因分两条路：手误一类的只是轻量复核，没学会一类的专项拆解（见 Schedule）。 */}
          {entry.lane_word && (
            <span
              className="chip static"
              title={
                entry.lane === "slip"
                  ? "看样子是手误：同一档换个数再做两回就行"
                  : "看样子是没学会：先降一档拆开练，再换结构不一样的题做"
              }
            >
              {entry.lane_word}
            </span>
          )}
        </div>
      </div>

      <RichText text={entry.stem} />

      <details className="mistake-more">
        <summary>当时的作答和参考解答</summary>
        <div className="labeled">
          <span>错在</span>
          <div>
            {entry.error_name || "没做出来"}
            {entry.first_error_step ? `，第 ${entry.first_error_step} 步` : ""}
          </div>
        </div>
        <div className="labeled">
          <span>当时写的</span>
          <div>
            {entry.student_answer ? (
              <RichText text={entry.student_answer} />
            ) : (
              <span className="muted">没写出来</span>
            )}
            {entry.answer_photo_id && (
              <a
                href={api.files.url(entry.answer_photo_id)}
                target="_blank"
                rel="noreferrer"
              >
                看当时的卷面
              </a>
            )}
            {entry.question_photo_id && (
              <a
                href={api.files.url(entry.question_photo_id)}
                target="_blank"
                rel="noreferrer"
              >
                看题目的照片
              </a>
            )}
          </div>
        </div>
        {entry.solution_steps.length > 0 && (
          <div className="labeled">
            <span>参考解答</span>
            <div>
              <RichText
                text={entry.solution_steps
                  .map((step, index) => `${index + 1}. ${step}`)
                  .join("\n")}
              />
              {entry.final_answer && (
                <p>
                  <strong>答案：</strong>
                  <RichText text={entry.final_answer} />
                </p>
              )}
            </div>
          </div>
        )}
      </details>

      <Schedule entry={entry} />

      <div className="row between wrap">
        <span className="muted small">{sourceLink(entry)}</span>
        {open && (
          <button
            type="button"
            className="button ghost"
            disabled={busy}
            onClick={() => void act(entry, "retire")}
          >
            收起这道，不再复习
          </button>
        )}
        {entry.status === "retired" && (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => void act(entry, "restore")}
          >
            放回复习
          </button>
        )}
      </div>
    </section>
  );
}

function sourceLink(entry: MistakeEntry) {
  if (entry.session_id) {
    return (
      <Link to={`/practice/${entry.session_id}`}>
        回到记下这道错题的那次
        {entry.origin.startsWith("解题辅导") ? "辅导" : "练习"}
      </Link>
    );
  }
  if (entry.paper_id) {
    return <Link to={`/papers/${entry.paper_id}`}>看那份卷子</Link>;
  }
  return null;
}

/** 这条路线一共几次：一次、两次……说给人听。 */
function passedWord(count: number): string {
  const words = ["一", "两", "三", "四", "五", "六", "七", "八", "九", "十"];
  return `${words[count - 1] ?? count}次`;
}

function Schedule({ entry }: { entry: MistakeEntry }) {
  const open = entry.status === "open";
  return (
    <div className="review">
      <div className="row between wrap">
        <span className="muted small">
          {open &&
            entry.next &&
            `${dueWord(entry.next.due_day)}做第 ${entry.next.sequence} 次`}
          {!open &&
            entry.status === "mastered" &&
            `${passedWord(entry.schedule.length)}都过了`}
          {entry.status === "retired" && "收起了，不再排复习"}
          {entry.cycle > 1 && ` · 这是第 ${entry.cycle} 轮`}
        </span>
        {entry.times_reviewed > 0 && (
          <span className="muted small">
            重做过 {entry.times_reviewed} 次，过了 {entry.times_correct} 次
          </span>
        )}
      </div>
      <ol className="review-steps">
        {entry.schedule.map((slot) => {
          const next = open && entry.next?.sequence === slot.sequence;
          const word =
            slot.status === "done"
              ? "过了"
              : slot.status === "skipped"
                ? "没过"
                : next
                  ? entry.next?.overdue
                    ? "今天该做"
                    : dueWord(slot.due_day)
                  : day(slot.due_day);
          const kind =
            slot.status === "done"
              ? "done"
              : slot.status === "skipped"
                ? "failed"
                : next
                  ? entry.next?.overdue
                    ? "due"
                    : "next"
                  : "";
          return (
            <li key={slot.sequence} className={kind}>
              <span className="review-dot" aria-hidden>
                {slot.status === "done"
                  ? "✓"
                  : slot.status === "skipped"
                    ? "✗"
                    : slot.sequence}
              </span>
              <span className="review-when">第 {slot.interval_days} 天</span>
              <span className="review-state">{word}</span>
            </li>
          );
        })}
      </ol>
      {entry.history.length > 0 && (
        <p className="muted small">
          重做记录：
          {entry.history.map((record) => (
            <span
              key={`${record.cycle}-${record.sequence}`}
              className="review-record"
            >
              {record.session_id ? (
                <Link to={`/practice/${record.session_id}`}>
                  第 {record.cycle} 轮第 {record.sequence} 次{" "}
                  {record.passed ? "✓" : "✗"}
                </Link>
              ) : (
                <>
                  第 {record.cycle} 轮第 {record.sequence} 次{" "}
                  {record.passed ? "✓" : "✗"}
                </>
              )}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}
