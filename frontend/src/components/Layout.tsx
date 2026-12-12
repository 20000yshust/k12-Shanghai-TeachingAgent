import { useEffect, useState, type CSSProperties } from "react";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { api } from "../api";
import { useStudent } from "../student";
import type { Health } from "../types";

const LEARNING = [
  { to: "/today", label: "今日" },
  { to: "/practice", label: "练习" },
  { to: "/week", label: "周计划" },
  { to: "/help", label: "解题辅导" },
  { to: "/explore", label: "课外探索" },
  { to: "/map", label: "知识地图" },
  { to: "/memory", label: "教练对我的了解" },
  { to: "/mistakes", label: "错题本" },
];

const FAMILY = [
  { to: "/parent", label: "家长总览" },
  { to: "/library", label: "拓展库" },
  { to: "/papers", label: "试卷" },
  { to: "/sheets", label: "家长出题" },
  { to: "/reports", label: "报告" },
  { to: "/roadmap", label: "成长路线" },
  { to: "/records", label: "练习记录" },
];

const MANAGEMENT = [
  { to: "/start", label: "开始使用" },
  { to: "/students", label: "学生档案" },
  { to: "/status", label: "运行状态" },
  { to: "/settings", label: "设置" },
];

const HELP = [
  { to: "/guide", label: "使用指导" },
  { to: "/ask", label: "问怎么用" },
];

export default function Layout() {
  const [health, setHealth] = useState<Health | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const { students, current, choose, subject, chooseSubject, subjectName } =
    useStudent();
  const location = useLocation();
  const navigate = useNavigate();

  // 在看一个孩子的练习时换成另一个孩子：回到练习开始区，别让两个人看同一次练习。
  function switchTo(id: number) {
    choose(id);
    if (/^\/practice\/\d+/.test(location.pathname)) navigate("/practice");
  }

  // 在练某一科的时候换成另一科：也回到练习开始区。别的页面自己照现在的学科重新取数。
  function switchSubject(id: string) {
    if (id === subject) return;
    chooseSubject(id);
    if (/^\/practice\/\d+/.test(location.pathname)) navigate("/practice");
  }

  // 每换一个页面重读一次：在“设置”里刚接上模型，左下角的“模拟模型”要跟着变。
  useEffect(() => {
    api
      .health()
      .then((next) => {
        setHealth(next);
        setUnreachable(false);
      })
      .catch(() => setUnreachable(true));
  }, [location.pathname]);

  // 换页面就回到顶上。不然从很长的页面（比如使用指导）下半截点走，新页面停在一半。
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [location.pathname]);

  return (
    <div className="shell">
      <aside className="sidebar">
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
            <Link className="who-item" to="/students">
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
          <p className="nav-heading">学习</p>
          {LEARNING.map((item) => (
            <NavLink key={item.to} to={item.to} className="nav-item">
              {item.label}
            </NavLink>
          ))}
          <p className="nav-heading">家长</p>
          {FAMILY.map((item) => (
            <NavLink key={item.to} to={item.to} className="nav-item">
              {item.label}
            </NavLink>
          ))}
          <p className="nav-heading">管理</p>
          {MANAGEMENT.map((item) => (
            <NavLink key={item.to} to={item.to} className="nav-item">
              {item.label}
            </NavLink>
          ))}
          <p className="nav-heading">帮助</p>
          {HELP.map((item) => (
            <NavLink key={item.to} to={item.to} className="nav-item">
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-footer">
          {unreachable && <span className="badge danger">后端未启动</span>}
          {health?.is_mock && <span className="badge warn">模拟模型</span>}
          {health && !health.is_mock && (
            <span className="badge ok">真实模型</span>
          )}
          {health && <span className="version">版本 {health.version}</span>}
        </div>
      </aside>
      <main className="main">
        <Outlet />
      </main>
    </div>
  );
}
