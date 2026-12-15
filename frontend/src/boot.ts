// 作者: Niles Yang，商用必究
import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import type { Boot, Tier } from "./types";

/** 启动信息：年级、学段、难度分档。每个页面自己取，很小，不用放进全局。 */
export function useBoot(): Boot | null {
  const [boot, setBoot] = useState<Boot | null>(null);
  useEffect(() => {
    api
      .boot()
      .then(setBoot)
      .catch(() => {
        // 拿不到分档的名字，界面就只显示第几档。
      });
  }, []);
  return boot;
}

/** 哪些功能开着。启动信息还没读到的时候一律算开着，免得入口闪一下才消失。
 *  没登记的编号也算开着：代码里写错了编号，不该把东西藏起来。 */
export function useFeatures(): (feature: string) => boolean {
  const boot = useBoot();
  return useCallback(
    (feature: string) =>
      boot?.features?.find((row) => row.id === feature)?.on ?? true,
    [boot],
  );
}

/** 各科的分档。同一个号在各科说的题不一样（数学的“压轴”和英语的“压轴”）：按学科取，不知道学科就用第一科的。 */
export function useTierNames(): (subject?: string | null) => Tier[] {
  const boot = useBoot();
  const table = new Map(
    boot?.subjects.map((subject) => [subject.id, subject.difficulty_tiers]) ??
      [],
  );
  const first = boot?.subjects[0]?.difficulty_tiers ?? [];
  return useCallback(
    (subject) => table.get(subject ?? "") ?? first,
    // table、first 都是照启动信息算出来的。
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [boot],
  );
}
