// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, describeError } from "../../api";
import { useStudent } from "../../student";
import type { ReportView } from "../../types";

const DAY = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

export default function ReportsPage() {
  const { current, students, subjectName } = useStudent();
  const navigate = useNavigate();
  // 列表记着它是哪个孩子的：换了孩子，旧名单先不显示，等新的取回来。
  const [state, setState] = useState<{
    studentId: number;
    reports: ReportView[];
  }>({
    studentId: 0,
    reports: [],
  });
  const [error, setError] = useState<string | null>(null);

  const studentId = current?.id;
  useEffect(() => {
    if (!studentId) return;
    api.reports
      .list(studentId)
      .then((reports) => setState({ studentId, reports }))
      .catch((reason) => setError(describeError(reason)));
  }, [studentId]);
  const reports = state.studentId === current?.id ? state.reports : [];

  return (
    <>
      <h1 className="page-title">报告</h1>
      <p className="muted">
        数字由系统从记录里算出来，结论由诊断员写。每一条结论都带着证据，能点回原题。
        每个月过完，教练还照这个月的记录给孩子写一封信。
      </p>
      {error && <p className="banner danger">{error}</p>}
      {!current ? (
        <section className="card">
          <p className="muted">先给孩子建一份档案。</p>
        </section>
      ) : reports.length === 0 ? (
        <section className="card">
          <h2>还没有报告</h2>
          <p className="muted">
            {students.length > 0
              ? "每一科各录一份近期考过的卷子，核对入库之后就有这一科的起点报告。"
              : ""}
          </p>
          <button
            type="button"
            className="button primary"
            onClick={() => navigate("/papers")}
          >
            去录一份卷子
          </button>
        </section>
      ) : (
        <section className="cards">
          {reports.map((report) => (
            <button
              key={report.id}
              type="button"
              className="report-card"
              onClick={() => navigate(`/reports/${report.id}`)}
            >
              <span className="row">
                <span className="badge primary">{report.kind_word}</span>
                <span className="badge">{subjectName(report.subject)}</span>
              </span>
              <strong>{DAY.format(new Date(report.created_at))}</strong>
              {/* 月报是一封长信：卡片上只带开头那一句。 */}
              <span className="muted small">
                {report.kind === "monthly"
                  ? `${(report.narrative.split("\n")[0] ?? "").trim()}…`
                  : report.narrative}
              </span>
            </button>
          ))}
        </section>
      )}
    </>
  );
}
