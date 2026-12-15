// 作者: Niles Yang，商用必究
import { useMemo, type ReactNode } from "react";
import katex from "katex";
import { pieces, plainMath } from "./plainMath";

// 一段文字里的公式和强调。公式有四种写法：$...$、$$...$$、\(...\)、\[...\]。
// 两个 $ 之间：开头的 $ 后面不能是空格，结尾的 $ 前面不能是空格、后面不能紧跟数字，
// 免得把"花了 5 块钱，还有 $3"这种句子当成公式。
const TOKEN =
  /(\$\$[^$]+\$\$|\$(?!\s)[^$\n]*?(?<!\s)\$(?!\d)|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\*\*[^*\n]+\*\*|`[^`\n]+`)/g;

const OPEN: [string, string, boolean][] = [
  ["$$", "$$", true],
  ["$", "$", false],
  ["\\[", "\\]", true],
  ["\\(", "\\)", false],
];

function formula(part: string): { tex: string; block: boolean } | null {
  for (const [open, close, block] of OPEN) {
    // 先长后短：$$ 不被当成两个 $
    if (
      part.length > open.length + close.length &&
      part.startsWith(open) &&
      part.endsWith(close)
    ) {
      return { tex: part.slice(open.length, -close.length), block };
    }
  }
  return null;
}

function Formula({ tex, block = false }: { tex: string; block?: boolean }) {
  // 写错了的公式原样标红，不让一处公式弄瘫整段话。
  const html = useMemo(
    () =>
      katex.renderToString(tex, {
        displayMode: block,
        throwOnError: false,
        strict: "ignore",
        errorColor: "#c93f3f",
      }),
    [tex, block],
  );
  return block ? (
    <span
      className="formula-block"
      dangerouslySetInnerHTML={{ __html: html }}
    />
  ) : (
    <span className="formula" dangerouslySetInnerHTML={{ __html: html }} />
  );
}

// 整行公式后面只剩标点。
// 完形填空这类每空一行、四个选项排在同一行的（(3) 后面跟着 A. B. C. D.）。字排得紧一点。
const OPTIONS_ROW = /^\s*\(?\d+\)?\s+A[.．、]/;
const ONLY_MARKS = /^[\s。；，、.,;:：）)]*$/;
// 题目文字里指图的一行：“![](/api/questions/12/figures/question.svg)”。图是应用照画法画的，
// 题目里只存地址；照地址把图显示出来。记号多半自己占一行，夹在一句话中间的也认。
// 图存在题库那道题上（/api/questions/编号），或者题目卡上（/api/items/编号：解题辅导，学生自己带来的题）。
const FIGURE_SOURCE = String.raw`!\[[^\]]*\]\((/api/(?:questions|items)/\d+)/figures/([a-z0-9-]+)\.svg\)`;
const FIGURE = new RegExp(FIGURE_SOURCE, "g");
const FIGURE_LINE = new RegExp(String.raw`^\s*${FIGURE_SOURCE}\s*$`);

const MATHISH = String.raw`[A-Za-z0-9\s=+\-*/^_<>(){}[\],.|·×÷±∓≤≥≠≈:;!?']`;
const BRACES = String.raw`\{[^{}]*\}`;
const PIECE = String.raw`(?:\\[a-zA-Z]+(?:${BRACES})*|${MATHISH})`;
const BARE_FORMULA = new RegExp(
  String.raw`(${PIECE}*?\\[a-zA-Z]+(?:${BRACES})*${PIECE}*)`,
  "g",
);

/** 一段普通文字：里面露在记号外面的算式当公式画，别的照原样。 */
function bare(text: string, key: string): ReactNode {
  // 没配上对的记号（"\(" 少了右边那一半）不留成一串代码。
  const clean = text.replace(/\\[()[\]]/g, "");
  if (!clean.includes("\\")) return typed(clean, key);
  return clean
    .split(BARE_FORMULA)
    .map((piece, at) =>
      at % 2 === 1 ? (
        <Formula key={`${key}-${at}`} tex={piece.trim()} />
      ) : (
        typed(piece, `${key}-${at}`)
      ),
    );
}

/** 直接打出来的算式（没加记号的）排成公式，其余照原样。 */
function typed(text: string, key: string): ReactNode {
  const parts = pieces(text);
  if (parts.length === 1) return text;
  return parts.map((piece, at) => {
    const tex = at % 2 === 1 ? plainMath(piece) : null;
    return tex === null ? piece : <Formula key={`${key}-m-${at}`} tex={tex} />;
  });
}

function picture(source: string, name: string, key: string): ReactNode {
  return (
    <img
      key={key}
      className="figure"
      src={`${source}/figures/${name}.svg`}
      alt="配图"
    />
  );
}

/** 一段文字：中间夹着的指图记号换成图，其余照常。 */
function withFigures(text: string, at: string): ReactNode[] {
  const parts = text.split(FIGURE);
  if (parts.length === 1) return inline(text, at);
  const out: ReactNode[] = [];
  for (let index = 0; index < parts.length; index += 3) {
    if (parts[index] !== "")
      out.push(...inline(parts[index], `${at}-${index}`));
    if (index + 2 < parts.length)
      out.push(
        picture(parts[index + 1], parts[index + 2], `${at}-figure-${index}`),
      );
  }
  return out;
}

function inline(text: string, at: string): ReactNode[] {
  const parts = text.split(TOKEN);
  // 并进式子里的那个句号、分号，后面那一段文字不再画一遍。
  let swallowed = -1;
  return parts.map((part, index) => {
    if (index === swallowed) return null;
    const key = `${at}-${index}`;
    const math = formula(part);
    if (!math) {
      if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
        return <strong key={key}>{part.slice(2, -2)}</strong>;
      }
      if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
        return <code key={key}>{part.slice(1, -1)}</code>;
      }
      return bare(part, key);
    }
    const before = parts.slice(0, index).join("");
    const marks = parts.slice(index + 1).join("");
    // 式子短、自己没有分行（对齐的几行等式不算），才动它后面的标点。
    const simple =
      math.tex.length <= 80 &&
      !math.tex.includes("\\\\") &&
      !math.tex.includes("\\begin");
    if (math.block && ONLY_MARKS.test(marks) && marks.trim() !== "") {
      if (before.trim() === "") {
        // 单独占一行的整行公式，后面只跟着句号、分号：不另起一行写它。
        // 式子短的，标点排在式子末尾；自己分了行的（对齐的几行等式）就省掉。
        swallowed = index + 1;
        return (
          <Formula
            key={key}
            tex={simple ? `${math.tex}\\text{${marks.trim()}}` : math.tex}
            block
          />
        );
      }
      if (simple) {
        // 一句话说到一半插进来的整行公式（“……即 \[x\ge 1\]。”）：跟着这句话排成一行，
        // 不然句号会孤零零掉到下一行。
        return <Formula key={key} tex={math.tex} />;
      }
    }
    return <Formula key={key} tex={math.tex} block={math.block} />;
  });
}

