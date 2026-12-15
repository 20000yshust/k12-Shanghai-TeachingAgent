// 作者: Niles Yang，商用必究
import { useCallback, useEffect, useRef, useState } from "react";
import { api, describeError } from "../../api";
import type { Action, SessionView } from "../../types";

/** 话是学生说的、教练还没回：这时界面显示"教练在想"。 */
export function awaitingCoach(view: SessionView | null): boolean {
  const last = view?.turns.at(-1);
  return Boolean(last) && last?.speaker === "student";
}

// 各次练习最新取到的状态，放在模块里：解题辅导的标签条要立刻知道选中的那道谁在等谁
// （他刚发了话、教练马上开始想），不用等下一回取标签（见 TutorWorkspace）。
const latest = new Map<number, SessionView>();
const watchers = new Set<() => void>();

function publish(id: number, view: SessionView | null) {
  if (view === null) latest.delete(id);
  else latest.set(id, view);
  for (const watch of watchers) watch();
}

/** 订阅“哪次练习的状态变了”。回的是不再订阅的函数。 */
export function subscribeSessions(watch: () => void): () => void {
  watchers.add(watch);
  return () => {
    watchers.delete(watch);
  };
}

/** 某次练习最新取到的状态；它的页面没开着就是空的。 */
export function liveSession(id: number): SessionView | null {
  return latest.get(id) ?? null;
}

/** 出题、批改在后台跑；学生这时点了也没用，界面先把按钮收起来。 */
export function working(view: SessionView | null): boolean {
  if (!view) return true;
  return (
    view.busy ||
    view.item?.status === "preparing" ||
    view.item?.status === "grading" ||
    view.item?.status === "confirming"
  );
}

/** 算“走开了”的那些操作：鼠标、触屏、键盘、滚轮。 */
const MOVED = ["pointerdown", "touchstart", "keydown", "wheel"] as const;

/** 多久没有真人操作就按走开了算：十分钟，和后端 harness/active.py 的 IDLE_SECONDS、使用指导里说的是一个数。
 *  在草稿纸上演算，十分钟里多半也会动一下电脑；真走开了，最多多算这十分钟。 */
const AWAY_MS = 10 * 60 * 1000;

/** 一次练习的当前状态。按 id 绑定：换了一次练习，整个状态从头来（见调用处的 key）。 */
export function useSession(id: number) {
  const [view, setView] = useState<SessionView | null>(null);
  // 这份状态是什么时候取到的：计时器靠它在两次取状态之间自己往前走。
  const [fetchedAt, setFetchedAt] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);
  // 轮询的回答可能乱序回来：只认最后一次发出去的那一个。
  const latest = useRef(0);
  // 页面这会儿是不是在后台。
  const away = useRef(false);
  // 最近一次真人操作是什么时候。打开这个页面算一次（在下面挂监听的那一段里记上）。
  const touched = useRef(0);
  // 是不是已经按“走开了”报过一声了：报一回就够，之后只取状态；一有动静就清掉。
  const idling = useRef(false);
  // 这会儿是不是在等模型回话（出题、批改、批改后等确认）。轮询的函数只读这个 ref：它要是跟着状态
  // 重建，计时器就被打断。
  const waiting = useRef(true);

  const accept = useCallback(
    (next: SessionView) => {
      setView(next);
      setFetchedAt(Date.now());
      publish(id, next);
    },
    [id],
  );

  // 页面收掉：这份状态过时了，别再给标签条用。
  useEffect(() => () => publish(id, null), [id]);

  /** 取状态和报“还在”是同一个请求：后端还是旧的（没有这个接口）就只取状态。 */
  const look = useCallback(async () => {
    try {
      return await api.sessions.present(id);
    } catch {
      return await api.sessions.view(id);
    }
  }, [id]);

  const refresh = useCallback(async () => {
    // 页面在后台不算在练，也不必取状态：切回来的时候再取（见下面 visibilitychange 那一段）。
    if (document.visibilityState === "hidden") return;
    const ticket = ++latest.current;
    // 等模型回话的时候人不用操作，不算走开；别的时候，十分钟没有真人操作就按走开了算（AWAY_MS）：
    // 报一声“走了”，把这一段收掉，之后只取状态。不然页面亮着人走了，会一直算成在练，
    // 两小时的自动收尾也永远等不到。
    const gone = !waiting.current && Date.now() - touched.current > AWAY_MS;
    if (gone && !idling.current) {
      idling.current = true;
      void api.sessions.leave(id);
    } else if (!gone) {
      idling.current = false;
    }
    try {
      const next = await (gone ? api.sessions.view(id) : look());
      if (ticket === latest.current) accept(next);
    } catch (reason) {
      if (ticket === latest.current) setError(describeError(reason));
    }
  }, [id, look, accept]);

  useEffect(() => {
    look()
      .then(accept)
      .catch((reason) => setError(describeError(reason)));
  }, [look, accept]);

  const live = view !== null && view.session.status !== "ended";
  const quick =
    live &&
    (view.busy || awaitingCoach(view) || view.item?.status === "preparing");

  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(
      () => {
        void refresh();
      },
      quick ? 800 : 3000,
    );
    return () => window.clearInterval(timer);
  }, [live, quick, refresh]);

  useEffect(() => {
    const mark = () => {
      touched.current = Date.now();
    };
    mark();
    for (const type of MOVED)
      window.addEventListener(type, mark, { passive: true });
    return () => {
      for (const type of MOVED) window.removeEventListener(type, mark);
    };
  }, []);

  useEffect(() => {
    waiting.current = working(view);
  }, [view]);

  // 有效作答时长靠这几声算（后端 harness/active.py）：页面开着、人在，才算在练。十分钟没有真人操作、
  // 或者切到后台，报一声“走了”，这一段收掉；一有动静、切回来接着报。离开练习页（这个组件收掉）也报一声。
  // 开着页面去睡觉，不算在练。
  useEffect(() => {
    if (!live) return;
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        away.current = true;
        void api.sessions.leave(id);
      } else if (away.current) {
        away.current = false;
        void refresh();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      if (!away.current) void api.sessions.leave(id);
    };
  }, [id, live, refresh]);

  /** 做一个动作。做成了回到最新状态；做不成把原因说出来，仍然回到最新状态。 */
  const act = useCallback(
    async (action: Action): Promise<SessionView | null> => {
      setActing(true);
      try {
        const next = await api.sessions.act(id, action);
        latest.current += 1; // 动作的回答比之前发出去的轮询新
        accept(next);
        setError(null);
        return next;
      } catch (reason) {
        setError(describeError(reason));
        await refresh();
        return null;
      } finally {
        setActing(false);
      }
    },
    [id, accept, refresh],
  );

  return { view, fetchedAt, error, setError, acting, act, refresh };
}
