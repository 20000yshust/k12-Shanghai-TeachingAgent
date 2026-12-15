// 作者: Niles Yang，商用必究
import type { ReactNode } from "react";
import { Route, Routes, useParams } from "react-router-dom";
import Layout from "./components/Layout";
import Moved from "./components/Moved";
import PageTabs from "./components/PageTabs";
import { useFeatures } from "./boot";
import { usePageTab, type PageTab } from "./components/pageTab";
import AskPage from "./pages/AskPage";
import ExplorePage from "./pages/ExplorePage";
import ExamsPage from "./pages/sheets/ExamsPage";
import GuidePage from "./pages/GuidePage";
import HelpPage from "./pages/help/HelpPage";
import TutorWorkspace from "./pages/help/TutorWorkspace";
import LibraryPage from "./pages/LibraryPage";
import MapPage from "./pages/MapPage";
import MemoryPage from "./pages/MemoryPage";
import MockExamsPage from "./pages/sheets/MockExamsPage";
import MistakesPage from "./pages/MistakesPage";
import OnboardingPage from "./pages/OnboardingPage";
import PaperPage from "./pages/papers/PaperPage";
import PapersPage from "./pages/papers/PapersPage";
import ParentPage from "./pages/ParentPage";
import RecordsPage from "./pages/RecordsPage";
import ReportPage from "./pages/reports/ReportPage";
import ReportsPage from "./pages/reports/ReportsPage";
import RoadmapPage from "./pages/RoadmapPage";
import SessionView from "./pages/practice/SessionView";
import SettingsPage from "./pages/SettingsPage";
import SheetPage from "./pages/sheets/SheetPage";
import SheetsPage from "./pages/sheets/SheetsPage";
import StatusPage from "./pages/StatusPage";
import StudentsPage from "./pages/StudentsPage";
import TodayPage from "./pages/TodayPage";
import WeekPage from "./pages/WeekPage";

/** 合并以后的几页：原来单独成页的，现在是一页里的一栏。栏的名字照旧用原来页面的名字，
 *  页面上的内容还是原来那个组件；不带着 ?tab= 来的时候开着第一栏。 */
// feature：这一栏属于哪个能关的功能。功能关着的时候这一栏不显示（见 backend/app/plugins.py）。
type Pane = PageTab & { page: ReactNode; feature?: string };

const TODAY: Pane[] = [
  { id: "today", label: "今天", page: <TodayPage /> },
  { id: "week", label: "这一周", page: <WeekPage /> },
];

const COACH: Pane[] = [
  { id: "help", label: "解题辅导", page: <HelpPage /> },
  {
    id: "explore",
    label: "课外探索",
    page: <ExplorePage />,
    feature: "explore",
  },
];

const GROWTH: Pane[] = [
  { id: "road", label: "成长路线", page: <RoadmapPage /> },
  { id: "memory", label: "教练对我的了解", page: <MemoryPage /> },
  { id: "reports", label: "报告", page: <ReportsPage /> },
];

const PARENT: Pane[] = [
  { id: "overview", label: "概览", page: <ParentPage /> },
  { id: "pending", label: "待处理", page: <RecordsPage /> },
];

const PAPERS: Pane[] = [
  { id: "papers", label: "试卷", page: <PapersPage /> },
  { id: "sheets", label: "练习卷", page: <SheetsPage />, feature: "sheets" },
  { id: "mocks", label: "模拟考试", page: <MockExamsPage />, feature: "mocks" },
  { id: "exams", label: "真题库", page: <ExamsPage />, feature: "exams" },
];

const FAMILY: Pane[] = [
  { id: "students", label: "档案", page: <StudentsPage /> },
  { id: "model", label: "模型接入", page: <SettingsPage /> },
  { id: "status", label: "运行状态", page: <StatusPage /> },
];

const GUIDE: Pane[] = [
  { id: "guide", label: "使用指导", page: <GuidePage /> },
  { id: "ask", label: "问怎么用", page: <AskPage /> },
];

