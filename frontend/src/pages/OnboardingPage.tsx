// 作者: Niles Yang，商用必究
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, describeError } from "../api";
import { useBoot } from "../boot";
import { useStudent } from "../student";
import type {
  OnboardingKey,
  OnboardingView,
  ProgressChapter,
  Student,
} from "../types";

type State = ProgressChapter["state"];

const CHOICES: { value: State; label: string }[] = [
  { value: "taught", label: "学过了" },
  { value: "current", label: "正在学" },
  { value: "", label: "还没讲" },
];

export default function OnboardingPage() {
  const { current, subject, chooseSubject } = useStudent();
  const [params] = useSearchParams();
  const wanted = params.get("subject") ?? "";
  // 从“今日”页的“去标一下”点进来的，地址栏里带着学科：侧栏也换到这一科，两边说的是同一科。
  useEffect(() => {
    if (wanted) chooseSubject(wanted);
    // 只看地址栏里的学科变没变。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted]);
  // 按孩子和学科绑定：换了哪一样，向导都从头来。初始化是按科做的。
  return (
    <Wizard
      key={`${current?.id ?? 0}:${subject}`}
      student={current}
      subject={subject}
    />
  );
}

function Wizard({
  student,
  subject,
}: {
  student: Student | null;
  subject: string;
}) {
  const { students, choose, chooseSubject, refresh } = useStudent();
  const [view, setView] = useState<OnboardingView | null>(null);
  // 停在哪一步：没点过就跟着后端说的“接下来该做的”走。
  const [step, setStep] = useState<OnboardingKey | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (student === null) return;
    api.onboarding
      .view(student.id, subject)
      .then(setView)
      .catch((reason) => setError(describeError(reason)));
  }, [student, subject]);

  const currentStep: OnboardingKey =
    step ?? view?.steps.find((entry) => entry.current)?.key ?? "profile";

  // 仅在录卷子这一步等待后台读完，隔一会儿看一眼；其余步骤不空转轮询。
  useEffect(() => {
    if (student === null || currentStep !== "paper") return;
    const timer = window.setInterval(() => {
      api.onboarding
        .view(student.id, subject)
        .then(setView)
        .catch(() => {
          // 看一眼失败不打紧，下一回再看。
        });
    }, 2500);
    return () => window.clearInterval(timer);
  }, [student, subject, currentStep]);

  if (student === null) {
    return (
      <>
        <h1 className="page-title">开始用</h1>
        <p className="muted">
          第一次用，花几分钟告诉教练两件事：学校讲到哪了，孩子最近一份卷子做得怎么样。
          先给孩子建一份档案。
        </p>
        {error && <p className="banner danger">{error}</p>}
        <NewProfile
          onCreated={async (id) => {
            await refresh();
            choose(id);
          }}
          onError={setError}
        />
      </>
    );
  }
  if (!view) return <h1 className="page-title">开始用</h1>;

  const at: OnboardingKey =
    step ?? view.steps.find((entry) => entry.current)?.key ?? "profile";
  // 这一科弄完以后还有哪一科没弄：接着弄它，都弄完了才去练。
  const more =
    view.subjects.find(
      (row) =>
        !(row.progress && row.paper && row.report) && row.id !== view.subject,
    ) ?? null;
  const go = (key: OnboardingKey) => {
    setError(null);
    setStep(key);
  };

  return (
    <>
      <h1 className="page-title">开始用</h1>
      <p className="muted">
        四步做完，{view.subject_name}
        这一科教练就知道从哪里教起。哪一步都能先跳过，以后在“档案与设置”页的“档案”里接着做。
      </p>
      {view.subjects.length > 1 && (
        <div className="row wrap">
          <span className="muted small">初始化是按科做的，点一下换一科：</span>
          {view.subjects.map((row) => (
            <button
              key={row.id}
              type="button"
              className={row.id === view.subject ? "chip selected" : "chip"}
              onClick={() => chooseSubject(row.id)}
            >
              {row.name}
              {row.progress && row.paper && row.report ? " ✓" : ""}
            </button>
          ))}
        </div>
      )}
      {error && <p className="banner danger">{error}</p>}

      <ol className="stepper">
        {view.steps.map((entry, index) => (
          <li
            key={entry.key}
            className={entry.key === at ? "active" : entry.done ? "done" : ""}
          >
            <button type="button" onClick={() => go(entry.key)}>
              <span className="stepper-dot">
                {entry.done ? "✓" : index + 1}
              </span>
              <span>{entry.title}</span>
            </button>
          </li>
        ))}
      </ol>

      {at === "profile" && (
        <ProfileStep
          student={student}
          students={students}
          onChoose={(id) => choose(id)}
          onCreated={async (id) => {
            await refresh();
            choose(id);
          }}
          onError={setError}
          onNext={() => go("progress")}
        />
      )}
      {at === "progress" && (
        <ProgressStep
          key={JSON.stringify(view.progress)}
          view={view}
          onSaved={(next) => {
            setView(next);
            setStep("paper");
          }}
          // 载入了知识库：留在这一步重新读，不往后走。
          onReload={setView}
          onError={setError}
          onSkip={() => go("paper")}
        />
      )}
      {at === "paper" && (
        <PaperStep
          view={view}
          onNext={() => go("report")}
          onBack={() => go("progress")}
        />
      )}
      {at === "report" && (
        <ReportStep
          view={view}
          more={more}
          onBack={() => go("paper")}
          onError={setError}
          onFinished={async () => {
            await refresh();
          }}
        />
      )}
    </>
  );
}

