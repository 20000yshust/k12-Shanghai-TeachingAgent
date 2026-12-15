// 作者: Niles Yang，商用必究
import { Navigate, useLocation } from "react-router-dom";

/** 搬了家的旧地址：原样换到新地址上去，不留旧地址在来历里（按“后退”不会弹回来）。
 *  旧地址上带着的别的参数（?promote=3、?subject=math）原样跟过去。
 *
 *  tab：新地址上开哪一栏。rename：旧地址上的一个参数换个名字带过去，
 *  比如“练习记录”自己的 ?tab= 现在是外层“待处理”一栏里的 ?list=。 */
export default function Moved({
  to,
  tab,
  rename,
}: {
  to: string;
  tab?: string;
  rename?: [from: string, to: string];
}) {
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  const carried = rename ? params.get(rename[0]) : null;
  if (rename) params.delete(rename[0]);
  if (tab) params.set("tab", tab);
  if (rename && carried !== null) params.set(rename[1], carried);
  const query = params.toString();
  return <Navigate to={query ? `${to}?${query}` : to} replace />;
}
