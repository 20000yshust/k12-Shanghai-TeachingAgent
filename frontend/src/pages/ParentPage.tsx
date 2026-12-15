// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, describeError } from "../api";
import { day, moment, span } from "../labels";
import { useStudent } from "../student";
import type { BankOverview, ParentChild, ParentOverview } from "../types";

const SOURCE_WORDS: Record<string, string> = {
  coach: "教练出的",
  paper: "卷子上录的",
};

/** 秒说成“12 分钟”。 */
function minutes(seconds: number): string {
  return `${Math.round(seconds / 60)} 分钟`;
}

export default function ParentPage() {
  const navigate = useNavigate();
  const { students, choose } = useStudent();
  const [view, setView] = useState<ParentOverview | null>(null);
  const [bank, setBank] = useState<BankOverview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.parent.overview(), api.questions.overview()])
      .then(([nextView, nextBank]) => {
        if (cancelled) return;
        setView(nextView);
        setBank(nextBank);
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // 错题本、周计划、成长路线这些页面跟着左侧栏选中的孩子走：先切到这个孩子，再过去。
  function open(child: ParentChild, to: string) {
    choose(child.id);
    navigate(to);
  }

  const children = view?.children ?? [];
  // 只说有数的：贡献了题的、有题只留给自己的。
  const contributed = (bank?.owners ?? [])
    .filter((owner) => owner.shared > 0)
    .map((owner) => `${owner.name}贡献 ${owner.shared} 道`)
    .join("，");
  const kept = (bank?.owners ?? [])
    .filter((owner) => owner.private > 0)
    .map((owner) => `${owner.name} ${owner.private} 道`)
    .join("，");
  const everyone = bank ? bank.public + bank.shared : 0;

  return (
    <>
      <h1 className="page-title">家长总览</h1>
      <p className="muted">
        {view && `${day(view.day)} · `}
        每个孩子今天练了多久、这一周练了多少、有什么在等你。回到这一页会重新读一遍。
      </p>
      {error && <p className="banner danger">{error}</p>}
      {view && students.length === 0 && (
        <section className="card">
          先给孩子建一份档案，这里才会有东西。
          <div className="row">
            <button
              type="button"
              className="button primary"
              onClick={() => navigate("/family")}
            >
              去建档案
            </button>
          </div>
        </section>
      )}
      <section className="cards">
        {children.map((child) => (
          <article
            key={child.id}
            className="student-card"
            style={{ borderColor: child.theme_color }}
          >
            <div className="student-head">
              <span className="student-avatar">{child.avatar}</span>
              <div>
                <h2>
                  {child.name}
                  {child.nickname && (
                    <span className="muted">（{child.nickname}）</span>
                  )}
                </h2>
                <div className="muted">
                  {child.grade_label} · 教练“{child.coach_name}”
                  {child.subjects.length > 0 &&
                    ` · 练${child.subjects.join("、")}`}
                </div>
              </div>
            </div>

            <div>
              <p className="muted small">
                <strong>等你处理</strong>
              </p>
              {child.todo.length === 0 ? (
                <p className="muted small">没有等你处理的事。</p>
              ) : (
                <ul className="history">
                  {child.todo.map((item) => (
                    <li key={`${item.kind}-${item.id}`}>
                      <button
                        type="button"
                        className={
                          item.kind === "week" || item.kind === "promotion"
                            ? "todo-row quiet"
                            : "todo-row"
                        }
                        onClick={() =>
                          // 升年级的提醒直接落到那个孩子的卡片上，面板打开等着。
                          open(
                            child,
                            item.kind === "promotion"
                              ? `/family?promote=${child.id}`
                              : item.to,
                          )
                        }
                      >
                        <span>
                          {item.subject_name ? `${item.subject_name}的` : ""}
                          {item.text}
                        </span>
                        <span className="muted small">
                          {item.kind === "promotion" ? "去升级" : "去处理"}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <dl className="facts">
              <div>
                <dt>今天</dt>
                <dd>
                  练了 {minutes(child.today.used)}，今天排了{" "}
                  {minutes(child.today.limit)}
                </dd>
                <div className="bar" aria-hidden>
                  <span
                    style={{
                      width: `${Math.min(100, (child.today.used / Math.max(child.today.limit, 1)) * 100)}%`,
                    }}
                  />
                </div>
                <dd className="muted small">
                  {!child.today.planned
                    ? "今天还没排计划，孩子打开“今日”就会排"
                    : child.today.total === 0
                      ? "今天没有特别要练的"
                      : `计划 ${child.today.total} 件，做完 ${child.today.done} 件 · ${child.today.status_word}`}
                </dd>
              </div>
              <div>
                <dt>这一周</dt>
                <dd>
                  {child.week
                    ? `练了 ${minutes(child.week.minutes * 60)}，${child.week.sessions} 次`
                    : "这一周还没练过"}
                </dd>
                <dd className="muted small">
                  {child.week_plan
                    ? `${child.week_plan.status_word}，${
                        child.week?.planned
                          ? `计划 ${child.week.planned} 项，做了 ${child.week.done} 项`
                          : "还没排要练什么"
                      }`
                    : "还没排这一周的计划"}
                </dd>
              </div>
              <div>
                <dt>错题</dt>
                <dd>
                  {child.mistakes.due > 0
                    ? `今天该复习 ${child.mistakes.due} 道`
                    : "今天没有到期的复习"}
                </dd>
                <dd className="muted small">
                  错题本 {child.mistakes.open} 道在复习
                  {child.mistakes.mastered > 0 &&
                    `，已经掌握 ${child.mistakes.mastered} 道`}
                </dd>
              </div>
              <div>
                <dt>卷子</dt>
                <dd>
                  {child.to_review.length === 0
                    ? "没有等着讲的卷子"
                    : child.to_review.map((paper) => (
                        <button
                          key={paper.paper_id}
                          type="button"
                          className="link"
                          onClick={() =>
                            open(child, `/papers/${paper.paper_id}`)
                          }
                        >
                          {paper.subject_name ? `${paper.subject_name}的` : ""}
                          《{paper.title}》还剩 {paper.left} 道没讲
                        </button>
                      ))}
                </dd>
                <dd className="muted small">
                  {child.session
                    ? `开着一次${child.session.kind_word}还没结束`
                    : child.last_practised
                      ? `上次练：${moment(child.last_practised)}`
                      : "还没练过"}
                </dd>
              </div>
            </dl>

            <div className="row wrap">
              <button
                type="button"
                className="button ghost"
                onClick={() => open(child, "/mistakes")}
              >
                错题本
              </button>
              <button
                type="button"
                className="button ghost"
                onClick={() => open(child, "/growth")}
              >
                成长路线
              </button>
              {child.week_report ? (
                <button
                  type="button"
                  className="button ghost"
                  onClick={() =>
                    open(child, `/reports/${child.week_report?.id}`)
                  }
                >
                  周报：
                  {span(
                    child.week_report.period_start,
                    child.week_report.period_end,
                  )}
                </button>
              ) : (
                <span className="muted small">这一周还没有周报</span>
              )}
              {child.session ? (
                <button
                  type="button"
                  className="button ghost"
                  onClick={() => open(child, `/practice/${child.session?.id}`)}
                >
                  回到那次{child.session.kind_word}
                </button>
              ) : (
                <button
                  type="button"
                  className="button ghost"
                  onClick={() => open(child, "/today")}
                >
                  去“今日”
                </button>
              )}
            </div>
            <p className="muted small">
              {child.setup ? (
                <button
                  type="button"
                  className="link"
                  onClick={() =>
                    open(
                      child,
                      `/start?subject=${child.setup?.next_subject ?? ""}`,
                    )
                  }
                >
                  初始化还差一步：{child.setup.next}
                </button>
              ) : (
                "初始化做完了"
              )}
              {" · "}
              {child.share_questions
                ? "他的题贡献到公共题库"
                : "他的题只留在他自己的题库里"}
              {(child.questions.shared > 0 || child.questions.private > 0) &&
                `（${child.questions.shared} 道大家能练，${child.questions.private} 道只留给自己）`}
            </p>
          </article>
        ))}
      </section>

      {bank && (
        <section className="card">
          <h2>题库</h2>
          <p>
            谁都能练的有 <strong>{everyone}</strong> 道
            {contributed && <span className="muted">（{contributed}）</span>}
            ；只留在孩子自己题库里的有 <strong>{bank.private}</strong> 道
            {kept && <span className="muted">（{kept}）</span>}
          </p>
          <p className="muted small">
            来源：
            {Object.entries(bank.sources)
              .map(
                ([source, count]) =>
                  `${SOURCE_WORDS[source] ?? source} ${count} 道`,
              )
              .join("，") || "还没有题"}
            {bank.tags.length > 0 && (
              <>
                {" · 标签："}
                {bank.tags
                  .map((item) => `${item.tag} ${item.count} 道`)
                  .join("，")}
              </>
            )}
          </p>
          <p className="muted small">
            “题目贡献到公共库”在“档案与设置”页的“档案”里改，当场生效：关上以后，他的题马上只剩他自己能练。
          </p>
          <div className="row wrap">
            <button
              type="button"
              className="button"
              onClick={() => navigate("/parent?tab=pending&list=questions")}
            >
              去题库抽检
            </button>
            <button
              type="button"
              className="button"
              onClick={() => navigate("/family")}
            >
              档案与设置
            </button>
          </div>
        </section>
      )}
    </>
  );
}
