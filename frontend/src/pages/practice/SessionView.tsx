// 作者: Niles Yang，商用必究
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../../api";
import { useBoot } from "../../boot";
import { useStudent } from "../../student";
import { TurnView } from "../../components/TalkLog";
import {
  clock,
  moment,
  RUN_LABELS,
  STATUS_LABELS,
  STEP_LABELS,
  tierLabel,
} from "../../labels";
import type { Item, PaperItemState, RunView, Thought, Turn } from "../../types";
import ExploreCard from "./ExploreCard";
import { ChatFigure, FigureLightbox, FigureWaiting } from "./ChatFigure";
import { figureClicked, withFigures, type FigureState } from "./figureFlow";
import QuestionCard from "./QuestionCard";
import SummaryCard from "./SummaryCard";
import ThinkingBlock from "./ThinkingBlock";
import { awaitingCoach, useSession, working } from "./useSession";

export default function SessionView({
  id,
  embedded = false,
}: {
  id: number;
  /** 摆在解题辅导的工作区里（上头那排标签管着去哪儿）：左上角那个“先离开”不再要。 */
  embedded?: boolean;
}) {
  const { view, fetchedAt, error, setError, acting, act, refresh } =
    useSession(id);
  const boot = useBoot();
  // 档位的名字照这次练习所属的那一科说。
  const subject = view?.session.subject ?? "";
  const tiers =
    boot?.subjects.find((item) => item.id === subject)?.difficulty_tiers ?? [];
  const { current, choose } = useStudent();
  const [runs, setRuns] = useState(false);
  const [names, setNames] = useState<Record<string, string>>({});
  const [now, setNow] = useState(0);
  // 点开看的大图：null 是没点开；别的值是先看哪一张（question 是题目图，数字是解答图画到第几步）。
  const [big, setBig] = useState<FigureState | null>(null);
  const openFigure = useCallback((state: FigureState) => setBig(state), []);
  const closeFigure = useCallback(() => setBig(null), []);

  // 小结里档位的变化只带知识点编号，名字从这一科的知识地图里查。
  useEffect(() => {
    if (!subject) return;
    api.kb
      .tree(subject)
      .then((tree) => {
        const table: Record<string, string> = {};
        for (const grade of tree) {
          for (const chapter of grade.chapters) {
            for (const point of chapter.points) table[point.id] = point.name;
          }
        }
        setNames(table);
      })
      .catch(() => {
        // 查不到名字就显示编号。
      });
  }, [subject]);

  // 计时：两次取状态之间，界面自己往前走。
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  // 打开的是别的孩子还在进行的一次练习：侧栏跟着切到他。讲评是从卷子页开的，卷子不挑人。
  const whose = view?.student.id ?? null;
  const over = view?.session.status === "ended";
  useEffect(() => {
    if (whose !== null && !over && current && current.id !== whose)
      choose(whose);
  }, [whose, over, current, choose]);

  if (!view) {
    return (
      <>
        <h1 className="page-title">练习</h1>
        {error ? (
          <p className="banner danger">{error}</p>
        ) : (
          <p className="muted">正在打开这次练习……</p>
        )}
        <Link className="button" to="/today">
          回到今天
        </Link>
      </>
    );
  }

  const { session, student, item } = view;
  const ended = session.status === "ended";
  // 带着自己的题来的，是解题辅导；一道一道做错题变式题的，是错题复习；其余是练习。
  const helping = session.mode === "photo";
  const reviewing = session.mode === "review";
  const diagnosing = session.mode === "diagnose";
  // 一道一道讲考过的卷子上没拿到分的题，是试卷讲评。
  const onPaper = session.mode === "paper";
  // 带着一个想知道“为什么”的问题来聊，没有题目，是课外探索。
  const exploring = session.mode === "explore";
  // 把几个知识点串在一道题里出的，是组合题。
  const combining = session.mode === "coach" && session.kp_ids.length > 1;
  // 几节的内容混着出、题卡上不说是哪一节的，是混合盲测。
  const mixing = session.mode === "mix";
  // 左上角那个按钮回哪儿去：这次是从哪儿来的，就回哪儿。练习回“今日”（挑知识点的地方在那里）。
  // 还没结束的写“先离开”，告诉人回来还能接着练；已经结束了的写“返回”。
  const tick = now === 0 ? fetchedAt : now; // 第一次跳动之前，以取到状态的那一刻为准
  const elapsed = ended
    ? session.elapsed_seconds
    : session.elapsed_seconds + Math.floor((tick - fetchedAt) / 1000);

  async function finish() {
    const question = diagnosing
      ? "现在就结束这次诊断吗？做过的会记下来。"
      : reviewing
        ? "现在就结束这次复习吗？做过的会记下来。"
        : mixing
          ? "现在就结束这次盲测吗？做过的会记下来。"
          : onPaper
            ? "现在就结束这次讲评吗？讲过的会记下来，没讲的下次接着讲。"
            : helping
              ? "现在就结束这次辅导吗？谈过的会记下来。"
              : exploring
                ? "现在就结束这次探索吗？聊过的会记下来。"
                : "现在就结束这次练习吗？做过的小结会记下来。";
    if (!window.confirm(question)) return;
    try {
      await api.sessions.end(session.id);
      setError(null);
    } catch (reason) {
      setError(describeError(reason));
    }
    await refresh();
  }

  /** 点开探索里的一条材料：后端再验一遍链接、记一笔。记不上也不耽误看。 */
  async function openPick(index: number) {
    if (!session.explore) return;
    try {
      await api.explore.open(session.explore.id, index);
    } catch {
      // 链接是新打开的标签页，这里记不上就算了。
    }
    await refresh();
  }

  async function resume() {
    try {
      await api.sessions.resume(session.id);
      setError(null);
    } catch (reason) {
      setError(describeError(reason));
    }
    await refresh();
  }

  const busy = working(view) || acting;
  const thinking = awaitingCoach(view) || acting;
  // 诊断是在测孩子自己会不会：教练不出声，说话的地方也就关着。
  const cannotTalk =
    session.status === "waiting"
      ? "先看一下确认卡"
      : diagnosing
        ? "诊断里教练不说话：会就做出来，不会就空着交"
        : busy
          ? `${student.coach_name}正在忙，稍等一下`
          : thinking
            ? `${student.coach_name}在想……`
            : "";

  return (
    <div className="session">
      <header className="session-bar">
        {!embedded && (
          <Link
            className="button ghost"
            to={
              onPaper && session.paper
                ? `/papers/${session.paper.paper_id}`
                : helping
                  ? "/coach"
                  : reviewing
                    ? "/mistakes"
                    : diagnosing
                      ? "/today"
                      : exploring
                        ? "/coach?tab=explore"
                        : "/today"
            }
            title={
              ended
                ? "这次已经结束了"
                : onPaper
                  ? "讲评不会结束，回来还能接着讲"
                  : helping
                    ? "辅导不会结束，回来还能接着问"
                    : reviewing
                      ? "复习不会结束，回来还能接着做"
                      : diagnosing
                        ? "诊断不会结束，回来还能接着做"
                        : exploring
                          ? "探索不会结束，回来还能接着聊"
                          : "练习不会结束，回来还能接着练"
            }
          >
            {ended ? "返回" : "先离开"}
          </Link>
        )}
        <div className="session-title">
          <span className="who-avatar">{student.avatar}</span>
          <strong>{student.coach_name}</strong>
          {reviewing && <span className="badge primary">错题复习</span>}
          {combining && <span className="badge primary">组合题</span>}
          {diagnosing && <span className="badge primary">补漏诊断</span>}
          {onPaper && <span className="badge primary">试卷讲评</span>}
          {exploring && <span className="badge primary">课外探索</span>}
          {mixing && <span className="badge primary">混合盲测</span>}
          {/* 结束以后不再说“第几题、后面还有几个”：那只在做着的时候有意义。 */}
          {item && !ended && (
            <span className="badge muted">
              {reviewing && session.reviews
                ? `第 ${session.reviews.index} 道${
                    session.reviews.left > 0
                      ? `，后面还有 ${session.reviews.left} 道`
                      : ""
                  }`
                : mixing && session.mix
                  ? `第 ${session.mix.index} 道，一共 ${session.mix.total} 道`
                  : diagnosing && session.diagnosis
                    ? `第 ${session.diagnosis.index} 个知识点${
                        session.diagnosis.left > 0
                          ? `，后面还有 ${session.diagnosis.left} 个`
                          : ""
                      }`
                    : onPaper && session.paper
                      ? `讲评第 ${session.paper.index} 道${
                          session.paper.left > 0
                            ? `，后面还有 ${session.paper.left} 道`
                            : ""
                        }`
                      : `第 ${item.position} 题`}{" "}
              · {tierLabel(tiers, item.tier)}
            </span>
          )}
          {item && !ended && item.kp_names.length > 0 && (
            <span className="muted small">{item.kp_names.join("、")}</span>
          )}
        </div>
        <div className="row">
          <span className="clock" title="已经练了多久">
            {clock(elapsed)}
          </span>
          <button
            type="button"
            className="button ghost"
            onClick={() => setRuns(!runs)}
          >
            运行记录
          </button>
          {!ended && (
            <button
              type="button"
              className="button"
              onClick={() => void finish()}
            >
              {diagnosing
                ? "结束诊断"
                : reviewing
                  ? "结束复习"
                  : mixing
                    ? "结束盲测"
                    : onPaper
                      ? "结束讲评"
                      : helping
                        ? "结束辅导"
                        : exploring
                          ? "聊完了"
                          : "结束练习"}
            </button>
          )}
        </div>
      </header>

      {error && (
        <p className="banner danger">
          {error}
          <button
            type="button"
            className="button ghost"
            onClick={() => setError(null)}
          >
            知道了
          </button>
        </p>
      )}

      {session.status === "paused" && (
        <section className="card">
          <div className="row between wrap">
            <p>
              {diagnosing
                ? "诊断"
                : reviewing
                  ? "复习"
                  : mixing
                    ? "盲测"
                    : onPaper
                      ? "讲评"
                      : exploring
                        ? "探索"
                        : helping
                          ? "辅导"
                          : "练习"}
              暂停着。想继续了就点一下。
            </p>
            <button
              type="button"
              className="button primary"
              onClick={() => void resume()}
            >
              {exploring ? "接着聊" : helping ? "接着问" : "继续练"}
            </button>
          </div>
        </section>
      )}

      {ended ? (
        <SummaryCard
          view={view}
          tiers={tiers}
          names={names}
          helping={helping}
          reviewing={reviewing}
          diagnosing={diagnosing}
          onPaper={onPaper}
          exploring={exploring}
          startedAt={moment(session.started_at)}
        />
      ) : (
        <div className="session-grid">
          <section className="talk">
            {/* 讲评：清单摆在最上面，看得出讲到哪、还剩几道。 */}
            {onPaper && session.paper && (
              <ReviewList
                title={session.paper.title}
                list={session.paper.list}
              />
            )}
            {/* 图贴着讲到它的那句话摆进对话里：题目图跟在教练第一句话后面，提示的图跟在提示后面。 */}
            <Transcript
              turns={view.turns}
              coachName={student.coach_name}
              thinking={thinking}
              thoughts={view.thinking ?? []}
              figure={item?.figure ?? null}
              itemId={item?.id ?? null}
              onOpen={openFigure}
            />
            <Composer
              disabled={cannotTalk !== ""}
              why={cannotTalk}
              placeholder={
                exploring
                  ? "说说你的想法，或者接着问"
                  : "跟教练说点什么，比如“第二步我不太明白”"
              }
              onSend={async (message) =>
                (await act({ action: "say", text: message })) !== null
              }
              // 图在对话里往上翻才看得到：输入框旁边常留一个入口，随时点开看大的。
              // 只要解答图的（照片里本来就有图）：还没要到提示就没有可看的图，底图不单独摆。
              onFigure={
                item?.figure?.state === "ready" &&
                !(
                  item.figure.need === "solution" &&
                  !item.viewed_solution &&
                  item.figure.shown === 0
                )
                  ? () => {
                      const held = item.figure;
                      if (!held) return;
                      // 看过解答的是完整的图；没看过的，是他要到的最后一级提示画到的那一步。
                      const last = item.viewed_solution
                        ? held.notes.length
                        : held.shown;
                      openFigure(last > 0 ? last : "question");
                    }
                  : null
              }
            />
          </section>
          <div className="side">
            {/* 探索没有题目卡：那块地方放他问的问题和可以看的材料。 */}
            {exploring ? (
              <ExploreCard
                session={session}
                onOpen={(index) => void openPick(index)}
              />
            ) : (
              <QuestionCard
                view={view}
                act={act}
                acting={acting}
                tiers={tiers}
              />
            )}
          </div>
        </div>
      )}

      {runs && <RunPanel runs={view.runs} onClose={() => setRuns(false)} />}
      {/* 点开的大图：盖住整页，能一步一步看加了什么线。换了题或者图没了，它自己关掉。 */}
      {big !== null && item?.figure?.state === "ready" && (
        <FigureLightbox
          figure={item.figure}
          at={big}
          onPick={openFigure}
          onClose={closeFigure}
        />
      )}
    </div>
  );
}

