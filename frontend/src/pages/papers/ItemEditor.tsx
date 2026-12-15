// 作者: Niles Yang，商用必究
import RichText from "../../components/RichText";
import MathTextarea from "../../components/MathTextarea";
import type { EditableItem, Mark, Tier } from "../../types";
import CropThumb from "./CropThumb";
import { useStickyThumbCap } from "./geometry";

export interface KpOption {
  id: string;
  name: string;
  grade: number;
  gradeName: string;
}

const MARKS: { value: Mark; label: string }[] = [
  { value: "correct", label: "做对" },
  { value: "wrong", label: "做错" },
  { value: "partial", label: "部分对" },
  { value: "blank", label: "没做" },
  { value: "none", label: "没判" },
];

const SOURCE: Record<EditableItem["mark_source"], string> = {
  teacher: "按卷面上老师的记号",
  system: "批改员按文字判的",
  code: "系统直接比出来的",
  none: "",
};

function shown(score: number): string {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

const KINDS = [
  { value: "choice", label: "选择题" },
  { value: "fill", label: "填空题" },
  { value: "solve", label: "解答题" },
];

/** 核对用的那一道题：卷面上裁下来的样子，加上读出来的每个字段，都能改。 */
export default function ItemEditor({
  item,
  index,
  total,
  pageUrl,
  box,
  kps,
  tiers,
  update,
  remove,
  nudge,
  step,
}: {
  item: EditableItem;
  index: number;
  total: number;
  pageUrl: string;
  box: number[] | null;
  kps: KpOption[];
  tiers: Tier[];
  update: (patch: Partial<EditableItem>) => void;
  remove: () => void;
  nudge: (edge: "top" | "bottom", direction: 1 | -1) => void;
  step: (direction: 1 | -1) => void;
}) {
  const grades = [...new Set(kps.map((option) => option.grade))];
  // 缩略图停在顶上，不能高到把下面的字段盖没。
  const thumbCap = useStickyThumbCap();

  function addKp(id: string) {
    if (!id || item.kp_ids.includes(id) || item.kp_ids.length >= 3) return;
    update({
      kp_ids: [...item.kp_ids, id],
      kp_names: [
        ...item.kp_names,
        kps.find((option) => option.id === id)?.name ?? id,
      ],
    });
  }

  return (
    <div className="item-grid">
      <div className="item-side">
        <CropThumb
          url={pageUrl}
          box={box}
          label={`第 ${item.number} 题在卷面上`}
          maxHeight={thumbCap}
        />
        <div className="row wrap nudge-row">
          <span className="muted small">调框：</span>
          <button
            type="button"
            className="button ghost"
            onClick={() => nudge("top", -1)}
          >
            上沿 ↑
          </button>
          <button
            type="button"
            className="button ghost"
            onClick={() => nudge("top", 1)}
          >
            上沿 ↓
          </button>
          <button
            type="button"
            className="button ghost"
            onClick={() => nudge("bottom", -1)}
          >
            下沿 ↑
          </button>
          <button
            type="button"
            className="button ghost"
            onClick={() => nudge("bottom", 1)}
          >
            下沿 ↓
          </button>
          <span className="muted small">
            一次挪一行。缩略图里应该正好是这道题：不是的话，调到是为止。
          </span>
        </div>
      </div>

      <div className="item-fields stack compact">
        <div className="row wrap">
          <label className="field inline number">
            <span>题号</span>
            <input
              value={item.number}
              maxLength={20}
              onChange={(event) => update({ number: event.target.value })}
            />
          </label>
          <label className="field inline">
            <span>题型</span>
            <select
              value={item.kind}
              onChange={(event) =>
                update({
                  kind: event.target.value as EditableItem["kind"],
                })
              }
            >
              {KINDS.map((kind) => (
                <option key={kind.value} value={kind.value}>
                  {kind.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field inline">
            <span>难度档</span>
            <select
              value={item.tier}
              onChange={(event) => update({ tier: Number(event.target.value) })}
            >
              {tiers.map((tier) => (
                <option key={tier.id} value={tier.id}>
                  第 {tier.id} 档 · {tier.name}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div
          className={
            item.must_check && !item.mark_checked
              ? "mark-box check"
              : "mark-box"
          }
        >
          <div className="row between wrap">
            <strong>
              {item.must_check && !item.mark_checked
                ? "老师批改过的题：请你定对错"
                : "这道题的对错"}
            </strong>
            <span className="muted small">
              {[
                // 答案不唯一的题是按采分点批出来的对错，不是按对错判的。
                item.mark_source === "system" && item.grading?.rubric
                  ? "批改员按采分点批的"
                  : SOURCE[item.mark_source],
                item.mark_word === "没能判断"
                  ? ""
                  : `系统建议：${item.mark_word}`,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </div>
          <div className="segmented">
            {MARKS.map((mark) => (
              <button
                key={mark.value}
                type="button"
                className={item.mark === mark.value ? "selected" : ""}
                onClick={() =>
                  update({
                    mark: mark.value,
                    // 亲自选过对错，就算核对过了。
                    mark_checked: item.must_check ? true : item.mark_checked,
                  })
                }
              >
                {mark.label}
              </button>
            ))}
          </div>
          {item.must_check && (
            <label className="checkbox">
              <input
                type="checkbox"
                checked={Boolean(item.mark_checked)}
                onChange={(event) =>
                  update({ mark_checked: event.target.checked })
                }
              />
              对过了，卷面上就是这样
            </label>
          )}
          {item.mark_note && <p className="note-line">{item.mark_note}</p>}
          {item.grading?.rubric && (
            <p className="note-line">
              按采分点：拿到 {shown(item.grading.rubric.score_got)} /{" "}
              {shown(item.grading.rubric.score_full)} 分
              {item.grading.rubric.full_assumed &&
                "（卷面上没印满分，按 10 分算）"}
              {item.grading.rubric.advice &&
                `。先改哪一处：${item.grading.rubric.advice}`}
              {item.mark_source === "teacher" &&
                "。卷面上的分照老师给的记，采分点只是说分丢在哪。"}
            </p>
          )}
          {item.error_name && (
            <p className="muted small">
              批改员说的：错因是{item.error_name}
              {item.first_error_step
                ? `，第 ${item.first_error_step} 步先出错`
                : ""}
            </p>
          )}
        </div>

        <label className="field">
          <span>题目</span>
          <MathTextarea
            rows={4}
            value={item.stem}
            placeholder="题干原文。公式直接打就行，比如 x^2、1/2、sqrt(2)"
            onChange={(stem) => update({ stem })}
          />
        </label>
        {item.kind === "choice" && (
          <label className="field">
            <span>选项（一行一个，不写 A. B.）</span>
            <textarea
              rows={Math.max(2, item.options.length)}
              value={item.options.join("\n")}
              onChange={(event) =>
                update({
                  options: event.target.value
                    .split("\n")
                    .filter((line) => line.trim()),
                })
              }
            />
          </label>
        )}
        <label className="field">
          <span>题目配图里有什么（有配图才填）</span>
          <input
            value={item.figure_note}
            onChange={(event) => update({ figure_note: event.target.value })}
          />
        </label>
        <label className="field">
          <span>孩子在卷面上写的</span>
          <textarea
            rows={3}
            value={item.student_answer}
            placeholder="没写就是空的"
            onChange={(event) => update({ student_answer: event.target.value })}
          />
        </label>

        <div className="row wrap">
          <label className="field inline">
            <span>满分</span>
            <input
              type="number"
              min={0}
              step={0.5}
              value={item.score_full ?? ""}
              placeholder="可不填"
              onChange={(event) =>
                update({
                  score_full: event.target.value
                    ? Number(event.target.value)
                    : null,
                })
              }
            />
          </label>
          <label className="field inline">
            <span>得分</span>
            <input
              type="number"
              min={0}
              step={0.5}
              value={item.score_got ?? ""}
              placeholder="可不填"
              onChange={(event) =>
                update({
                  score_got: event.target.value
                    ? Number(event.target.value)
                    : null,
                })
              }
            />
          </label>
          <label className="field inline grow">
            <span>老师留的记号</span>
            <input
              value={item.teacher_mark}
              placeholder="卷面上没有就空着"
              onChange={(event) => update({ teacher_mark: event.target.value })}
            />
          </label>
        </div>

        <div className="field">
          <span>考的是哪些知识点（最多三个）</span>
          <div className="row wrap">
            {item.kp_ids.map((id, at) => (
              <button
                key={id}
                type="button"
                className="chip selected"
                onClick={() =>
                  update({
                    kp_ids: item.kp_ids.filter(
                      (_, position) => position !== at,
                    ),
                    kp_names: item.kp_names.filter(
                      (_, position) => position !== at,
                    ),
                  })
                }
                title="点一下去掉"
              >
                {item.kp_names[at] ?? id} ×
              </button>
            ))}
            {item.kp_ids.length < 3 && (
              <select value="" onChange={(event) => addKp(event.target.value)}>
                <option value="">加一个知识点</option>
                {grades.map((grade) => (
                  <optgroup
                    key={grade}
                    label={
                      kps.find((option) => option.grade === grade)?.gradeName
                    }
                  >
                    {kps
                      .filter((option) => option.grade === grade)
                      .map((option) => (
                        <option key={option.id} value={option.id}>
                          {option.name}
                        </option>
                      ))}
                  </optgroup>
                ))}
              </select>
            )}
          </div>
          {item.kp_ids.length === 0 && (
            <p className="muted small">
              没挂知识点的题不进公共题库，报告里也不算它。
            </p>
          )}
        </div>

        <details className="item-more">
          <summary>参考解答和排版效果</summary>
          <div className="stack compact">
            <label className="field">
              <span>参考解答（一行一步）</span>
              <MathTextarea
                rows={5}
                value={item.solution_steps.join("\n")}
                onChange={(steps) =>
                  update({
                    solution_steps: steps
                      .split("\n")
                      .filter((line) => line.trim()),
                  })
                }
              />
            </label>
            <div className="row wrap">
              <label className="field inline grow">
                <span>最终答案</span>
                <input
                  value={item.final_answer}
                  onChange={(event) =>
                    update({ final_answer: event.target.value })
                  }
                />
              </label>
            </div>
            <label className="field">
              <span>关键思路（一句话）</span>
              <input
                value={item.key_idea}
                onChange={(event) => update({ key_idea: event.target.value })}
              />
            </label>
            {item.stem.trim() && (
              <div className="item-preview">
                <span className="muted small">题目的样子：</span>
                <RichText
                  text={[
                    item.stem,
                    ...item.options.map(
                      (option, at) => `${"ABCDEFGH"[at]}. ${option}`,
                    ),
                  ].join("\n")}
                />
              </div>
            )}
          </div>
        </details>

        {item.unclear.length > 0 && (
          <p className="banner warn small">
            录入员说这里有看不清的地方：{item.unclear.join("；")}
          </p>
        )}
        {item.prepare_failed && (
          <p className="banner warn small">
            这道题备题时出了点问题，知识点和参考解答可能没补上，请你看一眼。
          </p>
        )}
        {item.solution_missing && (
          <p className="note-line">没有参考解答：{item.solution_missing}</p>
        )}
        {item.solution_deferred && (
          <p className="note-line">
            老师判对了，参考解答先没解：讲评用不到，录一份卷子能省近一半。你把它改成了没做对，入库前会自动补解。
          </p>
        )}

        <div className="item-nav">
          <button
            type="button"
            className="button ghost danger-text"
            onClick={remove}
          >
            这道题不算，去掉
          </button>
          <div className="row">
            <span className="muted small nowrap">
              第 {index + 1} / {total} 题
            </span>
            <button
              type="button"
              className="button"
              disabled={index === 0}
              onClick={() => step(-1)}
            >
              上一题
            </button>
            <button
              type="button"
              className="button"
              disabled={index >= total - 1}
              onClick={() => step(1)}
            >
              下一题
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
