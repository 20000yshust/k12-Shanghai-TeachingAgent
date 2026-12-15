// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../api";
import { useStudent } from "../student";
import { moment } from "../labels";
import type { Roadmap, RoadPoint, RoadStatus, TierChangeRow } from "../types";

// 这几种状态各占一行，次序固定，看的时候不用找。
const ORDER: RoadStatus[] = [
  "solid",
  "working",
  "weak",
  "gap",
  "untaught",
  "unknown",
];

export default function RoadmapPage() {
  const navigate = useNavigate();
  const { current, students, subject, subjectName } = useStudent();
  const [road, setRoad] = useState<Roadmap | null>(null);
  const [changes, setChanges] = useState<TierChangeRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const studentId = current?.id ?? null;
  // 档位变化是各科混在一起列的：不止一科时每一条前面标上是哪一科。
  const tagged = new Set(changes.map((row) => row.subject)).size > 1;

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    Promise.all([
      api.students.roadmap(studentId, subject),
      api.students.tierChanges(studentId),
    ])
      .then(([next, log]) => {
        if (cancelled) return;
        setRoad(next);
        setChanges(log);
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, subject]);

  async function practise(kpId: string) {
    if (studentId === null) return;
    setStarting(true);
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        kp_id: kpId,
        subject,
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
        <h1 className="page-title">成长路线</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，才有成长路线。"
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

  return (
    <>
      <h1 className="page-title">
        {name}的成长路线 <span className="badge">{subjectName(subject)}</span>
      </h1>
      <p className="muted">
        本年级每个知识点到了哪一步。稳不稳看练习记录，讲没讲看“学校讲到哪了”。要看别的科，在左侧栏
        “练哪一科”里换一科。
        <Link to="/map"> 知识地图</Link>
      </p>
      {error && <p className="banner danger">{error}</p>}
      {road && !road.progress_set && (
        <p className="banner info">
          还没说学校{subjectName(subject)}讲到哪了，所以标不出哪些学过。
          <Link to={`/start?subject=${subject}`}>去标一下</Link>
        </p>
      )}
      {road && (
        <>
          <div className="row wrap stats">
            {ORDER.filter((status) => (road.counts[status] ?? 0) > 0).map(
              (status) => (
                <span key={status} className="stat">
                  <span className={`road-dot ${status}`} aria-hidden />
                  <strong>{road.counts[status]}</strong>
                  {road.words[status]}
                </span>
              ),
            )}
          </div>

          {road.earlier_grades.length > 0 && (
            <section className="card">
              <h2>以前各年级</h2>
              <ul className="road-earlier">
                {road.earlier_grades.map((grade) => (
                  <li key={grade.grade}>
                    {grade.grade_label}：{grade.kps} 个知识点，练过{" "}
                    {grade.practised} 个
                    {grade.solid > 0 && `，稳 ${grade.solid} 个`}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <div className="road-chapters">
            {road.chapters.map((chapter) => (
              <section className="card road-chapter" key={chapter.key}>
                <h2>
                  {chapter.label}
                  <span className="muted small"> · {chapter.state_word}</span>
                </h2>
                <ul className="road">
                  {chapter.points.map((point) => (
                    <RoadRow
                      key={point.id}
                      point={point}
                      disabled={starting}
                      onPractise={() => void practise(point.id)}
                    />
                  ))}
                </ul>
              </section>
            ))}
          </div>

          {changes.length > 0 && (
            <section className="card">
              <h2>档位变化</h2>
              <p className="muted small">
                每一次升档、降档都在这里，带着是谁定的、为什么。练完时按这次的表现定档位；
                练习里下一道题的档位教练可以调一调。一个知识点退档时，它要先会、上一次又没做出来的知识点会跟着退一档。
              </p>
              <ul className="tier-log">
                {changes.map((row) => (
                  <li key={row.id}>
                    <span className="muted small">
                      {moment(row.created_at)} · {row.by_word}定的
                    </span>
                    <div>
                      {tagged && (
                        <span className="badge">{row.subject_name}</span>
                      )}{" "}
                      <strong>{row.kp_name}</strong>
                      {row.from_tier === row.to_tier
                        ? row.in_session
                          ? `练习里，下一题留在第 ${row.to_tier} 档`
                          : `练完，留在第 ${row.to_tier} 档`
                        : row.in_session
                          ? `练习里，下一题从第 ${row.from_tier} 档调到第 ${row.to_tier} 档`
                          : `练完，从第 ${row.from_tier} 档到第 ${row.to_tier} 档`}
                      <span className="muted">：{row.reason}</span>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
      {!road && !error && <p className="muted">正在读成长路线……</p>}
    </>
  );
}

function RoadRow({
  point,
  disabled,
  onPractise,
}: {
  point: RoadPoint;
  disabled: boolean;
  onPractise: () => void;
}) {
  // 还没讲的不催着练；别的都能直接开始。
  const canStart = point.status !== "untaught";
  const detail = [
    point.tier !== null ? `现在练第 ${point.tier} 档` : "",
    point.attempts > 0
      ? `练过 ${point.attempts} 次，做对 ${point.correct} 次`
      : "",
    point.mistakes > 0 ? `错题本里有 ${point.mistakes} 道在复习` : "",
    point.level,
  ].filter(Boolean);
  return (
    <li className="road-row">
      <span className={`road-dot ${point.status}`} aria-hidden />
      <div className="kp-text">
        <span className="kp-name">{point.name}</span>
        <span className="muted small">
          {point.status_word}
          {detail.length > 0 && ` · ${detail.join(" · ")}`}
        </span>
      </div>
      {canStart ? (
        <button
          type="button"
          className={
            point.status === "weak" || point.status === "gap"
              ? "button primary"
              : "button"
          }
          disabled={disabled}
          onClick={onPractise}
        >
          练这个
        </button>
      ) : (
        <span className="muted small">还没学到</span>
      )}
    </li>
  );
}
