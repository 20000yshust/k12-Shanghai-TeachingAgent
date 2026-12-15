// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../../api";
import RichText from "../../components/RichText";
import TalkLog from "../../components/TalkLog";
import { moment } from "../../labels";
import type {
  PaperItemState,
  PaperReview as Review,
  PaperView,
} from "../../types";

const STATE_WORDS: Record<PaperItemState, string> = {
  pending: "还没讲",
  current: "正在讲",
  explained: "讲完了",
  skipped: "跳过了",
  left: "讲了一半",
};

const STATE_CLASS: Record<PaperItemState, string> = {
  pending: "badge muted",
  current: "badge primary",
  explained: "badge ok",
  skipped: "badge muted",
  left: "badge warn",
};

/** 一份卷子的讲评：还要讲哪几道、从哪里开始讲、讲过的每道题上说了什么。 */
export default function PaperReview({ view }: { view: PaperView }) {
  const navigate = useNavigate();
  const [review, setReview] = useState<Review | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const paperId = view.paper.id;
  const coach = view.student.coach_name;

  useEffect(() => {
    let cancelled = false;
    api.papers
      .review(paperId)
      .then((next) => {
        if (!cancelled) setReview(next);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [paperId]);

  async function begin() {
    setStarting(true);
    try {
      const next = await api.sessions.start({
        student_id: view.paper.student_id,
        paper_id: paperId,
      });
      navigate(`/practice/${next.session.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setStarting(false);
    }
  }

  if (error) return <p className="banner danger">{error}</p>;
  if (!review) return null;
  const past = review.sessions.slice().reverse();
  const todo = review.todo.map((row) => `第 ${row.number} 题`).join("、");

  return (
    <section className="card">
      <div className="row between wrap">
        <div>
          <h2>讲评</h2>
          <p className="muted small">
            {review.todo.length > 0
              ? `还有 ${review.todo.length} 道题没拿到分、还没讲过：${todo}。一道一道讲：先说说你当时怎么想的，再听${coach}讲。`
              : past.length > 0
                ? "没拿到分的题都讲过了。错题本里会按天安排重做。"
                : "这份卷子上没有要讲的题。"}
          </p>
        </div>
        {review.active !== null ? (
          <Link className="button primary" to={`/practice/${review.active}`}>
            接着讲
          </Link>
        ) : (
          review.todo.length > 0 && (
            <button
              type="button"
              className="button primary"
              disabled={starting}
              onClick={() => void begin()}
            >
              {past.length > 0 ? "接着讲" : "开始讲评"}
            </button>
          )
        )}
      </div>

      {past.map((session, at) => (
        <div className="review-session" key={session.id}>
          <h3>
            第 {past.length - at} 次讲评 · {moment(session.started_at)}
            {session.status !== "ended" && "（还没结束）"}
          </h3>
          {session.notes.length > 0 && (
            <ul className="review-notes">
              {session.notes.map((turn) => (
                <li key={turn.seq}>{turn.text}</li>
              ))}
            </ul>
          )}
          {session.items.length === 0 && (
            <p className="muted small">这一次还没讲到题。</p>
          )}
          {session.items.map((item) => (
            <details className="paper-item" key={item.paper_item_id}>
              <summary>
                <span className="row wrap">
                  <strong>第 {item.number} 题</strong>
                  <span className={STATE_CLASS[item.state]}>
                    {STATE_WORDS[item.state]}
                  </span>
                  {item.variant && (
                    <span className="muted">
                      做了一道变式题
                      {item.variant.passed === null
                        ? ""
                        : item.variant.passed
                          ? "，做对了"
                          : "，还没做对"}
                    </span>
                  )}
                </span>
              </summary>
              {/* 先说这道题上讲的话，再说后来做的变式题：按先后来。 */}
              <TalkLog turns={item.turns} coachName={coach} />
              {item.variant && (
                <div className="variant-block">
                  <span className="muted small">
                    变式题：做对了，这道错题排着的第一次复习就算过。
                  </span>
                  <RichText text={item.variant.stem} />
                  {item.variant.figure_note && (
                    <p className="muted small">
                      图里有什么：
                      <RichText text={item.variant.figure_note} />
                    </p>
                  )}
                  {item.variant.grading &&
                    item.variant.grading.steps.length > 0 && (
                      <ol className="steps-check">
                        {item.variant.grading.steps.map((step) => (
                          <li
                            key={step.index}
                            className={step.correct ? "ok" : "bad"}
                          >
                            <span className="mark" aria-hidden>
                              {step.correct ? "✓" : "✗"}
                            </span>
                            <div>
                              <RichText text={step.text} />
                              {step.issue && <RichText text={step.issue} />}
                            </div>
                          </li>
                        ))}
                      </ol>
                    )}
                  <TalkLog turns={item.variant.turns} coachName={coach} />
                </div>
              )}
            </details>
          ))}
        </div>
      ))}
    </section>
  );
}