/** 一页里的几栏：最上面一排栏，下面是开着的那一栏。一次只画一栏，各栏自己的大标题照旧。 */
function Tabbed({ panes }: { panes: Pane[] }) {
  const on = useFeatures();
  // 关着的功能：那一栏不显示。地址栏直接指着它的（存下来的书签），就落到第一栏。
  const shown = panes.filter((pane) => !pane.feature || on(pane.feature));
  const tab = usePageTab(shown);
  return (
    <>
      <PageTabs tabs={shown} />
      {shown.find((pane) => pane.id === tab)?.page}
    </>
  );
}

/** 这一页属于某个能关的功能：功能关着的时候不进去，送回去处。 */
function WhenOn({
  feature,
  back,
  children,
}: {
  feature: string;
  back: string;
  children: ReactNode;
}) {
  const on = useFeatures();
  return on(feature) ? children : <Moved to={back} />;
}

/** 一次练习。按编号绑定：换到另一次练习，页面里的状态从头来。 */
function Session() {
  const { id } = useParams();
  return <SessionView key={id} id={Number(id)} />;
}

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Moved to="/today" />} />
        {/* 一次练习：练习中、辅导、复习、讲评都在这一个地址上。 */}
        <Route path="/practice/:id" element={<Session />} />
        {/* 解题辅导的工作区：上头一排标签，一道题一个。/tutor 送去上回开着的那道，/tutor/new 是录题。 */}
        <Route path="/tutor" element={<TutorWorkspace />} />
        <Route path="/tutor/:id" element={<TutorWorkspace />} />
        <Route path="/today" element={<Tabbed panes={TODAY} />} />
        <Route path="/coach" element={<Tabbed panes={COACH} />} />
        <Route path="/growth" element={<Tabbed panes={GROWTH} />} />
        <Route path="/parent" element={<Tabbed panes={PARENT} />} />
        <Route path="/papers/:id" element={<PaperPage />} />
        <Route path="/papers" element={<Tabbed panes={PAPERS} />} />
        <Route
          path="/sheets/:id"
          element={
            <WhenOn feature="sheets" back="/papers">
              <SheetPage />
            </WhenOn>
          }
        />
        {/* 一场模拟考试的卷子：和练习卷同一个页面，多带计时和交卷。 */}
        <Route
          path="/mocks/:id"
          element={
            <WhenOn feature="mocks" back="/papers">
              <SheetPage mock />
            </WhenOn>
          }
        />
        <Route path="/reports/:id" element={<ReportPage />} />
        <Route path="/family" element={<Tabbed panes={FAMILY} />} />
        <Route path="/guide" element={<Tabbed panes={GUIDE} />} />
        <Route path="/map" element={<MapPage />} />
        <Route path="/mistakes" element={<MistakesPage />} />
        <Route
          path="/library"
          element={
            <WhenOn feature="explore" back="/coach">
              <LibraryPage />
            </WhenOn>
          }
        />
        {/* 初始化向导：不在左侧栏里，从“今日”“总览”“档案与设置”里的按钮进来。 */}
        <Route path="/start" element={<OnboardingPage />} />
        {/* 搬了家的旧地址，原样转到新的去处：存下来的书签，还有后端“总览”里算出来给界面点的
            /week、/students（见 backend/app/harness/parent.py）。 */}
        <Route path="/practice" element={<Moved to="/today" />} />
        <Route path="/week" element={<Moved to="/today" tab="week" />} />
        <Route path="/help" element={<Moved to="/coach" />} />
        <Route path="/explore" element={<Moved to="/coach" tab="explore" />} />
        <Route path="/roadmap" element={<Moved to="/growth" />} />
        <Route path="/memory" element={<Moved to="/growth" tab="memory" />} />
        <Route path="/reports" element={<Moved to="/growth" tab="reports" />} />
        <Route
          path="/records"
          element={
            <Moved to="/parent" tab="pending" rename={["tab", "list"]} />
          }
        />
        <Route path="/sheets" element={<Moved to="/papers" tab="sheets" />} />
        <Route path="/students" element={<Moved to="/family" />} />
        <Route path="/settings" element={<Moved to="/family" tab="model" />} />
        <Route path="/status" element={<Moved to="/family" tab="status" />} />
        <Route path="/ask" element={<Moved to="/guide" tab="ask" />} />
      </Route>
    </Routes>
  );
}
