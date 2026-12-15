// 作者: Niles Yang，商用必究
import { useCallback, useEffect, useRef, useState } from "react";
import { api, describeError } from "../../api";
import type { PaperView } from "../../types";

/** 一份卷子的当前状态。录入在后台跑，忙的时候隔一会儿取一次。 */
export function usePaper(id: number) {
  const [view, setView] = useState<PaperView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);
  // 轮询的回答可能乱序回来：只认最后一次发出去的那一个。
  const latest = useRef(0);

  const accept = useCallback((next: PaperView | null) => {
    setView(next);
  }, []);

  const refresh = useCallback(async () => {
    const ticket = ++latest.current;
    try {
      const next = await api.papers.view(id);
      if (ticket === latest.current) accept(next);
    } catch (reason) {
      if (ticket === latest.current) setError(describeError(reason));
    }
  }, [id, accept]);

  useEffect(() => {
    api.papers
      .view(id)
      .then(accept)
      .catch((reason) => setError(describeError(reason)));
  }, [id, accept]);

  const busy = view?.busy ?? false;

  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => {
      void refresh();
    }, 1500);
    return () => window.clearInterval(timer);
  }, [busy, refresh]);

  /** 做一个动作。做成了回到最新状态；做不成把原因说出来，仍然回到最新状态。 */
  async function run(work: () => Promise<PaperView>) {
    setActing(true);
    try {
      const next = await work();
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
  }

  return { view, error, setError, acting, busy, refresh, run };
}
