// 作者: Niles Yang，商用必究
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, describeError } from "../../api";
import { useStudent } from "../../student";
import type { PaperStatus, PaperSummary, PapersOverview } from "../../types";
import MarkBadge from "./Marks";
import PapersOverviewPanel from "./PapersOverview";

const STATUS: Record<PaperStatus, { label: string; className: string }> = {
  importing: { label: "录入中", className: "badge" },
  confirming: { label: "等你核对", className: "badge warn" },
  ready: { label: "已入库", className: "badge ok" },
  failed: { label: "没录成", className: "badge danger" },
};

const DATE = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

function dateOfDay(value: string): Date {
  // "2026-11-20" 这种写法在有的浏览器里按世界时算，补上时间按本地时算。
  return new Date(`${value}T00:00:00`);
}

export default function PapersPage() {
  const { current, subject, subjectName } = useStudent();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  // 录的是哪一科：地址栏里带着学科（初始化页点“去录卷子”来的）就照它，不然照侧栏选的那一科。
  const initial = params.get("subject") || subject;
  // 这份表单里自己选过学科的话记下来；换了孩子就回到默认的那一科。
  const [choice, setChoice] = useState<{
    studentId: number;
    subject: string;
  } | null>(null);
  const picked =
    choice && choice.studentId === current?.id ? choice.subject : initial;
  // 列表记着它是哪个孩子的：换了孩子，旧名单先不显示，等新的取回来。
  const [state, setState] = useState<{
    studentId: number;
    papers: PaperSummary[];
  }>({
    studentId: 0,
    papers: [],
  });
  // 最上面那块汇总（各科现状、每一次考试、要你动手的卷子），同样记着是哪个孩子的。
  const [overview, setOverview] = useState<{
    studentId: number;
    found: PapersOverview;
  } | null>(null);
  // 汇总取不到不影响下面的名单和录卷子，所以不占页面顶上那条红条，只在它自己的位置说一声。
  const [failure, setFailure] = useState<{
    studentId: number;
    message: string;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pages, setPages] = useState<{ file: File; preview: string }[]>([]);
  const [fields, setFields] = useState({ title: "", exam_date: "" });
  const picker = useRef<HTMLInputElement>(null);
  // 还没还回去的预览地址。离开页面时一起还。
  const previews = useRef(new Set<string>());

  const studentId = current?.id;
  useEffect(() => {
    if (!studentId) return;
    api.papers
      .list(studentId)
      .then((papers) => setState({ studentId, papers }))
      .catch((reason) => setError(describeError(reason)));
    api.papers
      .overview(studentId)
      .then((found) => {
        setOverview({ studentId, found });
        setFailure(null);
      })
      .catch((reason) =>
        setFailure({ studentId, message: describeError(reason) }),
      );
  }, [studentId]);
  const papers = state.studentId === current?.id ? state.papers : [];
  const found =
    overview && overview.studentId === current?.id ? overview.found : null;
  const overviewError =
    !found && failure && failure.studentId === current?.id
      ? failure.message
      : "";

  // 离开页面时把预览用的地址还回去。
  useEffect(
    () => () => {
      for (const url of previews.current) URL.revokeObjectURL(url);
    },
    [],
  );

  function add(files: FileList | null | undefined) {
    if (!files) return;
    const fresh = Array.from(files).map((file) => {
      const preview = URL.createObjectURL(file);
      previews.current.add(preview);
      return { file, preview };
    });
    setPages((list) => [...list, ...fresh]);
    if (picker.current) picker.current.value = "";
  }

  function release(url: string) {
    URL.revokeObjectURL(url);
    previews.current.delete(url);
  }

  function move(at: number, direction: 1 | -1) {
    setPages((state) => {
      const to = at + direction;
      if (to < 0 || to >= state.length) return state;
      const next = [...state];
      [next[at], next[to]] = [next[to], next[at]];
      return next;
    });
  }

  function drop(at: number) {
    const entry = pages[at];
    if (!entry) return;
    release(entry.preview);
    setPages(pages.filter((_, position) => position !== at));
  }

  async function start() {
    if (!current || pages.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const ids: number[] = [];
      for (const entry of pages) {
        // 图片是一页，PDF 按页拆开，都按先后顺序排进去。
        const uploaded = await api.files.uploadPages(
          current.id,
          "paper_page",
          entry.file,
        );
        ids.push(...uploaded.pages.map((page) => page.id));
      }
      const view = await api.papers.create({
        student_id: current.id,
        artifact_ids: ids,
        subject: picked,
        title: fields.title.trim(),
        exam_date: fields.exam_date,
      });
      for (const entry of pages) release(entry.preview);
      navigate(`/papers/${view.paper.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="row between wrap">
        <h1 className="page-title">试卷</h1>
        {found && found.subjects.length > 0 && (
          <a className="button ghost" href="#paper-form">
            录一份卷子 ↓
          </a>
        )}
      </div>
      <p className="muted">
        把孩子考过的卷子录进去：一页拍一张，或者直接传整份
        PDF。孩子当时怎么做的、老师怎么批的，都比事后补做一遍更准。
        每一科的第一份卷子各有一份起点报告，哪一科的卷子就记在哪一科上。
      </p>
      {error && <p className="banner danger">{error}</p>}
      {found && <PapersOverviewPanel found={found} />}
      {!found && overviewError && (
        <p className="muted small exam-hint">
          各科的汇总这次没取到（{overviewError}）。刷新一下再试。
        </p>
      )}

      {papers.length > 0 && (
        <section className="cards">
          {papers.map((paper) => {
            // 录到一半断了的、报告没写完的，比“录入中”“已入库”更要紧，先说这个。
            const status = paper.report_pending
              ? { label: "报告没写完", className: "badge warn" }
              : paper.stalled
                ? { label: "没录完，接着录 →", className: "badge danger" }
                : (STATUS[paper.status] ?? STATUS.failed);
            const created = DATE.format(new Date(paper.created_at));
            return (
              <button
                key={paper.id}
                type="button"
                className="paper-card"
                onClick={() => navigate(`/papers/${paper.id}`)}
              >
                {paper.first_page_url ? (
                  <img
                    className="paper-face"
                    src={paper.first_page_url}
                    alt=""
                  />
                ) : (
                  <span className="paper-face blank">卷</span>
                )}
                <span className="paper-text">
                  <span className="row between">
                    <strong>{paper.title || "一份没起名字的卷子"}</strong>
                    <span className="row">
                      <span className="badge">
                        {subjectName(paper.subject)}
                      </span>
                      <span className={status.className}>{status.label}</span>
                    </span>
                  </span>
                  <span className="muted small">
                    {paper.exam_date
                      ? DATE.format(dateOfDay(paper.exam_date))
                      : created}
                    {paper.pages > 1 ? ` · ${paper.pages} 页` : ""}
                    {paper.score !== null
                      ? ` · ${paper.score} / ${paper.total_score ?? "？"} 分`
                      : ""}
                  </span>
                  {paper.items > 0 && (
                    <span className="row wrap small">
                      <span>{paper.items} 题</span>
                      <MarkBadge
                        mark="correct"
                        word={`对 ${paper.counts.correct}`}
                      />
                      {paper.counts.wrong > 0 && (
                        <MarkBadge
                          mark="wrong"
                          word={`错 ${paper.counts.wrong}`}
                        />
                      )}
                      {paper.counts.blank > 0 && (
                        <MarkBadge
                          mark="blank"
                          word={`没做 ${paper.counts.blank}`}
                        />
                      )}
                    </span>
                  )}
                  {paper.report_pending && (
                    <span className="small">
                      卷子和题都入库了，点进去把报告补上 →
                    </span>
                  )}
                  {paper.report_id && (
                    <span className="small">
                      {paper.report_kind === "baseline"
                        ? "起点报告"
                        : "考后复盘"}
                      已写好 →
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </section>
      )}

      {current ? (
        <section className="card" id="paper-form">
          <h2>录一份卷子</h2>
          <ol className="steps">
            <li>
              一页拍一张，拍正、拍清楚，孩子的作答和老师的批改都要在照片里。电子版的卷子直接传
              PDF，会自动按页拆开。
            </li>
            <li>按页序把照片或 PDF 加进来。一份卷子最多 16 页。</li>
            <li>系统读出来之后，你对着卷面核对一遍再入库。</li>
          </ol>
          <div className="stack">
            {pages.length > 0 && (
              <div className="page-strip">
                {pages.map((entry, at) => (
                  <div key={entry.preview} className="page-cell">
                    <img src={entry.preview} alt={`第 ${at + 1} 页`} />
                    <div className="row">
                      <span className="muted small">第 {at + 1} 页</span>
                      <button
                        type="button"
                        className="button ghost"
                        aria-label="往前挪一页"
                        disabled={at === 0}
                        onClick={() => move(at, -1)}
                      >
                        ←
                      </button>
                      <button
                        type="button"
                        className="button ghost"
                        aria-label="往后挪一页"
                        disabled={at === pages.length - 1}
                        onClick={() => move(at, 1)}
                      >
                        →
                      </button>
                      <button
                        type="button"
                        className="button ghost danger-text"
                        aria-label="去掉这一页"
                        onClick={() => drop(at)}
                      >
                        去掉
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <input
              ref={picker}
              type="file"
              accept="image/*,application/pdf,.pdf"
              multiple
              hidden
              onChange={(event) => add(event.target.files)}
            />
            <div className="row wrap">
              <button
                type="button"
                className="button"
                onClick={() => picker.current?.click()}
                disabled={busy || pages.length >= 16}
              >
                加照片或 PDF
              </button>
              <span className="muted small">
                {pages.length === 0
                  ? "照片或 PDF 都行，最多 16 页"
                  : `已经加了 ${pages.length} 页`}
              </span>
            </div>
            <div className="grid-2">
              <label className="field">
                <span>这是哪一科的卷子</span>
                <select
                  value={picked}
                  onChange={(event) =>
                    setChoice({
                      studentId: current.id,
                      subject: event.target.value,
                    })
                  }
                >
                  {current.subjects.map((id) => (
                    <option key={id} value={id}>
                      {subjectName(id)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>卷子叫什么（可不填，系统会从卷首读）</span>
                <input
                  value={fields.title}
                  maxLength={120}
                  placeholder={`例如：${current.grade_label.split("（")[0]}${subjectName(picked)}期中卷`}
                  onChange={(event) =>
                    setFields({ ...fields, title: event.target.value })
                  }
                />
              </label>
              <label className="field">
                <span>哪天考的（可不填）</span>
                <input
                  type="date"
                  value={fields.exam_date}
                  onChange={(event) =>
                    setFields({ ...fields, exam_date: event.target.value })
                  }
                />
              </label>
            </div>
            <div className="row">
              <button
                type="button"
                className="button primary"
                disabled={busy || pages.length === 0}
                onClick={start}
              >
                {busy ? "正在上传…" : "开始录入"}
              </button>
              <span className="muted">
                {current.nickname || current.name}
                {current.share_questions
                  ? "：核对过的题目会放进公共题库，另一个孩子也能练到；作答不会。"
                  : "：卷子上的题只留在自己的档案里。"}
              </span>
            </div>
          </div>
        </section>
      ) : (
        <section className="card">
          <p className="muted">先给孩子建一份档案，再录卷子。</p>
        </section>
      )}
    </>
  );
}
