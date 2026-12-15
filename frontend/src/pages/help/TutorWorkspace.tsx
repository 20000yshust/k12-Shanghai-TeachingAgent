// 作者: Niles Yang，商用必究
import { useEffect, useState, useSyncExternalStore } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, describeError } from "../../api";
import { clock } from "../../labels";
import { useStudent } from "../../student";
import type { SessionView as SessionState, TutorTab } from "../../types";
import SessionView from "../practice/SessionView";
import { liveSession, subscribeSessions } from "../practice/useSession";
import { HelpStart } from "./HelpPage";

/** 上回在这个工作区里开着的是哪一道：下次进来（地址上只写着 /tutor）先送回它那儿。 */
const LAST = "tutor:last";

/** 标签上是“等着他”的几种（等他确认、等他回话，图也画好了）：这几种时候不用一秒一秒地取。 */
function resting(tab: TutorTab): boolean {
  if (tab.stage === "confirming" || tab.stage === "ended") return true;
  return (
    (tab.stage === "ready" || tab.stage === "done") &&
    tab.awaiting &&
    tab.figure !== "drawing"
  );
}

/** 标签上的小标：这道题走到哪了、谁在等谁。seconds 是此刻谁在想、已经想了几秒。 */
function tabMark(
  tab: TutorTab,
  seconds: number,
): { text: string; tone: "busy" | "wait" | "idle" } {
  switch (tab.stage) {
    case "reading":
      return { text: "读题中", tone: "busy" };
    case "confirming":
      return { text: "等你确认", tone: "wait" };
    case "solving":
      return { text: `解题中 ${clock(seconds)}`, tone: "busy" };
    case "greeting":
      return { text: "教练在准备", tone: "busy" };
    case "grading":
      return { text: "批改中", tone: "busy" };
    case "ended":
      return { text: "已结束", tone: "idle" };
    default:
      break;
  }
  // 可以讲了（或者做完了）：在等他回话，还是他刚说了话、教练在想。
  const drawing = tab.figure === "drawing" ? " · 配图中" : "";
  return tab.awaiting
    ? { text: `等你回话${drawing}`, tone: "wait" }
    : { text: `教练在想${drawing}`, tone: "busy" };
}

/** 选中的那道：对话页手上的状态比标签新（他刚发了话、教练立刻开始想），照它改标签上的小标。 */
function liveTab(tab: TutorTab, view: SessionState | null): TutorTab {
  if (!view) return tab;
  const item = view.item;
  const tasks = (view.thinking ?? []).map((thought) => thought.task);
  let stage = tab.stage;
  if (view.session.status === "ended") stage = "ended";
  else if (view.session.status === "waiting" || item?.status === "confirming")
    stage = "confirming";
  else if (item?.status === "grading") stage = "grading";
  else if (view.busy || item?.status === "preparing") {
    // 读题、解题在走；题解出来了、教练还没开口，是教练在说第一句话。
    stage = tasks.includes("solver")
      ? "solving"
      : item?.status === "preparing"
        ? tab.stage === "solving"
          ? "solving"
          : "reading"
        : "greeting";
  } else stage = tab.stage === "done" ? "done" : "ready";
  const said = view.turns.filter((turn) => turn.speaker !== "system").at(-1);
  const drawing =
    item?.figure?.state === "drawing" ||
    tasks.includes("draftsman") ||
    tasks.includes("figure_check");
  return {
    ...tab,
    stage,
    awaiting: said?.speaker === "coach",
    figure: drawing ? "drawing" : null,
    seconds:
      tab.seconds ??
      Math.max(0, ...(view.thinking ?? []).map((thought) => thought.seconds)),
  };
}

/**
 * 解题辅导的工作区：上头一排标签，一道题一个；下面是开着的那道（还是原来的对话页）。
 * 解题员想一道题要好几分钟：等着的时候点“＋ 录一道题”再去录一道，几道各走各的，谁也不耽搁谁。
 * 关标签就是结束这道题的辅导。地址：/tutor/new 是录题，/tutor/编号是开着的那一道。
 */
