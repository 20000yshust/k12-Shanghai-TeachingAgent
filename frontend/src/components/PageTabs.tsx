// 作者: Niles Yang，商用必究
import { useLocation, useNavigate } from "react-router-dom";
import { usePageTab, type PageTab } from "./pageTab";

/** 一页分几栏时，最上面的那一排。点哪一栏，地址就成了这一页加上 ?tab=哪一栏。
 *  原来分开的几页现在并成一页里的几栏，栏的名字还是原来页面的名字。 */
export default function PageTabs({ tabs }: { tabs: readonly PageTab[] }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const active = usePageTab(tabs);
  return (
    <div className="segmented page-tabs">
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          className={tab.id === active ? "selected" : ""}
          aria-pressed={tab.id === active}
          onClick={() => {
            // 开着的那一栏再点一下不动：地址栏里不添重复的一格。
            if (tab.id !== active) navigate(`${pathname}?tab=${tab.id}`);
          }}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );
}
