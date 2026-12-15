// 作者: Niles Yang，商用必究
import RichText from "./RichText";
import type { Turn } from "../types";

/** 对话记录里的一句话：系统的提示和参考解答、学生的话、教练的话。 */
export function TurnView({
  turn,
  coachName,
}: {
  turn: Turn;
  coachName: string;
}) {
  if (turn.speaker === "system") {
    if (turn.kind === "solution") {
      return (
        <div className="solution-card">
          <strong>参考解答</strong>
          <RichText text={turn.text} />
        </div>
      );
    }
    return (
      <p className={turn.kind === "grading" ? "grading-line" : "note-line"}>
        <RichText text={turn.text} />
      </p>
    );
  }
  if (turn.speaker === "student") {
    return (
      <div className="bubble student">
        <RichText text={turn.text} />
      </div>
    );
  }
  return (
    <div className="row talk-row">
      <span className="bubble-avatar" aria-hidden>
        🧭
      </span>
      <div className="bubble coach">
        {turn.kind === "hint" && <span className="badge warn">提示</span>}
        <span className="muted small">{coachName}</span>
        <RichText text={turn.text} />
      </div>
    </div>
  );
}

/** 一段对话原样列出来：讲评页回看用，不定高，也不自动滚到最下面。 */
export default function TalkLog({
  turns,
  coachName,
}: {
  turns: Turn[];
  coachName: string;
}) {
  if (turns.length === 0)
    return <p className="muted small">这道题上没说过话。</p>;
  return (
    <div className="transcript static">
      {turns.map((turn) => (
        <TurnView key={turn.seq} turn={turn} coachName={coachName} />
      ))}
    </div>
  );
}
