// 作者: Niles Yang，商用必究
// 使用指导的正文从 guide.md 来（backend/app/harness/guide.md）：“问怎么用”读的也是它，两边不会说得不一样。
// 这里只管把正文读成一块一块；排版在 guideBook.tsx。后端那一头在 backend/app/harness/guide.py，
// 照同一种写法写。改了写法，两边一起改。
//
// 写法：
//   ## 大标题 {#编号}                  一节。没有 {#编号} 的不进目录，“问怎么用”也不读
//   ## 大标题 {#编号 | 目录里显示的名字}
//   ## 大标题 {#编号 !目录}             有编号、能锚点，但不列进目录
//   ## 大标题 {#编号 feature=模拟考试}   只在开着这个功能的时候才显示
//   ### 小标题
//   普通段落：连着的几行算一段，换行算空格
//   > 灰字段落      >- 小一号的灰字段落
//   - 清单的一项    1. 步骤
//   :::faq 常见问题的原话 …… :::        一条常见问题
//   | 表头 | 表头 |                    表
//   {{tiers}} {{stages}} {{setup}}     页面上现算的东西
//   行内：**粗体**、`代码`、[[按钮的名字]]、[链接文字](/today)、{subject}（现在选的这一科）
//   反斜杠转义：\* \[ \{ \|

export type Block =
  | { kind: "p"; text: string; style: "" | "muted" | "small" }
  | { kind: "h3"; text: string }
  | { kind: "list"; list: "ul" | "ol"; items: string[] }
  | { kind: "faq"; question: string; blocks: Block[] }
  | { kind: "table"; rows: string[][] }
  | { kind: "live"; name: string };

export type Section = {
  id: string; // 空的：没有编号
  title: string;
  label: string; // 目录里显示的名字
  listed: boolean;
  feature: string; // 空的一直显示；不然只在开着这个功能的时候显示
  blocks: Block[];
};

export type Guide = { lead: Block[]; sections: Section[] };

const HEADER = /^## (.+?)(?: \{#([a-z0-9-]+)([^}]*)\})?\s*$/;
const MUTED = /^>-? /;
const BULLET = /^- /;
const STEP = /^\d+\. /;
const OPENER = /^(?:## |### |:::|\||>|- |\d+\. |\{\{)/;
const LIVE = /^\{\{(tiers|stages|setup)\}\}$/;

/** 表的一行拆成几格：竖线分开，前面带反斜杠的竖线不算。 */
function cells(line: string): string[] {
  const row = line.trim();
  const found: string[] = [];
  let current = "";
  let escaped = false;
  for (const char of row.endsWith("|") ? row.slice(1, -1) : row.slice(1)) {
    if (escaped) {
      current += char;
      escaped = false;
    } else if (char === "\\") {
      escaped = true;
    } else if (char === "|") {
      found.push(current.trim());
      current = "";
    } else {
      current += char;
    }
  }
  found.push(current.trim());
  return found;
}

/** 从第 at 行读到 stop 认的那一行（那一行不动），或者读完。空行分开块。 */
function readBlocks(
  lines: string[],
  at: number,
  stop: (row: string) => boolean,
): [Block[], number] {
  const blocks: Block[] = [];
  while (at < lines.length && !stop(lines[at])) {
    const line = lines[at];
    if (!line.trim()) {
      at += 1;
    } else if (line.startsWith("### ")) {
      blocks.push({ kind: "h3", text: line.slice(4).trim() });
      at += 1;
    } else if (LIVE.test(line.trim())) {
      blocks.push({ kind: "live", name: line.trim().slice(2, -2) });
      at += 1;
    } else if (line.startsWith(":::faq ")) {
      const [inner, next] = readBlocks(
        lines,
        at + 1,
        (row) => row.trim() === ":::",
      );
      blocks.push({
        kind: "faq",
        question: line.slice(7).trim(),
        blocks: inner,
      });
      at = next + 1; // 收尾的 :::
    } else if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (at < lines.length && lines[at].startsWith("|")) {
        const row = cells(lines[at]);
        if (!row.every((cell) => /^-{3,}$/.test(cell))) rows.push(row); // 表头下面那条横线不算
        at += 1;
      }
      blocks.push({ kind: "table", rows });
    } else if (MUTED.test(line)) {
      const small = line.startsWith(">- ");
      blocks.push({
        kind: "p",
        style: small ? "small" : "muted",
        text: line.slice(small ? 3 : 2).trim(),
      });
      at += 1;
    } else if (BULLET.test(line) || STEP.test(line)) {
      const list = BULLET.test(line) ? "ul" : "ol";
      const items: string[] = [];
      while (
        at < lines.length &&
        (list === "ul" ? BULLET : STEP).test(lines[at])
      ) {
        const row = lines[at];
        items.push(
          list === "ul" ? row.slice(2).trim() : row.replace(STEP, "").trim(),
        );
        at += 1;
      }
      blocks.push({ kind: "list", list, items });
    } else {
      // 普通段落：连着的几行算一段，换行算空格。
      const row = [line.trim()];
      at += 1;
      while (
        at < lines.length &&
        lines[at].trim() &&
        !OPENER.test(lines[at]) &&
        !stop(lines[at])
      ) {
        row.push(lines[at].trim());
        at += 1;
      }
      blocks.push({ kind: "p", style: "", text: row.join(" ") });
    }
  }
  return [blocks, at];
}

export function parseGuide(source: string): Guide {
  const lines = source.replace(/<!--.*?-->\n?/gs, "").split("\n"); // 文件头上给人看的说明
  const [lead, started] = readBlocks(lines, 0, (row) => row.startsWith("## "));
  const sections: Section[] = [];
  let at = started;
  while (at < lines.length) {
    const head = HEADER.exec(lines[at]);
    const title = (head?.[1] ?? lines[at].slice(3)).trim(); // 那一行写得不像的，标题照原样，不给编号
    const id = head?.[2] ?? "";
    const extra = head?.[3] ?? "";
    const [blocks, next] = readBlocks(lines, at + 1, (row) =>
      row.startsWith("## "),
    );
    sections.push({
      id,
      title,
      // 编号后面“| ”后面是目录里显示的名字：和正文的大标题不一样的时候才写。
      label: extra.includes("|")
        ? extra.split("|").slice(1).join("|").trim()
        : title,
      listed: !extra.includes("!目录"),
      feature: /feature=([^\s}]+)/.exec(extra)?.[1] ?? "",
      blocks,
    });
    at = next;
  }
  return { lead, sections };
}
