import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import AskPage from "./pages/AskPage";
import ExplorePage from "./pages/ExplorePage";
import GuidePage from "./pages/GuidePage";
import HelpPage from "./pages/help/HelpPage";
import LibraryPage from "./pages/LibraryPage";
import MapPage from "./pages/MapPage";
import MemoryPage from "./pages/MemoryPage";
import MistakesPage from "./pages/MistakesPage";
import OnboardingPage from "./pages/OnboardingPage";
import PaperPage from "./pages/papers/PaperPage";
import PapersPage from "./pages/papers/PapersPage";
import ParentPage from "./pages/ParentPage";
import PracticePage from "./pages/PracticePage";
import RecordsPage from "./pages/RecordsPage";
import ReportPage from "./pages/reports/ReportPage";
import ReportsPage from "./pages/reports/ReportsPage";
import RoadmapPage from "./pages/RoadmapPage";
import SettingsPage from "./pages/SettingsPage";
import SheetPage from "./pages/sheets/SheetPage";
import SheetsPage from "./pages/sheets/SheetsPage";
import StatusPage from "./pages/StatusPage";
import StudentsPage from "./pages/StudentsPage";
import TodayPage from "./pages/TodayPage";
import WeekPage from "./pages/WeekPage";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Navigate to="/practice" replace />} />
        <Route path="/practice/:id" element={<PracticePage />} />
        <Route path="/practice" element={<PracticePage />} />
        <Route path="/today" element={<TodayPage />} />
        <Route path="/week" element={<WeekPage />} />
        <Route path="/roadmap" element={<RoadmapPage />} />
        <Route path="/help" element={<HelpPage />} />
        <Route path="/explore" element={<ExplorePage />} />
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/start" element={<OnboardingPage />} />
        <Route path="/map" element={<MapPage />} />
        <Route path="/memory" element={<MemoryPage />} />
        <Route path="/records" element={<RecordsPage />} />
        <Route path="/parent" element={<ParentPage />} />
        <Route path="/mistakes" element={<MistakesPage />} />
        <Route path="/papers" element={<PapersPage />} />
        <Route path="/papers/:id" element={<PaperPage />} />
        <Route path="/sheets" element={<SheetsPage />} />
        <Route path="/sheets/:id" element={<SheetPage />} />
        <Route path="/reports" element={<ReportsPage />} />
        <Route path="/reports/:id" element={<ReportPage />} />
        <Route path="/students" element={<StudentsPage />} />
        <Route path="/status" element={<StatusPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/guide" element={<GuidePage />} />
        <Route path="/ask" element={<AskPage />} />
      </Route>
    </Routes>
  );
}
