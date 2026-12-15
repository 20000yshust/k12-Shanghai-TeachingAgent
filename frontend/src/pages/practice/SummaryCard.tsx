// 作者: Niles Yang，商用必究
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../../api";
import RichText from "../../components/RichText";
import { END_REASONS, tierLabel } from "../../labels";
import NextSteps from "./NextSteps";
import type { SessionView as View, Tier } from "../../types";

const FACES: [number, string, string][] = [
  [1, "😠", "很糟糕"],
  [2, "🙁", "不太好"],
  [3, "😐", "还行"],
  [4, "🙂", "挺好"],
  [5, "🤩", "太棒了"],
];

export default function SummaryCard({
  view,
  tiers,
  names,
  helping,
  reviewing,
  diagnosing,
  onPaper,
  exploring,
  startedAt,
}: {
  view: View;
  tiers: Tier[];
  names: Record<string, string>;
  // 解题辅导的小结：说法和统计的项和练习不一样。
  helping: boolean;
  // 错题复习的小结：说过关了几道。
  reviewing: boolean;
  // 补漏诊断的小结：说稳、不稳、不会各几个。
  diagnosing: boolean;
  // 试卷讲评的小结：说讲了几道、跳过几道、变式题做得怎么样。
  onPaper: boolean;
  // 课外探索的小结：说聊了几分钟、记下了几条兴趣，不说“做了几道题”。
  exploring: boolean;
  startedAt: string;
}) {
  const { session, student } = view;
  const summary = session.summary;
  const again = onPaper ? (
    <Link
      className="button primary"
      to={`/papers/${session.paper?.paper_id ?? ""}`}
    >
      回到卷子
    </Link>
  ) : diagnosing ? (
    <Link className="button primary" to="/today">
      回今日
    </Link>
  ) : reviewing ? (
    <Link className="button primary" to="/mistakes">
      回错题本
    </Link>
  ) : helping ? (
    <Link className="button primary" to="/tutor/new">
      再问一道题
    </Link>
  ) : exploring ? (
    <Link className="button primary" to="/coach?tab=explore">
      再探索一个问题
    </Link>
  ) : (
    <Link className="button primary" to="/today">
      再去练别的
    </Link>
  );
  // 解题辅导里没独立做出来的题会进错题本，过几天换个样子再练。
  const mistakes = summary?.stats.mistakes ?? 0;
  // 错题复习：交了几道，过关、没过关各几道。
  const reviews = summary?.stats.reviews;
  // 补漏诊断：稳、不稳、不会各几个知识点。
  const tested = summary?.stats.diagnosis;
  // 试卷讲评：讲了几道、跳过几道。
  const paper = summary?.stats.paper;
  // 课外探索：记下几条兴趣、给过几篇材料、看过几篇。
  const explore = summary?.stats.explore;
  // 混合盲测：收尾的话按盲测说，不说“今天的练习”。
  const mixing = session.mode === "mix";
  const feedback = {
    coachName: student.coach_name,
    sessionId: session.id,
    rated: session.feedback_rating !== null,
    again,
  };

  if (exploring) {
    return (
      <section className="card summary">
        <p className="muted small">
          {startedAt}开始 · {END_REASONS[session.end_reason] ?? ""}
        </p>
        <h2>这次探索</h2>
        {session.explore && (
          <div className="labeled">
            <span>想弄明白</span>
            <RichText text={session.explore.question} />
          </div>
        )}
        {summary && explore ? (
          <>
            <div className="row wrap stats">
              <span className="stat">
                聊了{" "}
                <strong>
                  {Math.max(1, Math.round(session.elapsed_seconds / 60))}
                </strong>{" "}
                分钟
              </span>
              <span className="stat">
                记下 <strong>{explore.interests}</strong> 条兴趣
              </span>
              {explore.opened > 0 && (
                <span className="stat">
                  看了 <strong>{explore.opened}</strong> 篇材料
                </span>
              )}
            </div>
            {explore.summary && (
              <div className="labeled">
                <span>聊了</span>
                <RichText text={explore.summary} />
              </div>
            )}
            <p className="muted small">
              兴趣记在“成长”页的“教练对我的了解”里，以后挑课外材料会用到。档位和掌握度没有变。
            </p>
          </>
        ) : (
          <p className="muted">这次没有写成小结。</p>
        )}
        <Feedback title="这次聊得怎么样？" {...feedback} />
      </section>
    );
  }

  return (
    <section className="card summary">
      <p className="muted small">
        {startedAt}开始 · {END_REASONS[session.end_reason] ?? ""}
      </p>
      <h2>
        {mixing
          ? "这次盲测"
          : diagnosing
            ? "这次诊断"
            : reviewing
              ? "这次复习"
              : onPaper
                ? "这次讲评"
                : helping
                  ? "这次辅导"
                  : "今天的练习"}
      </h2>
      {diagnosing && summary?.report && (
        <p>
          <Link className="button" to={`/reports/${summary.report}`}>
            看补漏诊断报告
          </Link>
        </p>
      )}
      {summary ? (
        <>
          <div className="row wrap stats">
            {/* 讲评只说讲了几道：卷子上的题不算“做了几道题”，做了变式题才另算。 */}
            {!onPaper && (
              <>
                <span className="stat">
                  <strong>{summary.stats.items}</strong>
                  {diagnosing ? "个知识点" : reviewing ? "道复习题" : "道题"}
                </span>
                <span className="stat">
                  <strong>{summary.stats.solved}</strong>
                  {diagnosing ? "个自己做对了" : "道做对"}
                </span>
              </>
            )}
            {diagnosing ? (
              <span className="stat">
                {tested ? (
                  <>
                    稳 <strong>{tested.mastered}</strong>，不稳{" "}
                    <strong>{tested.shaky}</strong>，不会{" "}
                    <strong>{tested.missing}</strong>
                  </>
                ) : (
                  <>
                    <strong>还没</strong>测
                  </>
                )}
              </span>
            ) : reviewing ? (
              <span className="stat">
                {reviews ? (
                  <>
                    <strong>{reviews.passed}</strong>道过关
                    {reviews.failed > 0 && (
                      <>
                        ，<strong>{reviews.failed}</strong>道过几天再来
                      </>
                    )}
                  </>
                ) : (
                  <>
                    <strong>还没</strong>交
                  </>
                )}
              </span>
            ) : onPaper ? (
              <span className="stat">
                {paper ? (
                  <>
                    <strong>{paper.explained}</strong>道讲了
                    {paper.skipped > 0 && (
                      <>
                        ，<strong>{paper.skipped}</strong>道跳过
                      </>
                    )}
                    {paper.left > 0 && (
                      <>
                        ，<strong>{paper.left}</strong>道下次接着讲
                      </>
                    )}
                    {/* 做对的、没做对的各说各的；是 0 的那半句不说。 */}
                    {reviews && reviews.passed > 0 && (
                      <>
                        ，变式题 <strong>{reviews.passed}</strong> 道做对
                      </>
                    )}
                    {reviews && reviews.failed > 0 && (
                      <>
                        ，变式题 <strong>{reviews.failed}</strong> 道过几天再来
                      </>
                    )}
                  </>
                ) : (
                  <>
                    <strong>还没</strong>讲
                  </>
                )}
              </span>
            ) : helping ? (
              <>
                <span className="stat">
                  {mistakes > 0 ? (
                    <>
                      <Link to="/mistakes">
                        <strong>{mistakes}</strong>道进了错题本
                      </Link>
                    </>
                  ) : (
                    <>
                      <strong>都</strong>自己做出来了
                    </>
                  )}
                </span>
                {/* 趁热做过的类似的题：做过几道、自己做出来几道。 */}
                {reviews && reviews.passed + reviews.failed > 0 && (
                  <span className="stat">
                    类似的题做过{" "}
                    <strong>{reviews.passed + reviews.failed}</strong> 道，
                    自己做出来 <strong>{reviews.passed}</strong> 道
                  </span>
                )}
              </>
            ) : (
              <span className="stat">
                {summary.stats.top_tier > 0 ? (
                  <>
                    做到
                    <strong>{tierLabel(tiers, summary.stats.top_tier)}</strong>
                  </>
                ) : (
                  <>
                    <strong>还没</strong>独立做对
                  </>
                )}
              </span>
            )}
          </div>
          <div className="labeled">
            <span>
              {diagnosing
                ? "测了"
                : onPaper
                  ? "讲了"
                  : helping
                    ? "问了"
                    : reviewing
                      ? "复习了"
                      : "练了"}
            </span>
            <div>{summary.what_practised.join("、")}</div>
          </div>
          {summary.moves.length > 0 && (
            <div className="labeled">
              <span>档位变了</span>
              <ul>
                {summary.moves.map((move) => (
                  <li key={move.kp_id}>
                    {names[move.kp_id] ?? move.kp_id}：
                    {tierLabel(tiers, move.from)} → {tierLabel(tiers, move.to)}
                    {move.reason && (
                      <span className="muted small"> {move.reason}</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {summary.student_mood && (
            <div className="labeled">
              <span>状态</span>
              <RichText text={summary.student_mood} />
            </div>
          )}
          {summary.next_suggestion && (
            <div className="labeled">
              <span>下次</span>
              <RichText text={summary.next_suggestion} />
            </div>
          )}
        </>
      ) : (
        <p className="muted">这次没有写成小结。</p>
      )}

      {/* 解题辅导和练习：从这次练的知识点往下走（先补、练熟、接着学）。
          复习、诊断、讲评各有各的去处，没有这一块。 */}
      <NextSteps
        steps={session.next}
        studentId={session.student_id}
        subject={session.subject}
        title={helping ? "从这道题往下走" : "接下来可以练"}
      />

      <Feedback
        title={
          diagnosing
            ? "这次诊断怎么样？"
            : reviewing
              ? "这次复习怎么样？"
              : onPaper
                ? "这次讲评怎么样？"
                : helping
                  ? "这次辅导怎么样？"
                  : "今天练得怎么样？"
        }
        {...feedback}
      />
    </section>
  );
}

/** 练完的一句评价：五个脸选一个，想说什么可以写。交过一次就一直谢着。 */
function Feedback({
  title,
  coachName,
  sessionId,
  rated,
  again,
}: {
  title: string;
  coachName: string;
  sessionId: number;
  /** 这次练习已经交过评价了。 */
  rated: boolean;
  again: ReactNode;
}) {
  const [rating, setRating] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const [saved, setSaved] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const thanked = saved || rated;

  async function send() {
    if (rating === null) return;
    setSending(true);
    setError(null);
    try {
      await api.sessions.feedback(sessionId, { rating, note: note.trim() });
      setSaved(true);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="feedback">
      <h3>{title}</h3>
      {thanked ? (
        <div className="row between wrap">
          <p className="muted">谢谢你说实话。{coachName}记下了。</p>
          {again}
        </div>
      ) : (
        <div className="stack compact">
          <div className="row wrap">
            {FACES.map(([value, face, word]) => (
              <button
                key={value}
                type="button"
                title={word}
                aria-label={word}
                className={rating === value ? "face selected" : "face"}
                onClick={() => setRating(value)}
              >
                {face}
              </button>
            ))}
          </div>
          <textarea
            rows={2}
            value={note}
            placeholder="有什么想说的（可以不写）"
            onChange={(event) => setNote(event.target.value)}
          />
          {error && <p className="banner danger">{error}</p>}
          <div className="row wrap">
            <button
              type="button"
              className="button primary"
              disabled={rating === null || sending}
              onClick={() => void send()}
            >
              交评价
            </button>
            {again}
          </div>
        </div>
      )}
    </div>
  );
}
