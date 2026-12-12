import { useEffect, useState } from "react";
import { api, describeError } from "../api";
import type { Boot, Health, Student, UsagePage } from "../types";

const PURPOSES: Record<string, string> = {
  grading: "批改",
  tagging: "标注",
  coaching: "教练回话",
  reading: "读题、读图",
  setting: "出题",
  verifying: "验题、核对事实",
  summarising: "小结",
  diagnosing: "诊断",
  recommending: "推荐",
  planning: "商量周计划",
  review_order: "排讲评次序",
  consolidating: "整理长期记忆",
  digesting: "写摘要",
  capability_probe: "能力探测",
  connectivity_test: "连接测试",
};

const TIME = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

export default function StatusPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [usage, setUsage] = useState<UsagePage | null>(null);
  const [students, setStudents] = useState<Student[]>([]);
  const [boot, setBoot] = useState<Boot | null>(null);
  const [studentId, setStudentId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function reload(filter: number | null) {
    setBusy(true);
    try {
      const [nextHealth, nextUsage, nextStudents, nextBoot] = await Promise.all(
        [api.health(), api.llm.usage(filter), api.students.list(), api.boot()],
      );
      setHealth(nextHealth);
      setUsage(nextUsage);
      setStudents(nextStudents);
      setBoot(nextBoot);
      setStudentId(filter);
      setError(null);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    reload(null);
  }, []);

  // 五科的知识地图载没载入。没载入的去“知识地图”里切到那一科点“载入”。
  const maps = boot?.subjects ?? [];
  const loaded = maps.filter((subject) => subject.grades.length > 0);
  const unloaded = maps.filter((subject) => subject.grades.length === 0);
  const mapsWord =
    maps.length === 0
      ? "读不到"
      : unloaded.length === 0
        ? `${loaded.map((subject) => subject.name).join("、")}都载入了`
        : `${loaded.map((subject) => subject.name).join("、") || "一科都"}载入了；${unloaded
            .map((subject) => subject.name)
            .join("、")}还没载入`;
  const facts: [string, string][] = health
    ? [
        ["应用版本", health.version],
        ["当前模型", health.is_mock ? "模拟模型" : "真实模型"],
        ["学生档案", `${health.students} 个`],
        ["知识地图", mapsWord],
        ["数据结构版本", `v${health.schema_version}`],
        ["数据目录", health.data_dir],
        ["数据库文件", health.database],
      ]
    : [];

  return (
    <>
      <h1 className="page-title">运行状态</h1>
      {error && <p className="banner danger">{error}</p>}

      <section className="card">
        <h2>本机信息</h2>
        <dl className="facts">
          {facts.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <p className="muted">
          所有数据都在这个目录里。备份时整个目录拷走即可。
        </p>
      </section>

      <section className="card">
        <div className="row between">
          <h2>模型调用记录</h2>
          <div className="row">
            <select
              value={studentId ?? ""}
              onChange={(event) =>
                reload(event.target.value ? Number(event.target.value) : null)
              }
            >
              <option value="">全部</option>
              {students.map((student) => (
                <option key={student.id} value={student.id}>
                  {student.name}
                </option>
              ))}
            </select>
            <button
              className="button"
              disabled={busy}
              onClick={() => reload(studentId)}
            >
              刷新
            </button>
          </div>
        </div>
        {usage && (
          <>
            <p className="muted">
              共 {usage.totals.calls} 次，成功 {usage.totals.successful}{" "}
              次；输入 {usage.totals.input_tokens}、输出{" "}
              {usage.totals.output_tokens} token，其中思考{" "}
              {usage.totals.reasoning_tokens}。
            </p>
            {usage.rows.length === 0 ? (
              <p className="muted">
                还没有调用记录。到“设置”页点一次“测试连接”就会有。
              </p>
            ) : (
              <table className="data">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>用途</th>
                    <th>角色</th>
                    <th>token（入 / 出 / 思考）</th>
                    <th>耗时</th>
                    <th>结果</th>
                  </tr>
                </thead>
                <tbody>
                  {usage.rows.map((row) => (
                    <tr key={row.id}>
                      <td>{TIME.format(new Date(row.ts))}</td>
                      <td>{PURPOSES[row.purpose] ?? row.purpose}</td>
                      <td>{row.role ?? "—"}</td>
                      <td>
                        {row.input_tokens} / {row.output_tokens} /{" "}
                        {row.reasoning_tokens}
                      </td>
                      <td>{row.latency_ms} 毫秒</td>
                      <td>
                        {row.success ? (
                          <span className="badge ok">成功</span>
                        ) : (
                          <span
                            className="badge danger"
                            title={row.error ?? ""}
                          >
                            失败
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </section>
    </>
  );
}
