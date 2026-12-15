// 作者: Niles Yang，商用必究
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, describeError } from "../../api";
import RichText from "../../components/RichText";
import Spinner from "../../components/Spinner";
import { moment } from "../../labels";
import { useStudent } from "../../student";
import type { Mark, PaperItemView, PaperView } from "../../types";
import MarkBadge from "./Marks";
import PaperConfirm from "./PaperConfirm";
import PaperReview from "./PaperReview";
import RubricCard from "./RubricCard";
import SolutionEditor, { type SolutionInput } from "./SolutionEditor";
import { usePaper } from "./usePaper";

const STAGE_NOTES: Record<string, string> = {
  read: "录入员在认卷面上的题、孩子的作答和老师的记号。",
  prepare:
    "每一道题都要挂知识点、解出参考答案，再定对错。题多的卷子要等两三分钟，可以先去干别的。",
  store: "把核对过的卷子记进档案：错题进错题本，题目进题库。",
  diagnose: "诊断员在看这份卷子，判断各知识点稳不稳。",
};

function Working({ view }: { view: PaperView }) {
  const progress = view.progress;
  const unit = view.stage === "read" ? "页" : "道";
  return (
    <section className="card">
      <h2>
        {view.stage_word}
        {progress && progress.total > 0
          ? `：第 ${progress.done} / ${progress.total} ${unit}`
          : "…"}
      </h2>
      {progress && progress.total > 0 && (
        <div className="bar" aria-hidden>
          <span
            style={{ width: `${(progress.done / progress.total) * 100}%` }}
          />
        </div>
      )}
      <Spinner>{STAGE_NOTES[view.stage] ?? "处理这份卷子…"}</Spinner>
      <p className="muted small">
        这一步在后台跑，离开这个页面也不会停。回来看结果就行。
      </p>
    </section>
  );
}

function Stalled({
  view,
  acting,
  run,
  setError,
}: {
  view: PaperView;
  acting: boolean;
  run: (work: () => Promise<PaperView>) => Promise<PaperView | null>;
  setError: (message: string | null) => void;
}) {
  async function discard() {
    if (!window.confirm("扔掉这份卷子？页面照片一起删掉，录入过的东西不保留。"))
      return;
    try {
      await api.papers.remove(view.paper.id);
      window.location.assign("/papers");
    } catch (reason) {
      setError(describeError(reason));
    }
  }
  return (
    <section className="card">
      {view.error && <p className="banner danger">{view.error}</p>}
      <div className="row wrap">
        {view.can_reread && (
          <button
            type="button"
            className="button primary"
            disabled={acting}
            onClick={() => run(() => api.papers.intake(view.paper.id, true))}
          >
            重新读一遍
          </button>
        )}
        {view.can_resume && (
          <button
            type="button"
            className="button primary"
            disabled={acting}
            onClick={() => run(() => api.papers.intake(view.paper.id))}
          >
            接着录入
          </button>
        )}
        <button
          type="button"
          className="button ghost danger-text"
          onClick={discard}
        >
          删掉这份卷子
        </button>
      </div>
      <p className="muted small">
        读不出来多半是照片不清楚：光线足一点、拍正一点、一页一张，再试一次。
      </p>
    </section>
  );
}

