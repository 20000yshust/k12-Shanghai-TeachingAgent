// 作者: Niles Yang，商用必究
import { Fragment, useMemo, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { parseGuide, type Block } from "./guideSource";

// 使用指导的排版：正文读成一块一块（guideSource.ts），这里一块一块摆到页面上。
// 正文在 backend/app/harness/guide.md，写法见 guideSource.ts 开头的说明。

/** 一行里的粗体、代码、按钮的名字、链接。 */
function inline(text: string, subject: string): ReactNode[] {
  const found: ReactNode[] = [];
  const pattern =
    /(\*\*[^*]+?\*\*|`[^`]+`|\[\[[^\]]+?\]\]|\[[^\]]+\]\([^)\s]*\)|\{subject\}|\\.)/g;
  const plain = (piece: string) => piece.replace(/\\(.)/g, "$1");
  let at = 0;
  for (const match of text.matchAll(pattern)) {
    const token = match[0];
    if (match.index > at) found.push(plain(text.slice(at, match.index)));
    if (token.startsWith("**")) {
      found.push(
        <strong key={at}>{inline(token.slice(2, -2), subject)}</strong>,
      );
    } else if (token.startsWith("`")) {
      found.push(
        <code key={at}>{token.slice(1, -1).replace(/\\`/g, "`")}</code>,
      );
    } else if (token.startsWith("[[")) {
      found.push(
        <span className="tap" key={at}>
          {inline(token.slice(2, -2), subject)}
        </span>,
      );
    } else if (token.startsWith("{")) {
      found.push(subject);
    } else if (token.startsWith("[")) {
      const cut = token.indexOf("](");
      const to = token.slice(cut + 2, -1);
      const label = token.slice(1, cut);
      found.push(
        to.startsWith("/") ? (
          <Link key={at} to={to}>
            {inline(label, subject)}
          </Link>
        ) : (
          <a key={at} href={to}>
            {inline(label, subject)}
          </a>
        ),
      );
    } else {
      found.push(plain(token));
    }
    at = match.index + token.length;
  }
  if (at < text.length) found.push(plain(text.slice(at)));
  return found;
}

function GuideBlocks({
  blocks,
  subject,
  live,
}: {
  blocks: Block[];
  subject: string;
  live: Record<string, ReactNode>;
}) {
  return blocks.map((block, at) => {
    const key = at;
    switch (block.kind) {
      case "p":
        return (
          <p
            key={key}
            className={
              block.style === "small"
                ? "muted small"
                : block.style === "muted"
                  ? "muted"
                  : undefined
            }
          >
            {inline(block.text, subject)}
          </p>
        );
      case "h3":
        return <h3 key={key}>{inline(block.text, subject)}</h3>;
      case "list": {
        const Tag = block.list === "ul" ? "ul" : "ol";
        return (
          <Tag key={key} className={block.list === "ul" ? "plain" : "steps"}>
            {block.items.map((item, number) => (
              <li key={number}>{inline(item, subject)}</li>
            ))}
          </Tag>
        );
      }
      case "faq":
        return (
          <details key={key} className="faq">
            <summary>{inline(block.question, subject)}</summary>
            <div>
              <GuideBlocks
                blocks={block.blocks}
                subject={subject}
                live={live}
              />
            </div>
          </details>
        );
      case "table":
        return (
          <table key={key} className="data">
            <thead>
              <tr>
                {block.rows[0]?.map((cell, number) => (
                  <th key={number}>{inline(cell, subject)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.slice(1).map((row, number) => (
                <tr key={number}>
                  {row.map((cell, column) => (
                    <td key={column}>{inline(cell, subject)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        );
      case "live":
        return <Fragment key={key}>{live[block.name]}</Fragment>;
    }
  });
}

/** 使用指导那一页：引子，然后一节一节；目录排在头一个列进目录的节前面。 */
export function GuideBook({
  source,
  subject,
  live,
  shown,
}: {
  source: string;
  subject: string;
  live: Record<string, ReactNode>;
  shown?: (name: string) => boolean;
}) {
  const { lead, sections } = useMemo(() => parseGuide(source), [source]);
  // 标了 feature= 的节，功能没开就不显示。
  const seen = sections.filter(
    (section) => !section.feature || (shown ? shown(section.feature) : true),
  );
  const contents = seen.filter((section) => section.id && section.listed);
  const first = seen.findIndex((section) => section.id && section.listed);
  return (
    <div className="guide">
      <h1 className="page-title">使用指导</h1>
      <GuideBlocks blocks={lead} subject={subject} live={live} />
      {seen.map((section, at) => (
        <Fragment key={section.id || at}>
          {at === first && (
            <nav className="guide-toc" aria-label="目录">
              {contents.map((row) => (
                <a key={row.id} href={`#${row.id}`}>
                  {row.label}
                </a>
              ))}
            </nav>
          )}
          <section className="card" id={section.id || undefined}>
            <h2>{inline(section.title, subject)}</h2>
            <GuideBlocks
              blocks={section.blocks}
              subject={subject}
              live={live}
            />
          </section>
        </Fragment>
      ))}
    </div>
  );
}
