// 作者: Niles Yang，商用必究
import { useState } from "react";
import MathTextarea from "../../components/MathTextarea";
import type { PaperItemView, PaperView } from "../../types";

/** 改一道题的参考解答要交上来的内容。 */
export interface SolutionInput {
  solution_steps: string[];
  final_answer: string;
  key_idea: string;
}

/** 入库以后改一道题的参考解答。讲评和出变式题都以它为准，录卷子时核对漏了的在这里改。 */
export default function SolutionEditor({
  item,
  onSave,
}: {
  item: PaperItemView;
  onSave: (input: SolutionInput) => Promise<PaperView | null>;
}) {
  const [open, setOpen] = useState(false);
  const [steps, setSteps] = useState(item.solution_steps.join("\n"));
  const [answer, setAnswer] = useState(item.final_answer);
  const [idea, setIdea] = useState(item.key_idea);
  const [saving, setSaving] = useState(false);

  function close() {
    setOpen(false);
    setSteps(item.solution_steps.join("\n"));
    setAnswer(item.final_answer);
    setIdea(item.key_idea);
  }

  async function save() {
    setSaving(true);
    try {
      // 没存上的时候，原因已经写在页面顶上了（见 usePaper.run）。
      if (
        await onSave({
          solution_steps: steps.split("\n"),
          final_answer: answer,
          key_idea: idea,
        })
      ) {
        close();
      }
    } finally {
      setSaving(false);
    }
  }

  if (!open) {
    return (
      <p>
        <button
          type="button"
          className="button ghost"
          onClick={() => setOpen(true)}
        >
          参考解答不对？改一改
        </button>
      </p>
    );
  }
  return (
    <div className="stack compact">
      <label className="field">
        <span>参考解答，一步写一行</span>
        <MathTextarea rows={6} value={steps} onChange={setSteps} />
      </label>
      <label className="field">
        <span>最终答案</span>
        <input
          value={answer}
          maxLength={400}
          onChange={(event) => setAnswer(event.target.value)}
        />
      </label>
      <label className="field">
        <span>关键思路（可以不写）</span>
        <input
          value={idea}
          maxLength={300}
          onChange={(event) => setIdea(event.target.value)}
        />
      </label>
      <p className="muted small">
        讲评和出变式题以后按这里的参考解答来。卷面上这道题的对错不变，那是老师批的。
      </p>
      <div className="row wrap">
        <button
          type="button"
          className="button primary"
          disabled={saving || steps.trim() === ""}
          onClick={() => void save()}
        >
          保存
        </button>
        <button type="button" className="button ghost" onClick={close}>
          不改了
        </button>
      </div>
    </div>
  );
}
