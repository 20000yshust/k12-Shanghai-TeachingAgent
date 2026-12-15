// 作者: Niles Yang，商用必究
import { Link } from "react-router-dom";
import { tierLabel } from "../labels";
import { useStudent } from "../student";
import type { PlanEntry, Tier } from "../types";

export type BeginInput = {
  kp_id?: string;
  /** 组合题：把这几个知识点串在一道题里出。 */
  kp_ids?: string[];
  review?: boolean;
  diagnose?: boolean;
  /** 混合盲测：几节的内容混在一道题里，题目不说是哪一节的，孩子自己看条件想。 */
  mix?: boolean;
  paper_id?: number;
  /** 错题复习、补漏诊断是哪一科的。按知识点练的由知识点决定，不用带。 */
  subject?: string;
};

const BEGIN: Record<string, string> = {
  review: "开始复习",
  practice: "练这个",
  diagnose: "开始诊断",
  paper: "开始讲评",
  mix: "开始盲测",
};

/** 一张计划单：今天或这一周要做的事。做完的打了勾，能点回去看。 */
export default function PlanList({
  entries,
  tiers,
  tiersOf,
  disabled,
  onBegin,
}: {
  entries: PlanEntry[];
  /** 事情上没写学科的，照这一套叫档位。 */
  tiers: Tier[];
  /** 各科的分档：写了就照每一件事自己的学科叫。 */
  tiersOf?: (subject?: string | null) => Tier[];
  disabled: boolean;
  onBegin: (input: BeginInput) => void;
}) {
  const { current } = useStudent();
  // 这个孩子学好几科，或者计划里本来就不止一科（今日、周计划是各科一起排的）：
  // 不是这一页正看的那一科的事，前面写上是哪一科的。
  const mixed =
    (current?.subjects.length ?? 0) > 1 ||
    new Set(entries.map((entry) => entry.subject).filter(Boolean)).size > 1;
  return (
    <ol className="plan">
      {entries.map((entry, at) => (
        <PlanRow
          key={`${entry.kind}-${entry.kp_id ?? ""}-${at}`}
          entry={entry}
          tiers={tiersOf?.(entry.subject) ?? tiers}
          tagged={mixed}
          disabled={disabled}
          onBegin={onBegin}
        />
      ))}
    </ol>
  );
}

function PlanRow({
  entry,
  tiers,
  tagged,
  disabled,
  onBegin,
}: {
  entry: PlanEntry;
  tiers: Tier[];
  tagged: boolean;
  disabled: boolean;
  onBegin: (input: BeginInput) => void;
}) {
  const done = entry.done === true;
  // 这件事是哪一科的：复习、诊断要带上学科才能开对；只练一科的计划不显示。
  const own = entry.subject ? { subject: entry.subject } : {};
  const tag =
    tagged && entry.subject_name ? (
      <span className="badge">{entry.subject_name}</span>
    ) : null;
  const ids = entry.session_ids ?? [];
  const last = ids.length > 0 ? ids[ids.length - 1] : null;
  // 自己挑的、解题辅导：不是排出来的，只留一个回去看的入口。
  const planned = entry.kind !== "help" && !entry.unplanned;
  const look = last ? (
    <Link className="button ghost" to={`/practice/${last}`}>
      看看
    </Link>
  ) : null;
  if (!planned) {
    return (
      <li className="plan-row done">
        <span className="plan-check" aria-hidden>
          ✓
        </span>
        <div>
          {tag}
          <strong>{entry.title}</strong>
          <p className="muted small">{entry.reason}</p>
        </div>
        {look}
      </li>
    );
  }
  const left = entry.kind === "review" && (entry.left ?? 0) > 0;
  const pick = () =>
    onBegin(
      entry.kind === "review"
        ? { review: true, ...own }
        : entry.kind === "diagnose"
          ? { diagnose: true, ...own }
          : entry.kind === "paper"
            ? { paper_id: entry.paper_id ?? 0 }
            : entry.kind === "mix"
              ? { mix: true, kp_ids: entry.kp_ids ?? [], ...own }
              : { kp_id: entry.kp_id ?? "" },
    );
  return (
    <li className={done ? "plan-row done" : "plan-row"}>
      <span className="plan-check" aria-hidden>
        {done ? "✓" : ""}
      </span>
      <div>
        {tag}
        <strong>{entry.title}</strong>
        {entry.kind === "practice" && entry.tier !== undefined && (
          <span className="badge muted"> {tierLabel(tiers, entry.tier)}</span>
        )}
        <p className="muted small">
          {left ? `还剩 ${entry.left} 道到期` : entry.reason}
        </p>
      </div>
      {look}
      {/* 诊断一个月最多一次，讲评的题讲完就没有了：做过了就不再给按钮，点了也开不了。 */}
      {!(done && (entry.kind === "diagnose" || entry.kind === "paper")) && (
        <button
          type="button"
          className={
            entry.kind === "review" && !done ? "button primary" : "button"
          }
          disabled={disabled}
          onClick={pick}
        >
          {done
            ? entry.kind === "review"
              ? "再做一次"
              : "再练一次"
            : (BEGIN[entry.kind] ?? "练这个")}
        </button>
      )}
    </li>
  );
}
