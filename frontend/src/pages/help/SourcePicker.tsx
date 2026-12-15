// 作者: Niles Yang，商用必究
import { useEffect, useRef, useState } from "react";
import { api, describeError } from "../../api";
import RichText from "../../components/RichText";
import Spinner from "../../components/Spinner";
import type {
  DraftItem,
  PageColumn,
  SourceReading,
  UploadedPage,
} from "../../types";
import CropThumb from "../papers/CropThumb";
import PageCanvas from "../papers/PageCanvas";
import { boxOn, nudge as nudgeBox } from "../papers/geometry";

type Boxed = Pick<DraftItem, "key" | "number" | "boxes">;

/** 选中了哪一道：录入员读出来的第几道，或者孩子自己在图上框出来的。 */
type Choice = { kind: "found"; index: number } | { kind: "custom" };

// 自己框的那一道在图上的名字。
const CUSTOM = "custom";

export interface HelpStartInput {
  artifact_id: number;
  box: number[];
  // 这道题是录入员读出来的第几道、题干开头是什么：后台照着把上下沿定位准再裁。
  // 孩子自己拖过框的不带，按拖过的框裁。
  number: string;
  head: string;
  uploaded: number[];
}

/** 传一份 PDF 或一整页的照片：先选出有那道题的一页，再从这一页上点出那道题。 */
export default function SourcePicker({
  studentId,
  subject,
  onStart,
}: {
  studentId: number;
  /** 这一页是哪一科的题：读的时候只按这一科的知识点去挂。 */
  subject: string;
  onStart: (input: HelpStartInput) => Promise<void>;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [pages, setPages] = useState<UploadedPage[]>([]);
  const [pageId, setPageId] = useState<number | null>(null);
  const [guides, setGuides] = useState<PageColumn[] | null>(null);
  const [reading, setReading] = useState<SourceReading | null>(null);
  const [choice, setChoice] = useState<Choice | null>(null);
  const [customBox, setCustomBox] = useState<number[] | null>(null);
  // 孩子调过框没有。调过的框照它裁，不再让录入员定位。
  const [edited, setEdited] = useState(false);
  const [busy, setBusy] = useState<"upload" | "read" | "start" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const errorBanner = useRef<HTMLParagraphElement>(null);

  // 报错的红条多半在页面上方，人却滚到下面去点“就这道题，开始辅导”：红条出来的时候把它滚到眼前，
  // 不然只见按钮弹回来，不知道为什么。
  useEffect(() => {
    if (error)
      errorBanner.current?.scrollIntoView({
        block: "center",
        behavior: "smooth",
      });
  }, [error]);

  const page = pages.find((entry) => entry.id === pageId) ?? null;

  // 选中了哪一页，就问后端要这一页的行线：拖框时照它吸附。换页之前回来的回答不算。
  useEffect(() => {
    if (pageId === null) return;
    let cancelled = false;
    api.files
      .guides(pageId)
      .then((found) => {
        if (!cancelled) setGuides(found.columns);
      })
      .catch(() => {
        // 拿不到行线就不吸附。
      });
    return () => {
      cancelled = true;
    };
  }, [pageId]);

  // 换了一页：这一页上读出的题、选中的题都要重来。
  function reset() {
    setReading(null);
    setChoice(null);
    setCustomBox(null);
    setEdited(false);
    setGuides(null);
    setError(null);
  }

  async function upload(file: File | undefined) {
    if (!file) return;
    setBusy("upload");
    setError(null);
    try {
      const uploaded = await api.files.uploadPages(
        studentId,
        "source_page",
        file,
      );
      reset();
      setPages(uploaded.pages);
      setPageId(uploaded.pages.length === 1 ? uploaded.pages[0].id : null);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(null);
    }
  }

  async function read() {
    if (!page) return;
    setBusy("read");
    setError(null);
    try {
      const found = await api.help.read(studentId, page.id, subject);
      setChoice(null);
      setCustomBox(null);
      setEdited(false);
      setReading(found);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(null);
    }
  }

  const found =
    choice?.kind === "found"
      ? (reading?.questions[choice.index] ?? null)
      : null;
  const box = found?.box ?? (choice?.kind === "custom" ? customBox : null);

  function setBox(next: number[]) {
    setEdited(true);
    if (choice?.kind === "custom") setCustomBox(next);
    else if (reading && choice?.kind === "found")
      setReading({
        ...reading,
        questions: reading.questions.map((question, at) =>
          at === choice.index ? { ...question, box: next } : question,
        ),
      });
  }

  function nudge(edge: "top" | "bottom", direction: 1 | -1) {
    if (!box) return;
    const moved = nudgeBox(box, edge, direction, guides?.[0] ?? null);
    if (moved !== box) setBox(moved);
  }

  async function start() {
    if (!page || !box) return;
    setBusy("start");
    setError(null);
    try {
      // 读出来的题、框没动过：带上题号和题干开头，后台先把它定位准。
      const fromReading = found !== null && !edited;
      await onStart({
        artifact_id: page.id,
        box,
        number: fromReading ? found.number : "",
        head: fromReading ? found.head : "",
        uploaded: pages.map((entry) => entry.id),
      });
    } catch (reason) {
      setError(describeError(reason));
      setBusy(null);
    }
  }

  const items: Boxed[] = [
    ...(reading?.questions ?? []).map((question, index): Boxed => ({
      key: String(index),
      number: question.number,
      boxes: [[1, question.box]],
    })),
    ...(choice?.kind === "custom"
      ? [
          {
            key: CUSTOM,
            number: "？",
            boxes: customBox ? [[1, customBox]] : [],
          } satisfies Boxed,
        ]
      : []),
  ];
  const activeKey = choice
    ? choice.kind === "custom"
      ? CUSTOM
      : String(choice.index)
    : null;

  if (pages.length === 0) {
    return (
      <div className="stack compact">
        <input
          ref={input}
          type="file"
          accept="application/pdf,image/*,.pdf"
          hidden
          onChange={(event) => void upload(event.target.files?.[0])}
        />
        {busy === "upload" ? (
          <Spinner>正在把文件拆成页……</Spinner>
        ) : (
          <button
            type="button"
            className="picker"
            onClick={() => input.current?.click()}
          >
            <span className="picker-mark">📄</span>
            <span>选 PDF，或者一整页的照片</span>
          </button>
        )}
        <p className="muted small">
          练习册、试卷的电子版都可以，最多 16
          页。传进来先选有那道题的一页，再点出是哪一道。
        </p>
        {error && (
          <p className="banner danger" ref={errorBanner}>
            {error}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="stack compact source-picker">
      {pages.length > 1 && (
        <div className="page-strip">
          {pages.map((entry) => (
            <button
              key={entry.id}
              type="button"
              className={
                entry.id === pageId ? "page-cell selected" : "page-cell"
              }
              onClick={() => {
                setPageId(entry.id);
                reset();
              }}
            >
              <img src={entry.url} alt={`第 ${entry.page} 页`} />
              <span className="muted small">第 {entry.page} 页</span>
            </button>
          ))}
        </div>
      )}
      {error && (
        <p className="banner danger" ref={errorBanner}>
          {error}
        </p>
      )}
      {!page ? (
        <p className="muted">点一下有那道题的那一页。</p>
      ) : (
        <>
          <div className="row wrap between">
            <span className="muted small">
              共 {pages.length} 页，现在是第 {page.page} 页
            </span>
            <div className="row wrap">
              <button
                type="button"
                className="button ghost"
                disabled={busy !== null}
                onClick={() => input.current?.click()}
              >
                换一个文件
              </button>
              <button
                type="button"
                className="button"
                disabled={busy !== null}
                onClick={() => void read()}
              >
                {reading ? "重新找一遍" : "找出这一页上的题"}
              </button>
            </div>
          </div>
          <input
            ref={input}
            type="file"
            accept="application/pdf,image/*,.pdf"
            hidden
            onChange={(event) => void upload(event.target.files?.[0])}
          />
          {busy === "read" ? (
            <Spinner>录入员在看这一页上有哪些题，大概要几秒钟……</Spinner>
          ) : (
            <div className="paper-grid">
              <div className="paper-left">
                <PageCanvas
                  key={page.id}
                  url={page.url}
                  page={1}
                  pages={[1]}
                  onPage={() => {}}
                  columns={guides}
                  items={items}
                  activeKey={activeKey}
                  onSelect={(key) => {
                    if (key !== CUSTOM)
                      setChoice({ kind: "found", index: Number(key) });
                  }}
                  onBox={(_, next) => setBox(next)}
                />
              </div>
              <div className="stack compact">
                {reading && reading.questions.length > 0 && (
                  <>
                    <p className="muted small">
                      这一页上读出 {reading.questions.length}{" "}
                      道题。点你要问的那一道。
                    </p>
                    <div className="stack compact source-list">
                      {reading.questions.map((question, index) => (
                        <button
                          key={index}
                          type="button"
                          className={
                            activeKey === String(index)
                              ? "source-question selected"
                              : "source-question"
                          }
                          onClick={() => setChoice({ kind: "found", index })}
                        >
                          <strong>第 {question.number} 题</strong>
                          <div className="muted small">
                            <RichText text={question.head} />
                          </div>
                        </button>
                      ))}
                    </div>
                  </>
                )}
                {reading && reading.questions.length === 0 && (
                  <p className="banner warn">
                    这一页上没读出题目来
                    {reading.notes.length > 0
                      ? `（${reading.notes.join("；")}）`
                      : ""}
                    。可以在图上自己拖一个框，或者换一张更清楚的照片。
                  </p>
                )}
                {reading && (
                  <button
                    type="button"
                    className="button"
                    style={{ alignSelf: "flex-start" }}
                    disabled={busy !== null}
                    onClick={() => {
                      setChoice({ kind: "custom" });
                      setCustomBox(null);
                    }}
                  >
                    没找到？我自己在图上框出来
                  </button>
                )}

                {choice && (
                  <>
                    <CropThumb
                      url={page.url}
                      box={boxOn({ boxes: box ? [[1, box]] : [] }, 1)}
                      label="要问的这道题"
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
                        框里应该正好是整道题，图也要在框里。不对就在左边拖一拖。
                      </span>
                    </div>
                    <div className="row">
                      <button
                        type="button"
                        className="button primary"
                        disabled={busy !== null || !box}
                        onClick={() => void start()}
                      >
                        {busy === "start" ? "正在开始……" : "就这道题，开始辅导"}
                      </button>
                    </div>
                  </>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