// 表格的一行："| 物质 | 甲 | 乙 |"。一格里的内容两头各有竖线围着。
const TABLE_ROW = /^\s*\|(.*)\|\s*$/;
// 表头和内容之间那一行："| --- | :---: |"，不用画出来。
const TABLE_RULE = /^:?-{2,}:?$/;

/** 几行表格文字变成一张表。第二行不是分隔线的，就不是表，照原来的样子一段一段写。 */
function table(lines: string[], at: number): ReactNode {
  const rows = lines
    .map((line) =>
      (TABLE_ROW.exec(line)?.[1] ?? "").split("|").map((cell) => cell.trim()),
    )
    .filter((cells) => cells.some((cell) => cell !== ""));
  if (rows.length < 2 || !rows[1].every((cell) => TABLE_RULE.test(cell))) {
    return lines.map((line, row) => (
      <p key={`${at}-${row}`}>{withFigures(line, `${at}-${row}`)}</p>
    ));
  }
  // 第一行是表头，第二行是分隔线，都不画在表身里。
  const body = rows.slice(2);
  return (
    <table className="data rich-table" key={`table-${at}`}>
      <thead>
        <tr>
          {rows[0].map((cell, column) => (
            <th key={column}>{withFigures(cell, `${at}-head-${column}`)}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {body.map((cells, row) => (
          <tr key={row}>
            {cells.map((cell, column) => (
              <td key={column}>
                {withFigures(cell, `${at}-${row}-${column}`)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function count(text: string, pattern: RegExp): number {
  return (text.match(pattern) ?? []).length;
}

/** 这一行开了整行公式却没在这一行合上（\[ 多于 \]，或者 $$ 是单数个），返回它的结尾写法；没有就返回 null。 */
function openDisplay(line: string): string | null {
  if (count(line, /\\\[/g) > count(line, /\\\]/g)) return "\\]";
  if (count(line, /\$\$/g) % 2 === 1) return "$$";
  return null;
}

/** 整行公式常常自己占三行，开头和结尾各占一行：
    \[
    \gcd(a,b)=24
    \]
    先按行切开的话两头对不上，会原样露给学生。所以先把这样的几行并成一段；到最后也没合上的，照原来的样子。 */
function glueDisplays(lines: string[]): string[] {
  const glued: string[] = [];
  for (let at = 0; at < lines.length;) {
    const closer = openDisplay(lines[at]);
    if (closer === null) {
      glued.push(lines[at]);
      at += 1;
      continue;
    }
    let end = at + 1;
    while (end < lines.length && !lines[end].includes(closer)) end += 1;
    if (end === lines.length) {
      glued.push(...lines.slice(at));
      break;
    }
    // 结尾后面单独占一行的句号、分号，是这句话的一部分，跟着并进来。
    const marks =
      end + 1 < lines.length &&
      lines[end + 1].trim() !== "" &&
      ONLY_MARKS.test(lines[end + 1])
        ? 1
        : 0;
    glued.push(lines.slice(at, end + 1 + marks).join("\n"));
    at = end + 1 + marks;
  }
  return glued;
}

/** 模型和系统写给学生看的文字：公式、粗体、小标题、短横线列表、表格，别的不认。 */
export default function RichText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let bullets: string[] = [];
  let rows: string[] = [];

  function flushRows(at: number) {
    if (rows.length === 0) return;
    const lines = rows;
    blocks.push(table(lines, at));
    rows = [];
  }

  function flushBullets(at: number) {
    if (bullets.length === 0) return;
    const items = bullets;
    blocks.push(
      <ul key={`list-${at}`}>
        {items.map((item, index) => (
          <li key={index}>{withFigures(item, `${at}-${index}`)}</li>
        ))}
      </ul>,
    );
    bullets = [];
  }

  function flush(at: number) {
    flushRows(at);
    flushBullets(at);
  }

  const glued = glueDisplays(text.split("\n"));
  glued.forEach((raw, index) => {
    const line = raw.trimEnd();
    if (TABLE_ROW.test(line)) {
      // 表格的一行：前面那段列表先收尾，这一行接着攒进表里。不能把已经攒的行先画出去，
      // 不然一行一张“表”，画出来还是一行一段。
      flushBullets(index);
      rows.push(line);
      return;
    }
    if (rows.length > 0 && line.trim() === "") return; // 表格中间空了一行，还是同一张表
    flush(index);
    const alone = FIGURE_LINE.exec(line);
    if (alone) {
      blocks.push(
        <figure key={`figure-${index}`} className="rich-figure">
          {picture(alone[1], alone[2], `figure-${index}`)}
        </figure>,
      );
      return;
    }
    const bullet = /^\s*[-*]\s+(.*)$/.exec(line);
    if (bullet) {
      bullets.push(bullet[1]);
      return;
    }
    const heading = /^\s*#{1,4}\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push(
        <h4 key={index}>{withFigures(heading[1], String(index))}</h4>,
      );
    } else if (line.trim() !== "") {
      blocks.push(
        <p key={index} className={OPTIONS_ROW.test(line) ? "opts" : undefined}>
          {withFigures(line, String(index))}
        </p>,
      );
    }
  });
  flush(glued.length);
  return <div className="rich">{blocks}</div>;
}