/** 建一份档案只要三样：名字、年级、教练怎么称呼。其余的以后在“档案与设置”页的“档案”里改。 */
function NewProfile({
  onCreated,
  onError,
  compact = false,
}: {
  onCreated: (id: number) => Promise<void>;
  onError: (message: string) => void;
  compact?: boolean;
}) {
  const boot = useBoot();
  const [draft, setDraft] = useState({
    name: "",
    grade: 6,
    coach_name: "教练",
  });
  const [busy, setBusy] = useState(false);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      const created = await api.students.create({
        name: draft.name.trim(),
        nickname: "",
        grade: draft.grade,
        coach_name: draft.coach_name.trim() || "教练",
        avatar: "🦊",
        theme_color: "#3b6ef5",
        daily_limit_minutes: null,
        // 练哪几科照年级走默认，以后在档案里改。
        selected_subjects: [],
      });
      await onCreated(created.id);
    } catch (reason) {
      onError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  const form = (
    <form onSubmit={create} className="stack">
      <div className="grid-2">
        <label className="field">
          <span>名字</span>
          <input
            autoFocus
            value={draft.name}
            maxLength={50}
            placeholder="孩子的名字或称呼"
            onChange={(event) =>
              setDraft({ ...draft, name: event.target.value })
            }
          />
        </label>
        <label className="field">
          <span>年级</span>
          <select
            value={draft.grade}
            onChange={(event) =>
              setDraft({ ...draft, grade: Number(event.target.value) })
            }
          >
            {boot?.grades.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>教练昵称</span>
          <input
            value={draft.coach_name}
            maxLength={30}
            onChange={(event) =>
              setDraft({ ...draft, coach_name: event.target.value })
            }
          />
        </label>
      </div>
      <div className="row">
        <button
          className="button primary"
          type="submit"
          disabled={busy || !draft.name.trim()}
        >
          {compact ? "再建一份" : "建立档案，下一步"}
        </button>
      </div>
    </form>
  );

  if (compact) {
    return (
      <details className="item-more">
        <summary>再建一份档案</summary>
        {form}
      </details>
    );
  }
  return <section className="card">{form}</section>;
}

function ProfileStep({
  student,
  students,
  onChoose,
  onCreated,
  onError,
  onNext,
}: {
  student: Student;
  students: Student[];
  onChoose: (id: number) => void;
  onCreated: (id: number) => Promise<void>;
  onError: (message: string) => void;
  onNext: () => void;
}) {
  const { subjectName } = useStudent();
  return (
    <section className="card stack">
      <h2>第 1 步：建档</h2>
      <p>
        现在是{" "}
        <strong>
          {student.avatar} {student.name}
        </strong>
        ，{student.grade_label}，教练“{student.coach_name}”。练这几科：
        {student.subjects.map((id) => subjectName(id)).join("、")}。
      </p>
      {students.length > 1 && (
        <div className="row wrap">
          <span className="muted small">换一个孩子：</span>
          {students.map((other) => (
            <button
              key={other.id}
              type="button"
              className={other.id === student.id ? "chip selected" : "chip"}
              onClick={() => onChoose(other.id)}
            >
              {other.avatar} {other.name}
            </button>
          ))}
        </div>
      )}
      {students.length < 2 && (
        <div className="field">
          <span className="muted small">家里还有一个孩子？</span>
          <NewProfile compact onCreated={onCreated} onError={onError} />
        </div>
      )}
      <p className="muted small">
        每日时长、练哪几科、头像这些以后在“档案与设置”页的“档案”里改。
      </p>
      <div className="row">
        <button type="button" className="button primary" onClick={onNext}>
          下一步：学校讲到哪了
        </button>
      </div>
    </section>
  );
}

function ProgressStep({
  view,
  onSaved,
  onReload,
  onError,
  onSkip,
}: {
  view: OnboardingView;
  onSaved: (next: OnboardingView) => void;
  onReload: (next: OnboardingView) => void;
  onError: (message: string) => void;
  onSkip: () => void;
}) {
  const chapters = view.progress.chapters;
  const [states, setStates] = useState<Record<string, State>>(() =>
    Object.fromEntries(chapters.map((chapter) => [chapter.key, chapter.state])),
  );
  const [cursor, setCursor] = useState(
    chapters.find((chapter) => chapter.state === "current")?.key ??
      chapters[0]?.key ??
      "",
  );
  const [busy, setBusy] = useState(false);

  function mark(key: string, state: State) {
    setStates((current) => {
      const next = { ...current, [key]: state };
      // 正在学的只能有一章：新点的那章顶替原来的，原来那章就算学过了。
      if (state === "current") {
        for (const [other, value] of Object.entries(current)) {
          if (value === "current" && other !== key) next[other] = "taught";
        }
      }
      return next;
    });
  }

  // 学校多半按课本顺序讲：说出正在学第几章，前面的就都算学过了。
  function fill() {
    const at = chapters.findIndex((chapter) => chapter.key === cursor);
    setStates(
      Object.fromEntries(
        chapters.map((chapter, index) => [
          chapter.key,
          index < at ? "taught" : index === at ? "current" : "",
        ]),
      ),
    );
  }

  async function save() {
    setBusy(true);
    try {
      onSaved(
        await api.onboarding.setProgress(view.student_id, {
          chapters: states,
          subject: view.subject,
        }),
      );
    } catch (reason) {
      onError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  // 这一科的知识库还没载入：对着课本目录标之前先载入。
  async function load() {
    setBusy(true);
    try {
      await api.kb.load(view.subject);
      onReload(await api.onboarding.view(view.student_id, view.subject));
    } catch (reason) {
      onError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  const taught = chapters.filter(
    (chapter) =>
      states[chapter.key] === "taught" || states[chapter.key] === "current",
  );
  const taughtKps = taught.reduce(
    (total, chapter) => total + chapter.kp_count,
    0,
  );

  if (chapters.length === 0) {
    return (
      <section className="card stack">
        <h2>第 2 步：学校{view.subject_name}讲到哪了</h2>
        <p className="banner info">
          {view.subject_name}的知识库还没载入，载入了才能对着课本目录标。
        </p>
        <div className="row wrap">
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void load()}
          >
            {busy ? "正在载入…" : "载入"}
          </button>
          <button type="button" className="button ghost" onClick={onSkip}>
            先不说，跳过
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="card stack">
      <h2>第 2 步：学校{view.subject_name}讲到哪了</h2>
      <p className="muted">
        对着孩子的{view.subject_name}
        课本目录，把讲过的章点出来。以前年级的都算学过，不用标；没讲的章教练不会主动出题。
      </p>
      <div className="row wrap">
        <span className="muted small">学校按课本顺序讲，正在学</span>
        <select
          value={cursor}
          onChange={(event) => setCursor(event.target.value)}
          aria-label="正在学第几章"
        >
          {chapters.map((chapter) => (
            <option key={chapter.key} value={chapter.key}>
              {chapter.label}
            </option>
          ))}
        </select>
        <button type="button" className="button" onClick={fill}>
          前面的都算学过了
        </button>
      </div>

      <div className="chapter-list">
        {chapters.map((chapter) => (
          <div key={chapter.key} className="chapter-row">
            <div>
              <strong>{chapter.label}</strong>
              <span className="muted small">　{chapter.kp_count} 个知识点</span>
            </div>
            <div className="segmented">
              {CHOICES.map((choice) => (
                <button
                  key={choice.value || "new"}
                  type="button"
                  className={
                    states[chapter.key] === choice.value ? "selected" : ""
                  }
                  onClick={() => mark(chapter.key, choice.value)}
                >
                  {choice.label}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
      <p className="muted">
        本年级 {view.progress.grade_kps} 个知识点，学校讲到过 {taughtKps} 个
        {taught.some((chapter) => states[chapter.key] === "current") &&
          "，其中有一章正在学"}
        。学校跳着讲的，就一章一章点。
      </p>
      <div className="row wrap">
        <button
          type="button"
          className="button primary"
          disabled={busy}
          onClick={() => void save()}
        >
          {busy ? "正在记…" : "记下来，下一步"}
        </button>
        <button
          type="button"
          className="button ghost"
          disabled={busy}
          onClick={onSkip}
        >
          先不说，跳过
        </button>
        {view.progress.set && (
          <span className="muted small">改过之后以这次为准。</span>
        )}
      </div>
    </section>
  );
}

function PaperStep({
  view,
  onNext,
  onBack,
}: {
  view: OnboardingView;
  onNext: () => void;
  onBack: () => void;
}) {
  const paper = view.paper;
  let word: string;
  // 录卷子的页面按这个孩子现在选的学科预选；地址栏里再带一次，稳当。
  let action: { to: string; label: string } | null = {
    to: `/papers?subject=${view.subject}`,
    label: "去录卷子",
  };
  if (paper === null) {
    word = "还没录过卷子。";
  } else if (paper.status === "importing") {
    word = `“${paper.title || "这份卷子"}”正在读卷面，读完会停下来等你核对。`;
    action = null;
  } else if (paper.status === "confirming") {
    word = `“${paper.title || "这份卷子"}”读好了，在等你对着卷面核对。`;
    action = { to: `/papers/${paper.id}`, label: "去核对" };
  } else if (paper.status === "failed") {
    word = `“${paper.title || "这份卷子"}”读不出来。换一份清楚一点的，照片或 PDF 都行。`;
  } else if (view.answered) {
    word = `“${paper.title || "这份卷子"}”已经入库，起点报告也写好了。`;
    action = null;
  } else {
    word = `“${paper.title || "这份卷子"}”是空白卷，只把题收进了题库。定位起点要一份做过的卷子。`;
    action = {
      to: `/papers?subject=${view.subject}`,
      label: "再录一份做过的",
    };
  }

  return (
    <section className="card stack">
      <h2>第 3 步：录一份做过的卷子</h2>
      <p className="muted">
        找一份最近考过或做过的{view.subject_name}
        卷子，最好有对错标记：学校发的卷子、练习册上的一页都行。
        系统读出每道题和孩子的作答，你对着卷面核一遍，它就知道孩子现在站在哪里。
      </p>
      <p className={view.answered ? "banner ok" : "banner info"}>{word}</p>
      <div className="row wrap">
        {action && (
          <Link className="button primary" to={action.to}>
            {action.label}
          </Link>
        )}
        {!action && !view.answered && paper?.status === "importing" && (
          <span className="muted small">这一页会自己更新，不用刷新。</span>
        )}
        {view.answered ? (
          <button type="button" className="button primary" onClick={onNext}>
            下一步：看起点报告
          </button>
        ) : (
          <>
            <button type="button" className="button ghost" onClick={onNext}>
              现在手边没有，先跳过
            </button>
            <span className="muted small">
              录完卷子回到这里，或者从“档案与设置”页的“档案”里点“继续初始化”。
            </span>
          </>
        )}
        <button type="button" className="button ghost" onClick={onBack}>
          上一步
        </button>
      </div>
    </section>
  );
}

function ReportStep({
  view,
  more,
  onBack,
  onError,
  onFinished,
}: {
  view: OnboardingView;
  /** 这一科之后还有哪一科没初始化。 */
  more: { id: string; name: string } | null;
  onBack: () => void;
  onError: (message: string) => void;
  onFinished: () => Promise<void>;
}) {
  const navigate = useNavigate();
  const { chooseSubject } = useStudent();
  const [busy, setBusy] = useState(false);
  const found = view.inference;

  async function finish() {
    setBusy(true);
    try {
      await api.onboarding.finish(view.student_id);
      await onFinished();
      // 还有别的科没初始化：接着弄下一科。都弄完了才去练。
      if (more) chooseSubject(more.id);
      else navigate("/today");
    } catch (reason) {
      onError(describeError(reason));
      setBusy(false);
    }
  }

  if (found === null) {
    return (
      <section className="card stack">
        <h2>第 4 步：{view.subject_name}的起点报告</h2>
        <p>
          {view.subject_name}
          还没有起点报告：它要等一份做过的卷子入库之后才写得出来。
        </p>
        <p className="muted">
          不录也能开始练。教练从第 3
          档出起，练几次同样知道孩子的水平；卷子以后随时可以补录。
        </p>
        <div className="row wrap">
          <Link
            className="button primary"
            to={`/papers?subject=${view.subject}`}
          >
            去录卷子
          </Link>
          <Link className="button" to="/today">
            先这样，开始练
          </Link>
          {more && (
            <button
              type="button"
              className="button"
              onClick={() => chooseSubject(more.id)}
            >
              先弄{more.name}
            </button>
          )}
          <button type="button" className="button ghost" onClick={onBack}>
            上一步
          </button>
        </div>
      </section>
    );
  }

  const nameOf = new Map(found.ability.map((row) => [row.kp_id, row.kp_name]));
  return (
    <section className="card stack">
      <h2>第 4 步：{view.subject_name}的起点报告</h2>
      <div className="row stats">
        <div className="stat">
          <strong>
            {found.grade_taught_kps} / {found.grade_kps}
          </strong>{" "}
          本年级讲到的知识点
        </div>
        <div className="stat">
          <strong>{found.top_tier ? `第 ${found.top_tier} 档` : "—"}</strong>
          练得最好的知识点现在到的档
        </div>
      </div>
      <p className="muted">
        {found.current.length > 0
          ? `正在学：${found.current.join("、")}。`
          : "没有标出正在学的章。"}
        下面的档位是照卷子定的：卷子上全对的知识点，从做对过的最高一档再往上一档练；错过的从第
        3 档练起。练几次之后还会自己调。
      </p>

      <div className="row wrap">
        <span className="muted small">有记录的知识点，从第几档练起：</span>
        {found.ability.map((row) => (
          <span
            key={row.kp_id}
            className="chip selected"
            title={`做过 ${row.attempts} 次，对 ${row.correct} 次`}
          >
            {row.kp_name} · 第 {row.tier} 档
          </span>
        ))}
      </div>
      {found.focus.length > 0 && (
        <p>
          先补这几个：
          {found.focus.map((kp_id) => (
            <span key={kp_id} className="chip">
              {nameOf.get(kp_id) ?? kp_id}
            </span>
          ))}
        </p>
      )}
      <div className="row wrap">
        <button
          type="button"
          className="button primary"
          disabled={busy}
          onClick={() => void finish()}
        >
          {busy
            ? "正在…"
            : more
              ? `${view.subject_name}好了，接着弄${more.name}`
              : view.state === "active"
                ? "回到练习"
                : "好了，开始练"}
        </button>
        {view.report && (
          <Link className="button" to={`/reports/${view.report.id}`}>
            看起点报告
          </Link>
        )}
        <button type="button" className="button ghost" onClick={onBack}>
          上一步
        </button>
      </div>
    </section>
  );
}
