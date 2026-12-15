// 作者: Niles Yang，商用必究
import type { SessionSummary, Tier } from "./types";

export function clock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return `${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
}

const TIME = new Intl.DateTimeFormat("zh-CN", {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

export function moment(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : TIME.format(date);
}

const DAY = new Intl.DateTimeFormat("zh-CN", {
  month: "long",
  day: "numeric",
});

/** 只要日子：“12月14日”。接受带时区的时刻，也接受纯日期。 */
export function day(value: string): string {
  const date = new Date(
    /\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value,
  );
  return Number.isNaN(date.getTime()) ? value : DAY.format(date);
}

/** 离某一天还有几天：0 是今天，1 是明天。 */
export function daysUntil(value: string): number {
  const target = new Date(`${value}T00:00:00`);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((target.getTime() - today.getTime()) / 86400000);
}

/** 到期日说成一句话：“今天”“明天”“3 天后”“已过 2 天”。 */
export function dueWord(value: string): string {
  const gap = daysUntil(value);
  if (gap === 0) return "今天";
  if (gap === 1) return "明天";
  return gap > 0 ? `${gap} 天后` : `已过 ${-gap} 天`;
}

export function tierName(tiers: Tier[], tier: number): string {
  return tiers.find((item) => item.id === tier)?.name ?? "";
}

/** 这一科先看几年级：自己挑过的；带着一个知识点来的，看它在哪个年级；不然看孩子念几年级。

 *  这一科没有他这个年级的（六年级的孩子看物理）：看他还没学到的第一个年级，再没有就看最低的。
 *  不能年级框里摆着八年级、心里还记着六年级，列表却是空的。
 */
export function gradeToShow(
  grades: number[],
  child: number | null | undefined,
  picked: number | null = null,
  wanted?: number,
): number {
  if (picked !== null) return picked;
  if (wanted !== undefined) return wanted;
  const mine = child ?? grades[0];
  if (mine === undefined) return 6;
  if (grades.length === 0 || grades.includes(mine)) return mine;
  return grades.find((one) => one > mine) ?? Math.min(...grades);
}

export function tierLabel(tiers: Tier[], tier: number): string {
  const name = tierName(tiers, tier);
  return name ? `第 ${tier} 档 · ${name}` : `第 ${tier} 档`;
}

/** 流水线和步骤的名字，说成家长看得懂的话。 */
export const RUN_LABELS: Record<string, string> = {
  prepare_coach_item: "出题",
  prepare_review_item: "出错题变式题",
  read_own_question: "读题",
  grade_submission: "批改",
  open_paper: "开讲",
  next_paper: "讲下一道",
  open_explore: "开聊",
  wrap_up: "收尾",
};

export const STEP_LABELS: Record<string, string> = {
  question: "出题",
  order: "定讲评顺序",
  greet: "开场",
  read: "读图",
  tag: "标注",
  // 课外探索：标注员给问题挂知识点之后，推荐员在库里挑材料；聊完由记忆管理员记兴趣。
  pick: "挑材料",
  note: "记兴趣",
  confirm: "等确认",
  solve: "解题",
  grade: "批改",
  regrade: "重批",
  apply: "记结果",
  coach: "教练",
  transcript: "整理记录",
  summary: "小结",
  memory: "写记忆",
  settle: "结算档位",
  finish: "结束",
};

export const STATUS_LABELS: Record<string, string> = {
  pending: "没轮到",
  running: "在跑",
  waiting: "等人确认",
  done: "做完",
  skipped: "跳过",
  failed: "失败",
};

export const END_REASONS: Record<string, string> = {
  student: "你自己结束的",
  coach: "教练建议到这里",
  time_up: "时间到了",
  daily_limit: "今天练够了",
  replaced: "开了新的一次练习",
  idle: "离开太久，系统收的尾",
  reviews_done: "到期的错题都复习完了",
  diagnosis_done: "要测的知识点都测完了",
  paper_done: "卷子上要讲的题都讲完了",
  mix_done: "这次盲测做完了",
};

/** 把模型吐出来的一串字排成能读的样子：能解析成 JSON 就一行一个字段。 */
export function readable(raw: string): string {
  const text = raw.trim();
  if (!text) return "（空）";
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed === null || typeof parsed !== "object") return text;
    const entries = Object.entries(parsed as Record<string, unknown>);
    if (entries.length === 0) return "{}";
    return entries
      .map(
        ([key, value]) =>
          `${key}：${typeof value === "string" ? value : JSON.stringify(value)}`,
      )
      .join("\n");
  } catch {
    return text;
  }
}

/* ---------- 日子：周计划按天排，这里都是本地日期 ---------- */

/** 本地日期写成 2026-12-12。 */
export function isoDay(value: Date = new Date()): string {
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const date = String(value.getDate()).padStart(2, "0");
  return `${value.getFullYear()}-${month}-${date}`;
}

export function fromIso(iso: string): Date {
  const [year, month, date] = iso.split("-").map(Number);
  return new Date(year, month - 1, date);
}

/** 往前或往后挪几天。 */
export function shiftDays(iso: string, count: number): string {
  const [year, month, date] = iso.split("-").map(Number);
  return isoDay(new Date(year, month - 1, date + count));
}

/** 这一天所在的那一周的周一。 */
export function mondayOf(iso: string): string {
  return shiftDays(iso, -((fromIso(iso).getDay() + 6) % 7));
}

const WEEKDAY = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

export function weekday(iso: string): string {
  return WEEKDAY[fromIso(iso).getDay()];
}

/** 两个日子说成一段：“12月7日到12月13日”。同一天就只说一天。 */
export function span(start: string, end: string): string {
  return start === end ? day(start) : `${day(start)}到${day(end)}`;
}

/** 一次练完的练习，一句话说做了什么。讲评说的是讲了几道，变式题另算；探索说的是记下了什么。 */
export function doneWords(session: {
  mode: string;
  summary: SessionSummary | null;
}): string {
  const stats = session.summary?.stats;
  if (!stats) return "";
  // 课外探索没有题目：说聊了几句、记下了几条兴趣，不说“做了几道题”。
  if (session.mode === "explore" && stats.explore) {
    const parts = [];
    if (stats.explore.interests > 0)
      parts.push(`记下 ${stats.explore.interests} 条兴趣`);
    if (stats.explore.opened > 0)
      parts.push(`看了 ${stats.explore.opened} 篇材料`);
    return parts.length > 0 ? parts.join("，") : "聊了一个问题";
  }
  const paper = stats.paper;
  if (session.mode === "paper" && paper) {
    const parts = [`讲了 ${paper.explained} 道`];
    if (paper.skipped > 0) parts.push(`${paper.skipped} 道跳过`);
    if (paper.left > 0) parts.push(`${paper.left} 道下次接着讲`);
    if (stats.reviews?.passed)
      parts.push(`变式题 ${stats.reviews.passed} 道做对`);
    if (stats.reviews?.failed)
      parts.push(`变式题 ${stats.reviews.failed} 道还没做对`);
    return parts.join("，");
  }
  return `做了 ${stats.items} 道，做对 ${stats.solved} 道`;
}

/** 打字交作答时，这一科的作答怎么写。 */
export function answerHint(subject: string): string {
  switch (subject) {
    case "english":
      return "把答案打出来：是一个词就打那个词，是一句就打完整的一句";
    case "chinese":
      return "把答案打出来，字和标点照书上写";
    case "chemistry":
      return "一行写一步，把过程写出来；化学式照书上写，比如 H₂O";
    case "physics":
      return "一行写一步，把过程写出来，数值带上单位";
    case "history":
    case "politics":
    case "geography":
    case "biology":
      return "把答案打出来：只有一问就写一段，有几问按 (1)(2)(3) 分开写";
    default:
      return "一行写一步，把过程写出来";
  }
}

/** 打字录入题目时，这一科的题怎么写读起来最准。 */
export function typingHint(subject: string): string {
  switch (subject) {
    case "english":
      return "英文照原题打出来，拼写和标点都照原题。";
    case "chinese":
      return "汉字照原题打出来，标点也照原题。";
    case "chemistry":
      return "化学式照书上写（比如 H₂O），化学方程式写在一行里、标上条件。";
    case "physics":
      return "数值带上单位；式子直接打就行，比如 v = s/t、s = 1/2 gt^2。";
    case "history":
    case "politics":
    case "geography":
    case "biology":
      return "题目照原题打出来；材料长的话，打要问的那几句就行。";
    default:
      return "公式直接打就行，比如 x^2 + 1、1/2、sqrt(2)。";
  }
}
