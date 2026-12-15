// 作者: Niles Yang，商用必究
import { Fragment, useEffect, useState, type CSSProperties } from "react";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { api } from "../api";
import { useFeatures } from "../boot";
import PageGuard from "./PageGuard";
import { useStudent } from "../student";
import type { Health } from "../types";

/** 左侧栏的一项。within：从这一页点进去的别的地址（一张练习卷、一份报告），也照样点亮这一项。 */
// feature：这一项属于哪个能关的功能，关着的时候不显示。
type NavItem = { to: string; label: string; within?: RegExp; feature?: string };

// 左侧栏三组十项。原来分开的页面并成了一页里的几栏（见 App.tsx），一个地址一项。
const GROUPS: [string, NavItem[]][] = [
  [
    "学习",
    [
      { to: "/today", label: "今日" },
      { to: "/coach", label: "问教练", within: /^\/tutor(\/|$)/ },
      { to: "/mistakes", label: "错题本" },
      { to: "/map", label: "知识地图" },
      { to: "/growth", label: "成长", within: /^\/reports(\/|$)/ },
    ],
  ],
  [
    "家长",
    [
      { to: "/parent", label: "总览" },
      {
        to: "/papers",
        label: "试卷与练习卷",
        within: /^\/(sheets|mocks)(\/|$)/,
      },
      { to: "/family", label: "档案与设置" },
      { to: "/library", label: "拓展库", feature: "explore" },
    ],
  ],
  ["帮助", [{ to: "/guide", label: "使用指导" }]],
];

export default function Layout() {
  const [health, setHealth] = useState<Health | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const { students, current, choose, subject, chooseSubject, subjectName } =
    useStudent();
  const on = useFeatures();
  const location = useLocation();
  const navigate = useNavigate();
  // 页里开着哪一栏。换了栏也算换页面；只是地址上别的参数变了（比如关掉学科画像）不算。
  const tab = new URLSearchParams(location.search).get("tab");

  // 在练着的时候换成另一个孩子：回到“今日”，别让两个人看同一次练习。解题辅导的工作区
  // （/tutor）换成那个孩子自己开着的题。
  function switchTo(id: number) {
    choose(id);
    if (/^\/tutor(\/|$)/.test(location.pathname)) navigate("/tutor");
    else if (/^\/practice\/\d+/.test(location.pathname)) navigate("/today");
  }

  // 在练某一科的时候换成另一科：也回到“今日”。别的页面自己照现在的学科重新取数。
  function switchSubject(id: string) {
    if (id === subject) return;
    chooseSubject(id);
    if (/^\/tutor(\/|$)/.test(location.pathname)) navigate("/tutor");
    else if (/^\/practice\/\d+/.test(location.pathname)) navigate("/today");
  }

  // 每换一个页面重读一次：在“模型接入”里刚接上模型，左下角的“模拟模型”要跟着变。
  useEffect(() => {
    api
      .health()
      .then((next) => {
        setHealth(next);
        setUnreachable(false);
      })
      .catch(() => setUnreachable(true));
  }, [location.pathname]);

  // 换页面就回到顶上并收起窄屏菜单。
  useEffect(() => {
    window.scrollTo(0, 0);
    setNavOpen(false);
  }, [location.pathname, tab]);

  return (
    <div className="shell">
      <header className="mobile-bar">
        <button
          type="button"
          className="button ghost"
          aria-expanded={navOpen}
          onClick={() => setNavOpen((v) => !v)}
        >
          {navOpen ? "收起菜单" : "☰ 菜单"}
        </button>
        <div className="mobile-bar-title">
          <span className="brand-mark">学</span>
          <span>课外辅导</span>
          {current && (
            <span className="badge muted">
              {current.avatar} {current.nickname || current.name}
            </span>
          )}
        </div>
      </header>
      {navOpen && (
        <div
          className="sidebar-backdrop"
          onClick={() => setNavOpen(false)}
          aria-hidden="true"
        />
      )}
      <aside className={navOpen ? "sidebar open" : "sidebar"}>
        <div className="brand">
          <span className="brand-mark">学</span>
          <span>课外辅导</span>
        </div>
        <div className="who">
          <p className="nav-heading">现在是谁在练</p>
          {students.map((student) => (
            <button
              key={student.id}
              type="button"
              className={
                student.id === current?.id ? "who-item selected" : "who-item"
              }
              style={{ "--tint": student.theme_color } as CSSProperties}
              onClick={() => switchTo(student.id)}
            >
              <span className="who-avatar">{student.avatar}</span>
              <span className="who-text">
                <span className="who-name">
                  {student.nickname || student.name}
                </span>
                <span className="who-grade">{student.grade_label}</span>
              </span>
            </button>
          ))}
          {students.length === 0 && (
            <Link className="who-item" to="/family">
              还没有档案，先建一个
            </Link>
          )}
        </div>
        {/* 这个孩子学好几科：切到现在要看的那一科。只学一科的不显示。 */}
        {current && current.subjects.length > 1 && (
          <div className="subjects">
            <p className="nav-heading">练哪一科</p>
            <div className="subject-chips">
              {current.subjects.map((id) => (
                <button
                  key={id}
                  type="button"
                  className={id === subject ? "chip selected" : "chip"}
                  onClick={() => switchSubject(id)}
                >
                  {subjectName(id)}
                </button>
              ))}
            </div>
          </div>
        )}
        <nav>
          {GROUPS.map(([heading, items]) => {
            // 关着的功能，它的入口不显示；一组里一项都不剩的，连标题也不显示。
            const shown = items.filter(
              (item) => !item.feature || on(item.feature),
            );
            return (
              <Fragment key={heading}>
                {shown.length > 0 && <p className="nav-heading">{heading}</p>}
                {shown.map((item) => (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    className={({ isActive }) =>
                      isActive || item.within?.test(location.pathname)
                        ? "nav-item active"
                        : "nav-item"
                    }
                  >
                    {item.label}
                  </NavLink>
                ))}
              </Fragment>
            );
          })}
        </nav>
        <div className="sidebar-footer">
          {unreachable && <span className="badge danger">后端未启动</span>}
          {health?.is_mock && <span className="badge warn">模拟模型</span>}
          {health && !health.is_mock && (
            <span className="badge ok">真实模型</span>
          )}
          {health && <span className="version">版本 {health.version}</span>}
          {/* 作者和版权：照后端给的原样显示，页面上的这句话只有这一处。 */}
          {health?.notice && <span className="version">{health.notice}</span>}
        </div>
      </aside>
      <main className="main">
        <PageGuard key={location.pathname}>
          <Outlet />
        </PageGuard>
      </main>
    </div>
  );
}
