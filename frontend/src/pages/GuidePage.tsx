// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
// 使用指导的正文。页面照它显示，“问怎么用”照它回答（backend/app/harness/guide.py）：两边读的是同一份。
import source from "../../../backend/app/harness/guide.md?raw";
import { api } from "../api";
import { GuideBook } from "../components/guideBook";
import { useBoot } from "../boot";
import { useStudent } from "../student";
import type { Health, KpGrade } from "../types";

type Row = {
  state: "done" | "todo" | "unknown";
  title: string;
  text: string;
  action: string;
  to: string;
};

function countPoints(tree: KpGrade[]): number {
  return tree.reduce(
    (total, grade) =>
      total +
      grade.chapters.reduce((sum, chapter) => sum + chapter.points.length, 0),
    0,
  );
}

/** 开始之前要齐的三样东西，对着应用现在的状态说：齐了打勾，没齐给出去的按钮。 */
function Setup() {
  const [health, setHealth] = useState<Health | null>(null);
  const [points, setPoints] = useState<number | null>(null);
  const boot = useBoot();
  const subjects = boot?.subjects ?? [];
  // 这一科知识库里一个年级都没有，就是还没载入。
  const missing = subjects.filter((subject) => subject.grades.length === 0);

  useEffect(() => {
    api
      .health()
      .then(setHealth)
      .catch(() => {
        // 读不到状态：清单照常列出来，只是不说齐没齐。
      });
    // 各科各取一份，合起来数。取不到就不说有几个。
    Promise.all(
      subjects.map((subject) => api.kb.tree(subject.id).catch(() => [])),
    ).then((trees) =>
      setPoints(trees.reduce((total, tree) => total + countPoints(tree), 0)),
    );
    // subjects 是照启动信息算出来的；启动信息到了重取一次。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [boot]);

  const rows: Row[] = [
    health === null
      ? {
          state: "unknown",
          title: "接上模型",
          text: "出题、批改、教练说话都靠它。",
          action: "去看看",
          to: "/family?tab=model",
        }
      : health.is_mock
        ? {
            state: "todo",
            title: "接上模型",
            text: "现在用的是模拟模型：题和批改都是按固定样子编的示例，能走通流程，不能当真用。接法在下面。",
            action: "去接模型",
            to: "/family?tab=model",
          }
        : {
            state: "done",
            title: "接上模型",
            text: "已经接上真实模型。",
            action: "",
            to: "/family?tab=model",
          },
    health && health.students > 0
      ? {
          state: "done",
          title: "给孩子建档",
          text: `已有 ${health.students} 份档案。练之前在左侧“现在是谁在练”里点孩子。`,
          action: "",
          to: "/family",
        }
      : {
          state: health === null ? "unknown" : "todo",
          title: "给孩子建档",
          text: "每个孩子一份，填年级、教练的名字、练哪几科。两个孩子的掌握度、记忆、练习记录互相分开。",
          action: "去建档",
          to: "/family",
        },
    points !== null && points > 0
      ? {
          state: missing.length === 0 ? "done" : "todo",
          title: "载入知识地图",
          text:
            missing.length === 0
              ? `${subjects.map((subject) => subject.name).join("、")}的知识点都载入了，一共 ${points} 个。`
              : `${subjects
                  .filter((subject) => subject.grades.length > 0)
                  .map((subject) => subject.name)
                  .join("、")}已经载入，${missing
                  .map((subject) => subject.name)
                  .join(
                    "、",
                  )}还是空的。进“知识地图”，在页面上方切到那一科，点“载入”。`,
          action: missing.length === 0 ? "" : "去载入",
          to: "/map",
        }
      : {
          state: points === null ? "unknown" : "todo",
          title: "载入知识地图",
          text: "知识地图还是空的，选不了知识点。进“知识地图”，点“重新载入数据文件”。",
          action: "去载入",
          to: "/map",
        },
  ];

  return (
    <ol className="setup">
      {rows.map((row, index) => (
        <li key={row.title} className={row.state}>
          <span className="setup-mark" aria-hidden>
            {row.state === "done" ? "✓" : index + 1}
          </span>
          <div>
            <strong>{row.title}</strong>
            <p className={row.state === "todo" ? undefined : "muted"}>
              {row.text}
            </p>
          </div>
          {row.state !== "done" && (
            <Link className="button" to={row.to}>
              {row.action}
            </Link>
          )}
        </li>
      ))}
    </ol>
  );
}

export default function GuidePage() {
  const boot = useBoot();
  const { subject, subjectName } = useStudent();
  // 分几档各科一样；每一档是什么样的题，各科不同：照现在选的这一科说。
  const tiers =
    boot?.subjects.find((item) => item.id === subject)?.difficulty_tiers ?? [];
  const gradeNames = new Map(
    (boot?.grades ?? []).map((grade) => [grade.value, grade.name]),
  );
  const location = useLocation();

  // 带着 #编号 过来（“问怎么用”指过来的）：直接滚到那一节。外层换页面时先回到顶上，所以等一帧再滚。
  useEffect(() => {
    if (!location.hash) return;
    const frame = requestAnimationFrame(() => {
      document.getElementById(location.hash.slice(1))?.scrollIntoView();
    });
    return () => cancelAnimationFrame(frame);
  }, [location.hash, location.pathname]);

  // 正文里只留了位置的几样（{{setup}}、{{tiers}}、{{stages}}），照应用现在的状态现算。
  const live = {
    setup: <Setup />,
    tiers: (
      <table className="data">
        <thead>
          <tr>
            <th>档</th>
            <th>名字</th>
            <th>什么样的题</th>
          </tr>
        </thead>
        <tbody>
          {tiers.map((tier) => (
            <tr key={tier.id}>
              <td>第 {tier.id} 档</td>
              <td>{tier.name}</td>
              <td className="muted">{tier.note}</td>
            </tr>
          ))}
        </tbody>
      </table>
    ),
    stages: (
      <table className="data">
        <thead>
          <tr>
            <th>学段</th>
            <th>年级</th>
            <th>一次练习按</th>
            <th>一天按</th>
          </tr>
        </thead>
        <tbody>
          {(boot?.stages ?? []).map((stage) => (
            <tr key={stage.id}>
              <td>{stage.name}</td>
              <td>
                {stage.grades
                  .map((grade) => gradeNames.get(grade) ?? grade)
                  .join("、")}
              </td>
              <td>
                {stage.session_minutes.min}–{stage.session_minutes.max} 分钟
              </td>
              <td>{stage.daily_limit_minutes} 分钟</td>
            </tr>
          ))}
        </tbody>
      </table>
    ),
  };

  return (
    <GuideBook source={source} subject={subjectName(subject)} live={live} />
  );
}
