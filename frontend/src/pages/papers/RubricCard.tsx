// 作者: Niles Yang，商用必究
import { useState } from "react";
import { api, describeError } from "../../api";
import RichText from "../../components/RichText";
import type { PaperItemView } from "../../types";

function scoreWord(score: number): string {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

/** 按采分点批过的主观题（作文、阅读、简答）：每一条采分点拿到没有、先改哪一处。
 *  改一稿再交（升格）：再按采分点批一遍，两稿都留着，分取高的那次。 */
export default function RubricCard({
  item,
  paperId,
  onDone,
}: {
  item: PaperItemView;
  paperId: number;
  // 交了一稿以后：把卷子重新取一遍。
  onDone: () => Promise<void>;
}) {
  const rubric = item.rubric ?? null;
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  if (!rubric) return null;
  // 拍来的卷子、老师给过分：卷面上的分是学校卷面上的分数，改一稿也不动它。
  const taught = rubric.score_source === "teacher";
  // 还没拿到满分的，才请他改一稿；满分了就不用再交。
  const canLift =
    item.mark !== "correct" && rubric.score_got < rubric.score_full;
  const raised =
    rubric.best !== undefined && rubric.best > rubric.score_got
      ? rubric.best
      : null;

  async function revise() {
    const draft = text.trim();
    if (!draft) return;
    setBusy(true);
    setError("");
    setNote("");
    try {
      const answer = await api.papers.revise(paperId, item.id, draft);
      if (!answer.ok)
        setError(answer.reason ?? "这一稿没能批出来，原来那份没动");
      else {
        setText("");
        setNote(`这一稿得了 ${scoreWord(answer.score_got ?? 0)} 分。`);
      }
      await onDone();
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rubric">
      <div>
        <span className="muted small">按采分点批</span>
        <strong>
          {" "}
          {scoreWord(rubric.score_got)} / {scoreWord(rubric.score_full)} 分
        </strong>
        {rubric.full_assumed && (
          <span className="muted small">（卷面上没印满分，按 10 分算）</span>
        )}
        {raised !== null && (
          <span className="muted small">
            {" "}
            {taught
              ? `（几稿里最高的是 ${scoreWord(raised)} 分）`
              : `（卷面记的是几稿里最高的 ${scoreWord(raised)} 分）`}
          </span>
        )}
      </div>
      {taught && (
        <p className="muted small">
          卷面上的分是老师给的，照老师的记；这里只说分丢在哪、先改哪一处。
        </p>
      )}
      <p className="muted small">
        每条采分点值几分是批改员分的，总分是把拿到的那几条加起来。
      </p>
      <ol className="steps-check">
        {rubric.points.map((point, at) => (
          <li key={at} className={point.got ? "ok" : "bad"}>
            <span className="mark" aria-hidden>
              {point.got ? "✓" : "✗"}
            </span>
            <div>
              <RichText text={point.point} />
              {point.value ? (
                <span className="muted small">
                  {" "}
                  （{scoreWord(point.value)} 分）
                </span>
              ) : null}
              {point.note && <RichText text={point.note} />}
            </div>
          </li>
        ))}
      </ol>
      {rubric.advice && (
        <p>
          <span className="muted small">先改哪一处：</span>
          <RichText text={rubric.advice} />
        </p>
      )}
      {rubric.drafts.length > 1 && (
        <details>
          <summary>改过 {rubric.drafts.length - 1} 稿</summary>
          {rubric.drafts.map((draft, at) => (
            <div key={at}>
              <strong>
                第 {at + 1} 稿 · {scoreWord(draft.score_got)} 分
              </strong>
              <RichText text={draft.text} />
              {draft.advice && (
                <p>
                  <span className="muted small">当时说先改：</span>
                  {draft.advice}
                </p>
              )}
            </div>
          ))}
        </details>
      )}
      {canLift && (
        <>
          <p className="muted small">
            {taught
              ? "照着缺的改一稿，整篇重新交：再按采分点批一遍，两稿都留着。老师给过的分不动，每一稿得了几分单独记着。"
              : "照着缺的改一稿，整篇重新交：再按采分点批一遍，两稿都留着，分取高的那次。"}
          </p>
          <textarea
            rows={5}
            value={text}
            placeholder="把改过的整篇作答贴进来"
            onChange={(event) => setText(event.target.value)}
          />
          <div className="row wrap">
            <button
              type="button"
              className="button primary"
              disabled={busy || !text.trim()}
              onClick={() => void revise()}
            >
              {busy ? "正在批这一稿…" : "交这一稿"}
            </button>
            {note && <span className="muted small">{note}</span>}
          </div>
        </>
      )}
      {error && <p className="banner danger">{error}</p>}
    </div>
  );
}