function Transcript({
  turns,
  coachName,
  thinking,
  thoughts,
  figure,
  itemId,
  onOpen,
}: {
  turns: Turn[];
  coachName: string;
  thinking: boolean;
  // 此刻谁在想、想到哪了：缩略的一块摆在对话末尾，点开才看（见 ThinkingBlock）。
  thoughts: Thought[];
  // 手上这道题的图：贴着讲到它的那句话摆进对话里（见 ChatFigure 的 withFigures）。
  figure: NonNullable<Item["figure"]> | null;
  itemId: number | null;
  onOpen: (state: FigureState) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  // 对话区这会儿是不是贴着底的。
  const atBottom = useRef(true);
  const rows = withFigures(turns, figure, itemId);

  // 来了新话就滚到最下面，学生不用自己找。
  useEffect(() => {
    const element = box.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [turns.length, thinking, thoughts.length]);

  // 图是加载进来才撑开高度的：原来贴着底的还贴着底，新来的这张图整个露出来；
  // 他自己往上翻着看的，不动。
  function figureShown() {
    const element = box.current;
    if (element && atBottom.current) element.scrollTop = element.scrollHeight;
  }

  return (
    <div
      className="transcript"
      ref={box}
      onScroll={(event) => {
        const element = event.currentTarget;
        atBottom.current =
          element.scrollHeight - element.scrollTop - element.clientHeight < 24;
      }}
      // 参考解答里一步一张的图：点一下盖住整页看大的。
      onClick={(event) => figure && figureClicked(event, figure, onOpen)}
    >
      {turns.length === 0 && (
        <p className="note-line">{coachName}正在想第一句话……</p>
      )}
      {rows.map((row) => {
        if (row.kind === "turn")
          return (
            <TurnView
              key={row.turn.seq}
              turn={row.turn}
              coachName={coachName}
            />
          );
        if (!figure) return null;
        if (row.kind === "waiting") return <FigureWaiting key={row.key} />;
        return (
          <ChatFigure
            key={row.key}
            figure={figure}
            state={row.state}
            from={row.from}
            onOpen={() => onOpen(row.state)}
            onShown={figureShown}
          />
        );
      })}
      {/* 模型在想的那几位（解题员、教练）：缩略的一块，看得出它在动；点开才看它想到哪了。 */}
      {thoughts.map((thought, at) => (
        <ThinkingBlock
          key={`${thought.role}:${thought.task}:${at}`}
          thought={thought}
        />
      ))}
      {thinking && (
        <p className="note-line thinking">
          <span className="dots" aria-hidden />
          {coachName}在想……
        </p>
      )}
    </div>
  );
}

const STATE_WORDS: Record<PaperItemState, string> = {
  pending: "还没讲",
  current: "正在讲",
  explained: "讲完了",
  skipped: "跳过了",
  left: "讲了一半",
};

/** 讲评的清单：每道题讲到哪了。合起来只占一行。 */
function ReviewList({
  title,
  list,
}: {
  title: string;
  list: { number: string; state: PaperItemState }[];
}) {
  const left = list.filter((row) => row.state === "pending").length;
  return (
    <details className="review-list">
      <summary>
        <strong>《{title}》</strong> 一共 {list.length} 道，还剩 {left} 道
      </summary>
      <ol>
        {list.map((row) => (
          <li key={row.number} className={row.state}>
            <span>第 {row.number} 题</span>
            <span className="muted small">{STATE_WORDS[row.state]}</span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function Composer({
  disabled,
  why,
  placeholder,
  onSend,
  onFigure,
}: {
  disabled: boolean;
  why: string;
  placeholder: string;
  onSend: (message: string) => Promise<boolean>;
  // 这道题有图的时候，输入框旁边留一个看图的入口；没有图是 null。
  onFigure: (() => void) | null;
}) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);

  async function send(event: FormEvent) {
    event.preventDefault();
    const message = text.trim();
    if (!message || disabled || sending) return;
    setSending(true);
    try {
      if (await onSend(message)) setText("");
    } finally {
      setSending(false);
    }
  }

  return (
    <form className="composer" onSubmit={(event) => void send(event)}>
      {onFigure && (
        <button
          type="button"
          className="button"
          title="看这道题的图（大图里能一步一步看加了什么线）"
          onClick={onFigure}
        >
          📐 看图
        </button>
      )}
      <textarea
        rows={2}
        value={text}
        placeholder={disabled ? why : placeholder}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            void send(event);
          }
        }}
      />
      <button
        className="button primary"
        type="submit"
        disabled={disabled || sending || text.trim() === ""}
      >
        发送
      </button>
    </form>
  );
}

function RunPanel({ runs, onClose }: { runs: RunView[]; onClose: () => void }) {
  const newest = runs.slice().reverse();

  function badge(status: string) {
    const kind =
      status === "failed" ? "danger" : status === "done" ? "ok" : "muted";
    return (
      <span className={`badge ${kind}`}>{STATUS_LABELS[status] ?? status}</span>
    );
  }

  return (
    <aside className="drawer">
      <div className="row between">
        <h2>运行记录</h2>
        <button type="button" className="button ghost" onClick={onClose}>
          收起
        </button>
      </div>
      <p className="muted small">
        每件事在后台走到哪一步了。卡住或者出错，这里最先看得见。
      </p>
      {newest.length === 0 && <p className="muted">还没有记录。</p>}
      <ol className="runs">
        {newest.map((run) => (
          <li key={run.id} className="run">
            <div className="row between">
              <strong>{RUN_LABELS[run.kind] ?? run.kind}</strong>
              {badge(run.status)}
            </div>
            {run.error && <pre>{run.error}</pre>}
            <ol className="run-steps">
              {run.steps.map((step) => (
                <li key={step.name} className={step.status}>
                  {STEP_LABELS[step.name] ?? step.name}
                  <span className="muted small">
                    {" "}
                    {STATUS_LABELS[step.status] ?? step.status}
                  </span>
                </li>
              ))}
            </ol>
          </li>
        ))}
      </ol>
    </aside>
  );
}
