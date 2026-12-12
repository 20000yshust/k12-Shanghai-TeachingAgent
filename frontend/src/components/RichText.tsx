import { useMemo, type ReactNode } from "react";
import katex from "katex";

// 一段文字里的公式和强调。公式有四种写法：$...$、$$...$$、\(...\)、\[...\]。
// 两个 $ 之间：开头的 $ 后面不能是空格，结尾的 $ 前面不能是空格、后面不能紧跟数字，
// 免得把"花了 5 块钱，还有 $3"这种句子当成公式。
const TOKEN =
  /(\$\$[^$]+\$\$|\$(?!\s)[^$\n]*?(?<!\s)\$(?!\d)|\\\[[^\]]*\\\]|\\\([\s\S]*?\\\)|\*\*[^*\n]+\*\*|`[^`\n]+`)/g;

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

function inline(text: string, at: string): ReactNode[] {
  return text.split(TOKEN).map((part, index) => {
    const key = `${at}-${index}`;
    const math = formula(part);
    if (math) return <Formula key={key} tex={math.tex} block={math.block} />;
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
      return <strong key={key}>{part.slice(2, -2)}</strong>;
    }
    if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
      return <code key={key}>{part.slice(1, -1)}</code>;
    }
    return part;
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
      <p key={`${at}-${row}`}>{inline(line, `${at}-${row}`)}</p>
    ));
  }
  // 第一行是表头，第二行是分隔线，都不画在表身里。
  const body = rows.slice(2);
  return (
    <table className="data rich-table" key={`table-${at}`}>
      <thead>
        <tr>
          {rows[0].map((cell, column) => (
            <th key={column}>{inline(cell, `${at}-head-${column}`)}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {body.map((cells, row) => (
          <tr key={row}>
            {cells.map((cell, column) => (
              <td key={column}>{inline(cell, `${at}-${row}-${column}`)}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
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
          <li key={index}>{inline(item, `${at}-${index}`)}</li>
        ))}
      </ul>,
    );
    bullets = [];
  }

  function flush(at: number) {
    flushRows(at);
    flushBullets(at);
  }

  text.split("\n").forEach((raw, index) => {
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
    const bullet = /^\s*[-*]\s+(.*)$/.exec(line);
    if (bullet) {
      bullets.push(bullet[1]);
      return;
    }
    const heading = /^\s*#{1,4}\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push(<h4 key={index}>{inline(heading[1], String(index))}</h4>);
    } else if (line.trim() !== "") {
      blocks.push(<p key={index}>{inline(line, String(index))}</p>);
    }
  });
  flush(text.split("\n").length);
  return <div className="rich">{blocks}</div>;
}