function ItemCard({
  item,
  open,
  word,
  paperId,
  onCorrect,
  onSolve,
  onRevise,
}: {
  item: PaperItemView;
  open: boolean;
  word: boolean;
  paperId: number;
  // 入库的卷子才有：改这道题的参考解答。
  onCorrect?: (input: SolutionInput) => Promise<PaperView | null>;
  onSolve?: (itemId: number) => Promise<PaperView | null>;
  // 按采分点批过的题才有：改一稿再交以后把卷子重新取一遍。
  onRevise?: () => Promise<void>;
}) {
  return (
    <details className="paper-item" open={open}>
      <summary>
        <span className="row wrap">
          <strong>第 {item.number} 题</strong>
          {word && <MarkBadge mark={item.mark} word={item.mark_word} />}
          <span className="muted">
            {item.kp_names.length > 0 ? item.kp_names.join("、") : "没挂知识点"}{" "}
            · {item.tier_name}
          </span>
        </span>
      </summary>
      <div className="item-grid">
        <div className="item-side">
          {item.crop_url ? (
            <img
              className="crop"
              src={item.crop_url}
              alt={`第 ${item.number} 题在卷面上`}
            />
          ) : (
            <p className="muted small">在第 {item.page} 页上，没有裁图。</p>
          )}
        </div>
        <div className="stack compact">
          <div>
            <span className="muted small">题目</span>
            <RichText
              text={[
                item.stem,
                ...item.options.map(
                  (option, at) => `${"ABCDEFGH"[at]}. ${option}`,
                ),
              ].join("\n")}
            />
            {item.figure_note && (
              <div className="muted small">
                配图：
                <RichText text={item.figure_note} />
              </div>
            )}
          </div>
          <div>
            <span className="muted small">孩子在卷面上写的</span>
            {item.student_answer ? (
              <RichText text={item.student_answer} />
            ) : (
              <p className="muted">（没写）</p>
            )}
          </div>
          {(item.teacher_comment ||
            item.score_full !== null ||
            item.score_got !== null) && (
            <p>
              <span className="muted small">老师的批改：</span>
              {[
                item.teacher_comment,
                item.score_got !== null ? `得 ${item.score_got} 分` : "",
                item.score_full !== null ? `满分 ${item.score_full} 分` : "",
              ]
                .filter(Boolean)
                .join("，") || "卷面上没有记号"}
            </p>
          )}
          {item.error_name && (
            <p>
              <span className="muted small">错因：</span>
              {item.error_name}
              {item.first_error_step
                ? `，第 ${item.first_error_step} 步先出错`
                : ""}
            </p>
          )}
          {item.solution_steps.length > 0 ? (
            <div>
              <span className="muted small">参考解答（核对过的）</span>
              {item.key_idea && (
                <div>
                  关键思路：
                  <RichText text={item.key_idea} />
                </div>
              )}
              <ol>
                {item.solution_steps.map((step, at) => (
                  <li key={at}>
                    <RichText text={step} />
                  </li>
                ))}
              </ol>
              {item.final_answer && <p>最终答案：</p>}
              {item.final_answer && <RichText text={item.final_answer} />}
            </div>
          ) : item.mark === "correct" && onSolve ? (
            <p className="muted small">
              这道题老师判对了，录入时先没解。{" "}
              <button
                type="button"
                className="button ghost"
                onClick={() => void onSolve(item.id)}
              >
                解出来
              </button>{" "}
              （约半分钟）
            </p>
          ) : (
            <p className="muted small">这道题没有参考解答。</p>
          )}
          {onCorrect && <SolutionEditor item={item} onSave={onCorrect} />}
          {onCorrect && onRevise && item.rubric && (
            <RubricCard item={item} paperId={paperId} onDone={onRevise} />
          )}
        </div>
      </div>
    </details>
  );
}