export default function TutorWorkspace() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { current, subject, ready } = useStudent();
  const studentId = current?.id ?? null;
  // 取到的标签是哪个孩子的：换了孩子，没重新取到之前当没有（见下面 tabs 的算法）。
  const [pulled, setPulled] = useState<{
    for: number;
    tabs: TutorTab[];
  } | null>(null);
  // 标签是什么时候取到的：两次取状态之间，标签上的计时自己往前走。
  const [fetchedAt, setFetchedAt] = useState(0);
  const [now, setNow] = useState(0);
  // 已经点了结束、后台还在收尾的：标签上先收掉。
  const [closing, setClosing] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);

  // 标签：隔几秒取一回。有题在读、在解、教练在想的时候取得勤一点，进度和计时才跟得上。
  useEffect(() => {
    if (studentId === null) return;
    let stop = false;
    const pull = async () => {
      let quick = false;
      try {
        const next = await api.help.tabs(studentId);
        if (stop) return;
        quick = next.some((tab) => !resting(tab));
        setPulled({ for: studentId, tabs: next });
        setFetchedAt(Date.now());
        setClosing((ids) =>
          ids.filter((one) => next.some((tab) => tab.id === one)),
        );
      } catch {
        // 这一回没取到：照旧摆着上一回的，下一回再试。
      }
      if (!stop) window.setTimeout(pull, quick ? 1000 : 3000);
    };
    void pull();
    return () => {
      stop = true;
    };
  }, [studentId]);

  // 计时：两次取标签之间，界面自己往前走。
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const tabs = pulled !== null && pulled.for === studentId ? pulled.tabs : null;

  const where = id ?? "";
  const selected = /^\d+$/.test(where) ? Number(where) : null;
  const live = useSyncExternalStore(subscribeSessions, () =>
    selected === null ? null : liveSession(selected),
  );

  useEffect(() => {
    if (selected !== null) sessionStorage.setItem(LAST, String(selected));
  }, [selected]);

  // 地址上没写哪一道（/tutor）：送去上回开着的那一道；没有开着的，送去录题。
  useEffect(() => {
    if (where !== "") return;
    // 档案还没读进来先等一等（读进来以前不知道现在是谁，也不等于还没有档案）。
    if (!ready) return;
    if (studentId === null) {
      navigate("/tutor/new", { replace: true });
      return;
    }
    if (tabs === null) return;
    const last = Number(sessionStorage.getItem(LAST) ?? 0);
    const open = tabs.find((tab) => tab.id === last) ?? tabs[tabs.length - 1];
    navigate(open ? `/tutor/${open.id}` : "/tutor/new", { replace: true });
  }, [where, ready, studentId, tabs, navigate]);

  /** 关标签就是结束这道题的辅导。关的是开着的那道，就换到旁边一道；都没有了，去录题。 */
  async function close(tab: TutorTab, index: number) {
    if (!window.confirm(`结束“${tab.title}”这道题的辅导吗？谈过的会记下来。`))
      return;
    setClosing((ids) => [...ids, tab.id]);
    try {
      await api.sessions.end(tab.id);
    } catch (reason) {
      setError(describeError(reason));
      setClosing((ids) => ids.filter((one) => one !== tab.id));
      return;
    }
    if (tab.id === selected) {
      const shown = (tabs ?? []).filter(
        (one) => one.id !== tab.id && !closing.includes(one.id),
      );
      const next = shown[index] ?? shown[index - 1];
      navigate(next ? `/tutor/${next.id}` : "/tutor/new");
    }
  }

  if (where === "") return null; // 等着送去该去的那一道
  const shown = (tabs ?? []).filter((tab) => !closing.includes(tab.id));
  const tick = now === 0 ? fetchedAt : now;

  return (
    <div className="tutor">
      <nav className="tutor-strip" aria-label="开着的题">
        {shown.map((pulled, index) => {
          const tab = pulled.id === selected ? liveTab(pulled, live) : pulled;
          const mark = tabMark(
            tab,
            (tab.seconds ?? 0) +
              Math.max(0, Math.floor((tick - fetchedAt) / 1000)),
          );
          const on = tab.id === selected;
          return (
            <div
              key={tab.id}
              className={on ? "tutor-tab selected" : "tutor-tab"}
            >
              <button
                type="button"
                className="tutor-tab-open"
                aria-current={on ? "page" : undefined}
                title={tab.title}
                onClick={() => navigate(`/tutor/${tab.id}`)}
              >
                <span className="tutor-tab-title">{tab.title}</span>
                <span className={`tutor-mark ${mark.tone}`}>{mark.text}</span>
              </button>
              <button
                type="button"
                className="tutor-tab-shut"
                aria-label={`结束这道题的辅导：${tab.title}`}
                title="结束这道题的辅导（谈过的会记下来）"
                onClick={() => void close(tab, index)}
              >
                ×
              </button>
            </div>
          );
        })}
        <button
          type="button"
          className={
            selected === null ? "tutor-tab add selected" : "tutor-tab add"
          }
          aria-current={selected === null ? "page" : undefined}
          onClick={() => navigate("/tutor/new")}
        >
          ＋ 录一道题
        </button>
      </nav>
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
      <div className="tutor-body">
        {selected === null ? (
          // 按编号绑定：换了孩子、换了学科，选到一半的题从头来。
          <HelpStart key={`${studentId ?? 0}:${subject}`} compact />
        ) : (
          <SessionView key={selected} id={selected} embedded />
        )}
      </div>
    </div>
  );
}
