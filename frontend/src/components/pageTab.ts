// 作者: Niles Yang，商用必究
import { useSearchParams } from "react-router-dom";

/** 一页里的一栏：编号写在地址上（?tab=编号），名字给人看。 */
export type PageTab = { id: string; label: string };

/** 这一页现在开着哪一栏：看地址上的 ?tab=。没写、或者写的是这一页没有的栏，就当是第一栏。 */
export function usePageTab(tabs: readonly PageTab[]): string {
  const [params] = useSearchParams();
  const wanted = params.get("tab");
  return tabs.find((tab) => tab.id === wanted)?.id ?? tabs[0].id;
}