function PaperReady({
  view,
  run,
  acting,
  refresh,
}: {
  view: PaperView;
  run: (work: () => Promise<PaperView>) => Promise<PaperView | null>;
  acting: boolean;
  // 改一稿再交（升格）回的不是卷子的全貌：交完了把卷子重新取一遍。
  refresh: () => Promise<void>;
}) {
  const [search] = useSearchParams();
  const focus = Number(search.get("item")) || null;
  const paper = view.paper;
  const counts: Record<Mark, number> = {
    correct: 0,
    wrong: 0,
    partial: 0,
    blank: 0,
    none: 0,
  };
  for (const item of view.items) counts[item.mark] += 1;
  // 一份空白的卷子（电子版，孩子没做过）：只收了题目，不说“没做”，也不提错题本。
  const blank =
    view.items.length > 0 && view.items.every((item) => item.mark === "blank");

  return (
    <>
      {!blank && (
        <div className="row stats">
          <div className="stat">
            <strong>{view.items.length}</strong> 道题
          </div>
          <div className="stat">
            <strong>{counts.correct}</strong> 做对
          </div>
          <div className="stat">
            <strong>{counts.partial}</strong> 部分对
          </div>
          <div className="stat">
            <strong>{counts.wrong}</strong> 做错
          </div>
          <div className="stat">
            <strong>{counts.blank}</strong> 没做
          </div>
          {counts.none > 0 && (
            <div className="stat">
              <strong>{counts.none}</strong> 没判
            </div>
          )}
          {paper.score !== null && (
            <div className="stat">
              <strong>{paper.score}</strong> / {paper.total_score ?? "？"} 分
            </div>
          )}
        </div>
      )}

      {/* 入了库、报告还没出来：正在写就等着；写了一半断了的，给个按钮补上。 */}
      {!blank && !view.report && (
        <section className="card">
          {view.busy ? (
            <Spinner>
              正在写报告，一般一分钟以内。离开这个页面也不会停。
            </Spinner>
          ) : view.can_resume ? (
            <>
              <p className="banner warn">{view.error}</p>
              <div className="row wrap">
                <button
                  type="button"
                  className="button primary"
                  disabled={acting}
                  onClick={() => run(() => api.papers.intake(paper.id))}
                >
                  接着写报告
                </button>
                <span className="muted small">
                  卷子和题都已经入库了，只差报告。
                </span>
              </div>
            </>
          ) : (
            <p className="muted small">
              这份卷子上的题没有挂知识点，所以没有写报告。
            </p>
          )}
        </section>
      )}

      {view.report && (
        <section className="card">
          <div className="row between wrap">
            <div>
              <h2>{view.report.title}写好了</h2>
              <p className="muted">每一条结论都能点回卷子上的原题。</p>
            </div>
            <Link className="button primary" to={`/reports/${view.report.id}`}>
              看{view.report.title}
            </Link>
          </div>
        </section>
      )}

      {!blank && <PaperReview view={view} />}

      <section className="card">
        <h2>卷子上的题</h2>
        <p className="muted small">
          {blank
            ? "这些题目已经记在这份卷子里，以后练习、复习和讲评都用得上。"
            : "做错、部分对、没做的题已经进了错题本，会按天安排重做。"}
          {!blank && (
            <>
              {" "}
              <Link className="link" to="/mistakes">
                去错题本看看
              </Link>
            </>
          )}
        </p>
        {view.items.map((item) => (
          <ItemCard
            key={item.id}
            item={item}
            open={item.id === focus}
            word={!blank}
            paperId={paper.id}
            onCorrect={(input) =>
              run(() => api.papers.correctSolution(paper.id, item.id, input))
            }
            onSolve={(itemId) => run(() => api.papers.solve(paper.id, itemId))}
            onRevise={refresh}
          />
        ))}
      </section>
    </>
  );
}

export default function PaperPage() {
  const { id } = useParams();
  // 按编号绑定：换到另一份卷子，页面里的状态从头来。
  return <PaperSheet key={id ?? "0"} id={Number(id)} />;
}

function PaperSheet({ id }: { id: number }) {
  const { view, error, setError, acting, run, refresh } = usePaper(id);
  const { subjectName } = useStudent();
  const back = (
    <Link className="link" to="/papers">
      ← 所有的卷子
    </Link>
  );

  if (!view) {
    return (
      <>
        <h1 className="page-title">试卷</h1>
        {error ? (
          <>
            <p className="banner danger">{error}</p>
            {back}
          </>
        ) : (
          <Spinner>在取这份卷子…</Spinner>
        )}
      </>
    );
  }

  const paper = view.paper;
  return (
    <>
      <div className="row between wrap">
        <div>
          <h1 className="page-title">
            {paper.title || "一份没起名字的卷子"}{" "}
            <span className="badge">{subjectName(paper.subject)}</span>
          </h1>
          <p className="muted">
            {view.student.nickname || view.student.name} ·{" "}
            {view.student.grade_label} · {paper.exam_date || "考试日期没填"} ·
            录入于 {moment(paper.created_at)}
          </p>
        </div>
        {back}
      </div>
      {error && <p className="banner danger">{error}</p>}
      {paper.note && <p className="banner info">{paper.note}</p>}
      {paper.status === "confirming" &&
        (view.draft && view.confirmation ? (
          <PaperConfirm
            key={view.confirmation.id}
            view={view}
            acting={acting}
            run={run}
          />
        ) : (
          <Spinner>在取核对用的稿子…</Spinner>
        ))}
      {paper.status === "importing" &&
        (view.busy ? (
          <Working view={view} />
        ) : (
          <Stalled view={view} acting={acting} run={run} setError={setError} />
        ))}
      {paper.status === "ready" && (
        <PaperReady view={view} run={run} acting={acting} refresh={refresh} />
      )}
      {paper.status === "failed" && (
        <Stalled view={view} acting={acting} run={run} setError={setError} />
      )}
    </>
  );
}
