// 作者: Niles Yang，商用必究
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, describeError } from "../../api";
import { useStudent } from "../../student";
import type { NextStep } from "../../types";

const WORDS: Record<NextStep["kind"], string> = {
  first: "先补",
  practise: "练熟",
  later: "接着学",
};

/** 从这个知识点往下走：先补不稳的先修，把刚问过的知识点练熟，接着学。
 *  前两种点一下就开练（和“今日”“知识地图”里的“练这个”一样）；接着学的先到知识地图上看一眼是什么。
 *  去处由后端按知识库和他的记录排好，这里只管点过去。 */
export default function NextSteps({
  steps,
  studentId,
  subject,
  title,
}: {
  steps: NextStep[] | null;
  studentId: number;
  /** 这个知识点是哪一科的：去知识地图时带上，地图好切到那一科。 */
  subject: string;
  title: string;
}) {
  const navigate = useNavigate();
  const { subject: shown, chooseSubject } = useStudent();
  const [starting, setStarting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (!steps || steps.length === 0) return null;

  // 这个知识点不在左侧栏现在这一科：先把左侧栏换过去，练完、看完回别的页，看到的才是它的那一科。
  function goThere() {
    if (shown !== subject) chooseSubject(subject);
  }

  async function practise(step: NextStep) {
    setStarting(step.kp_id);
    setError(null);
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        kp_id: step.kp_id,
      });
      goThere();
      navigate(`/practice/${view.session.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setStarting(null);
    }
  }

  return (
    <div className="next-steps">
      <h3>{title}</h3>
      <ul className="kp-list">
        {steps.map((step) => (
          <li key={step.kp_id} className="kp-row">
            <div className="kp-text">
              <span>
                <span className="badge muted">{WORDS[step.kind]}</span>{" "}
                <span className="kp-name">{step.name}</span>
              </span>
              <span className="muted small">{step.why}</span>
            </div>
            <div className="kp-actions">
              {step.to === "practice" ? (
                <button
                  type="button"
                  className="button"
                  disabled={starting !== null}
                  onClick={() => void practise(step)}
                >
                  {starting === step.kp_id ? "正在开始……" : "练这个"}
                </button>
              ) : (
                <button
                  type="button"
                  className="button"
                  onClick={() => {
                    goThere();
                    navigate(`/map?kp=${step.kp_id}`);
                  }}
                >
                  看看它是什么
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
      {error && <p className="banner danger">{error}</p>}
    </div>
  );
}
