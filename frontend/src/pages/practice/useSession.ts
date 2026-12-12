import { useCallback, useEffect, useRef, useState } from "react";
import { api, describeError } from "../../api";
import type { Action, SessionView } from "../../types";

/** 话是学生说的、教练还没回：这时界面显示"教练在想"。 */
export function awaitingCoach(view: SessionView | null): boolean {
  const last = view?.turns.at(-1);
  return Boolean(last) && last?.speaker === "student";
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

/** 一次练习的当前状态。按 id 绑定：换了一次练习，整个状态从头来（见调用处的 key）。 */
export function useSession(id: number) {
  const [view, setView] = useState<SessionView | null>(null);
  // 这份状态是什么时候取到的：计时器靠它在两次取状态之间自己往前走。
  const [fetchedAt, setFetchedAt] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);
  // 轮询的回答可能乱序回来：只认最后一次发出去的那一个。
  const latest = useRef(0);

  const accept = useCallback((next: SessionView) => {
    setView(next);
    setFetchedAt(Date.now());
  }, []);

  const refresh = useCallback(async () => {
    const ticket = ++latest.current;
    try {
      const next = await api.sessions.view(id);
      if (ticket === latest.current) accept(next);
    } catch (reason) {
      if (ticket === latest.current) setError(describeError(reason));
    }
  }, [id, accept]);

  useEffect(() => {
    api.sessions
      .view(id)
      .then(accept)
      .catch((reason) => setError(describeError(reason)));
  }, [id, accept]);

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

  // 到没到时间上限由后端算：隔一会儿报个到，到了它会把练习收尾。
  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => {
      api.sessions
        .tick(id)
        .then(accept)
        .catch(() => {
          // 报不到就等下一次。
        });
    }, 20_000);
    return () => window.clearInterval(timer);
  }, [id, live, accept]);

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
