// 作者: Niles Yang，商用必究
import { Fragment, useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, describeError } from "../api";
import ProfilePanel from "../components/ProfilePanel";
import PromotionSheet from "../components/PromotionSheet";
import { rememberedSubject, subjectName, useStudent } from "../student";
import type {
  Boot,
  ProfileOverview,
  ProfileSubjectScore,
  Student,
} from "../types";

const COLORS = [
  "#3b6ef5",
  "#e0653a",
  "#1a9c6b",
  "#8b5cf6",
  "#d6458a",
  "#0e8fa8",
];

const ONBOARDING: Record<string, string> = {
  created: "待初始化",
  papers_entered: "已录试卷",
  calibrated: "已定位起点",
  active: "使用中",
};

const DATE = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

export default function StudentsPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const { choose, refresh } = useStudent();
  const [boot, setBoot] = useState<Boot | null>(null);
  const [students, setStudents] = useState<Student[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  // 正在给哪个孩子看“升年级”。家长总览上的提醒会带着 ?promote=编号 过来。
  const [promoting, setPromoting] = useState<number | null>(() => {
    const wanted = Number(params.get("promote"));
    return wanted > 0 ? wanted : null;
  });
  // 每个孩子学的每一科各多少分（学科画像）。
  const [scores, setScores] = useState<Record<number, ProfileOverview>>({});
  // 正在给哪个孩子看学科画像、看哪一科。别的页面会带着 ?profile=编号 过来。
  const [profiling, setProfiling] = useState<{
    student: number;
    subject: string;
  } | null>(() => {
    const wanted = Number(params.get("profile"));
    return wanted > 0
      ? { student: wanted, subject: params.get("subject") ?? "" }
      : null;
  });
  // 用户自己挑过头像或主题色之后，加载时的自动挑选就不再覆盖他的选择。
  const customised = useRef(false);
  const [draft, setDraft] = useState({
    name: "",
    nickname: "",
    grade: 6,
    coach_name: "教练",
    avatar: "🦊",
    theme_color: COLORS[0],
    daily_limit_minutes: "",
    subjects: [] as string[],
  });
  // “练哪几科”自己改过没有：没改过就跟着年级走默认的，存进去的是“照年级”。
  const subjectsTouched = useRef(false);

  // 这个年级按开课起点开了哪些学科（与后端 subjects.started 的 first <= grade 对齐）。
  function opened(grade: number): string[] {
    const all = boot?.subjects ?? [];
    const started = all.filter(
      (subject) =>
        subject.grades.length > 0 && Math.min(...subject.grades) <= grade,
    );
    return (started.length > 0 ? started : all).map((subject) => subject.id);
  }

  async function load() {
    const [nextBoot, nextStudents] = await Promise.all([
      api.boot(),
      api.students.list(),
    ]);
    setBoot(nextBoot);
    setStudents(nextStudents);
    if (!customised.current) {
      setDraft((current) => ({
        ...current,
        avatar:
          nextBoot.avatars.find(
            (avatar) => !nextStudents.some((s) => s.avatar === avatar),
          ) ?? current.avatar,
        theme_color:
          COLORS.find(
            (color) => !nextStudents.some((s) => s.theme_color === color),
          ) ?? current.theme_color,
      }));
    }
    if (!subjectsTouched.current) {
      setDraft((current) => ({
        ...current,
        subjects: opened(current.grade),
      }));
    }
    // 左侧栏“练哪一科”的那一栏跟着档案走。
    void refresh();
    // 每一科的分各自去读：读不出来不影响这一页别的部分。
    Promise.all(
      nextStudents.map(
        async (student) =>
          [student.id, await api.students.profileOverview(student.id)] as const,
      ),
    )
      .then((rows) => setScores(Object.fromEntries(rows)))
      .catch(() => {});
  }

  useEffect(() => {
    load().catch((reason) => setError(describeError(reason)));
    // load 每次渲染都是新函数，不放进依赖里。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const grade =
    boot?.grades.find((option) => option.value === draft.grade) ?? null;
  const stage =
    boot?.stages.find((option) => option.id === grade?.stage.id) ?? null;

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      const limit = draft.daily_limit_minutes.trim();
      await api.students.create({
        name: draft.name.trim(),
        nickname: draft.nickname.trim(),
        grade: draft.grade,
        coach_name: draft.coach_name.trim() || "教练",
        avatar: draft.avatar,
        theme_color: draft.theme_color,
        daily_limit_minutes: limit ? Number(limit) : null,
        // 没自己改过就不写死名单：照年级走默认，升到开了新课的年级自己加上。
        selected_subjects: subjectsTouched.current ? draft.subjects : [],
      });
      setDraft((current) => ({
        ...current,
        name: "",
        nickname: "",
        // 教练是每个孩子自己的，下一个孩子不该默认沿用上一个的教练昵称。
        coach_name: "教练",
        daily_limit_minutes: "",
        subjects: opened(current.grade),
      }));
      customised.current = false;
      subjectsTouched.current = false;
      setError(null);
      await load();
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function share(student: Student, share_questions: boolean) {
    try {
      await api.students.update(student.id, { share_questions });
      await load();
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  // 改一个孩子练哪几科。至少留一科。改过以后名单就写死了，升年级的时候新开的课会问要不要加。
  async function pick(student: Student, subjectId: string, on: boolean) {
    setBusy(true);
    try {
      const next = on
        ? [...student.subjects, subjectId]
        : student.subjects.filter((id) => id !== subjectId);
      await api.students.update(student.id, { selected_subjects: next });
      await load();
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  /** 哪一科主攻：份数多的，排计划时多排几回（见后端 planning.weight_of）。
   *  改了以后这两周还没定的周计划会照新的份数重排。 */
  async function weigh(student: Student, subjectId: string, share: number) {
    setBusy(true);
    try {
      await api.students.update(student.id, {
        subject_weights: {
          ...(student.subject_weights ?? {}),
          [subjectId]: share,
        },
      });
      await load();
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function archive(student: Student) {
    const message = `归档“${student.name}”的档案？它会从列表里消失，数据保留。`;
    if (!window.confirm(message)) return;
    try {
      await api.students.remove(student.id);
      await load();
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  function closePromotion() {
    setPromoting(null);
    // 网址上的 ?promote= 一并去掉，下次刷新不会再弹出来；页里开着哪一栏（?tab=）留着，页面不会跳回顶上。
    if (params.has("promote")) {
      const next = new URLSearchParams(params);
      next.delete("promote");
      setParams(next, { replace: true });
    }
  }

  // 学科画像里每一科的标签。分还没读出来以前先只有名字。
  function subjectRows(student: Student): ProfileSubjectScore[] {
    return (
      scores[student.id]?.subjects ??
      student.subjects.map((id) => ({
        subject: id,
        name: subjectName(boot, id),
        score: null,
        band: "",
        kps: 0,
      }))
    );
  }

  // 画像面板现在看的是哪一科：没指定、或者这个孩子已经不学那一科了，就看他学的第一科。
  function profileSubject(student: Student): string {
    const wanted = profiling?.subject ?? "";
    return student.subjects.includes(wanted)
      ? wanted
      : (student.subjects[0] ?? "math");
  }

  function openProfile(student: Student, subject = "") {
    // 没说看哪一科，就看他上次在左侧栏“练哪一科”里选的那一科。
    const remembered = rememberedSubject(student.id) ?? "";
    const picked =
      [subject, remembered].find((id) => student.subjects.includes(id)) ??
      student.subjects[0] ??
      "math";
    setProfiling({ student: student.id, subject: picked });
  }

  function closeProfile() {
    setProfiling(null);
    if (!params.has("profile")) return;
    const next = new URLSearchParams(params);
    next.delete("profile");
    next.delete("subject");
    setParams(next, { replace: true });
  }

  return (
    <>
      <h1 className="page-title">学生档案</h1>
      <p className="muted">
        每个孩子一份档案，掌握度、记忆、错题本、计划互相隔离。知识图谱由所有档案共用；题库里，教练给谁出的、从谁的卷子上录的题就归谁，开着他下面的开关才分享给别人。
      </p>
      <p className="muted">
        练哪几科按年级默认开启：预备班起开设数学、语文、英语、历史、思想政治、地理，八年级起加上物理、化学、生命科学（物理化学按上海考纲起于八/九年级）。不学的在卡片上去掉。每年期末考完，点卡片上的“升年级”：学段、新开的课、这一学年的账，一次换好。
      </p>
      <p className="muted">
        卡片上的“学科画像”是每一科现在大概什么水平：满分 100
        分是拔高拓展的水平（高中按清北算，初中按竞赛拓展算），比考试的满分难得多。按练习和卷子上的记录算，练完自己会更新，点一科能看能力六边形和增长曲线。
      </p>
      {error && <p className="banner danger">{error}</p>}

      {students.length > 0 && (
        <section className="cards">
          {students.map((student) => (
            <Fragment key={student.id}>
              <article
                className="student-card"
                style={{ borderColor: student.theme_color }}
              >
                <div className="student-head">
                  <span className="student-avatar">{student.avatar}</span>
                  <div>
                    <h2>
                      {student.name}
                      {student.nickname &&
                        student.nickname !== student.name && (
                          <span className="muted">（{student.nickname}）</span>
                        )}
                    </h2>
                    <div className="muted">
                      {student.grade_label} · {student.stage.name} · 教练“
                      {student.coach_name}”
                    </div>
                  </div>
                </div>
                <div className="row wrap">
                  <span className="muted small">练哪几科：</span>
                  {(boot?.subjects ?? []).map((subject) => {
                    const on = student.subjects.includes(subject.id);
                    return (
                      <label
                        key={subject.id}
                        className="checkbox small"
                        title={
                          subject.grades.includes(student.grade)
                            ? ""
                            : "这个年级还没开这一科。勾上就是提前学。"
                        }
                      >
                        <input
                          type="checkbox"
                          checked={on}
                          disabled={
                            busy || (on && student.subjects.length === 1)
                          }
                          onChange={(event) =>
                            void pick(student, subject.id, event.target.checked)
                          }
                        />
                        {subject.name}
                      </label>
                    );
                  })}
                </div>
                {/* 学好几科的：哪一科主攻。各科照常是各一份，主攻的那科排计划时多排。 */}
                {student.subjects.length > 1 && (
                  <div className="row wrap">
                    <span className="muted small">主攻哪科：</span>
                    {student.subjects.map((id) => (
                      <label key={id} className="field inline weight">
                        <span>{subjectName(boot, id)}</span>
                        <select
                          aria-label={`${subjectName(boot, id)}排几份`}
                          value={String(student.subject_weights?.[id] ?? 1)}
                          disabled={busy}
                          onChange={(event) =>
                            void weigh(student, id, Number(event.target.value))
                          }
                        >
                          {[1, 2, 3, 4, 5].map((share) => (
                            <option key={share} value={share}>
                              {share === 1 ? "照常" : `${share} 份`}
                            </option>
                          ))}
                        </select>
                      </label>
                    ))}
                  </div>
                )}
                <div className="row wrap">
                  <span className="muted small">学科画像：</span>
                  {subjectRows(student).map((row) => {
                    const open =
                      profiling?.student === student.id &&
                      profileSubject(student) === row.subject;
                    return (
                      <button
                        key={row.subject}
                        type="button"
                        className={open ? "chip selected" : "chip"}
                        title="这一科现在什么水平（满分 100 是这个学段拔高拓展的水平）、强在哪、这阵子涨了多少"
                        onClick={() => openProfile(student, row.subject)}
                      >
                        {row.name}{" "}
                        <strong>
                          {row.score !== null
                            ? row.score.toFixed(1)
                            : student.id in scores
                              ? "还没练"
                              : ""}
                        </strong>
                      </button>
                    );
                  })}
                </div>
                <label
                  className="checkbox small"
                  title="教练给他出的题、从他的卷子上录进来的题，别的孩子也能练到；孩子的作答不会。关着就只留在他自己的题库里。"
                >
                  <input
                    type="checkbox"
                    checked={student.share_questions}
                    onChange={(event) => share(student, event.target.checked)}
                  />
                  题目贡献到公共库
                </label>
                <div className="row between">
                  <span className="badge muted">
                    {ONBOARDING[student.onboarding_state] ??
                      student.onboarding_state}
                  </span>
                  <div className="row">
                    {student.promotion.to_grade !== null && (
                      <button
                        className={
                          student.promotion.due
                            ? "button primary"
                            : "button ghost"
                        }
                        title="归档这一学年，写一份衔接报告，换成新年级的学段和学科，重排计划"
                        onClick={() => setPromoting(student.id)}
                      >
                        {student.promotion.due ? "升年级（新学年）" : "升年级"}
                      </button>
                    )}
                    {student.onboarding_state !== "active" && (
                      <button
                        className="button ghost"
                        title="建档 → 学校讲到哪了 → 录一份做过的卷子 → 起点报告"
                        onClick={() => {
                          choose(student.id);
                          navigate("/start");
                        }}
                      >
                        {student.onboarding_state === "created"
                          ? "开始初始化"
                          : "继续初始化"}
                      </button>
                    )}
                    <span className="muted nowrap">
                      建于 {DATE.format(new Date(student.created_at))}
                    </span>
                    <button
                      type="button"
                      className="button ghost"
                      onClick={() =>
                        setEditing((cur) =>
                          cur === student.id ? null : student.id,
                        )
                      }
                    >
                      编辑
                    </button>
                    <button
                      className="button ghost danger-text"
                      onClick={() => archive(student)}
                    >
                      归档
                    </button>
                  </div>
                </div>
              </article>
              {editing === student.id && (
                <div className="card-span">
                  <EditStudentSheet
                    student={student}
                    avatars={boot?.avatars ?? ["🦊"]}
                    onSaved={async () => {
                      setEditing(null);
                      await load();
                    }}
                    onClose={() => setEditing(null)}
                  />
                </div>
              )}
              {promoting === student.id && (
                // 面板占满一整行，紧跟在这个孩子的卡片下面。
                <div className="card-span">
                  <PromotionSheet
                    student={student}
                    onDone={load}
                    onClose={closePromotion}
                  />
                </div>
              )}
              {profiling?.student === student.id && (
                // 学科画像也占满一整行，紧跟在这个孩子的卡片下面。
                <div className="card-span">
                  <ProfilePanel
                    student={student}
                    subjects={subjectRows(student)}
                    ready={student.id in scores}
                    subject={profileSubject(student)}
                    onSubject={(subject) =>
                      setProfiling({ student: student.id, subject })
                    }
                    onClose={closeProfile}
                  />
                </div>
              )}
            </Fragment>
          ))}
        </section>
      )}

      <section className="card">
        <h2>{students.length === 0 ? "先建第一个档案" : "新建档案"}</h2>
        <form onSubmit={create} className="stack">
          <div className="grid-2">
            <label className="field">
              <span>名字</span>
              <input
                autoFocus
                value={draft.name}
                placeholder="孩子的名字或称呼"
                onChange={(event) =>
                  setDraft({ ...draft, name: event.target.value })
                }
              />
            </label>
            <label className="field">
              <span>小名（可选）</span>
              <input
                value={draft.nickname}
                onChange={(event) =>
                  setDraft({ ...draft, nickname: event.target.value })
                }
              />
            </label>
            <label className="field">
              <span>年级</span>
              <select
                value={draft.grade}
                onChange={(event) => {
                  const grade = Number(event.target.value);
                  setDraft({
                    ...draft,
                    grade,
                    // 没自己改过学科的，换了年级就照新年级的默认来。
                    subjects: subjectsTouched.current
                      ? draft.subjects
                      : opened(grade),
                  });
                }}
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
                onChange={(event) =>
                  setDraft({ ...draft, coach_name: event.target.value })
                }
              />
            </label>
            <label className="field">
              <span>每天练多久（分钟，按它排计划；可留空）</span>
              <input
                type="number"
                min={5}
                max={300}
                value={draft.daily_limit_minutes}
                placeholder={
                  stage ? `学段默认 ${stage.daily_limit_minutes}` : ""
                }
                onChange={(event) =>
                  setDraft({
                    ...draft,
                    daily_limit_minutes: event.target.value,
                  })
                }
              />
            </label>
          </div>
          <div className="field">
            <span>练哪几科</span>
            <div className="row wrap">
              {(boot?.subjects ?? []).map((subject) => {
                const on = draft.subjects.includes(subject.id);
                return (
                  <label
                    key={subject.id}
                    className="checkbox small"
                    title={
                      subject.grades.includes(draft.grade)
                        ? ""
                        : "这个年级还没开这一科。勾上就是提前学。"
                    }
                  >
                    <input
                      type="checkbox"
                      checked={on}
                      disabled={busy || (on && draft.subjects.length === 1)}
                      onChange={(event) => {
                        subjectsTouched.current = true;
                        setDraft({
                          ...draft,
                          subjects: event.target.checked
                            ? [...draft.subjects, subject.id]
                            : draft.subjects.filter((id) => id !== subject.id),
                        });
                      }}
                    />
                    {subject.name}
                  </label>
                );
              })}
            </div>
            <span className="muted small">
              照年级默认勾好了，不动的以后跟着年级走；自己改过一次，就按改过的算。
            </span>
          </div>
          <div className="field">
            <span>头像</span>
            <div className="row wrap">
              {boot?.avatars.map((avatar) => (
                <button
                  key={avatar}
                  type="button"
                  className={
                    avatar === draft.avatar ? "choice selected" : "choice"
                  }
                  onClick={() => {
                    customised.current = true;
                    setDraft({ ...draft, avatar });
                  }}
                >
                  {avatar}
                </button>
              ))}
            </div>
          </div>
          <div className="field">
            <span>主题色</span>
            <div className="row wrap">
              {COLORS.map((color) => (
                <button
                  key={color}
                  type="button"
                  aria-label={color}
                  className={
                    color === draft.theme_color ? "swatch selected" : "swatch"
                  }
                  style={{ background: color }}
                  onClick={() => {
                    customised.current = true;
                    setDraft({ ...draft, theme_color: color });
                  }}
                />
              ))}
            </div>
          </div>
          {stage && (
            <p className="banner info">
              {stage.name}：一次练习按 {stage.session_minutes.min} 到{" "}
              {stage.session_minutes.max} 分钟排题，一天按{" "}
              {stage.daily_limit_minutes} 分钟排。{stage.rhythm}。
              {stage.interaction}。
            </p>
          )}
          <div className="row">
            <button
              className="button primary"
              type="submit"
              disabled={busy || !draft.name.trim()}
            >
              建立档案
            </button>
            <span className="muted">
              建档之后，点卡片上的“开始初始化”，几分钟告诉教练学校讲到哪了、孩子最近的卷子做得怎么样。
              不做也能直接去“今日”练。
            </span>
          </div>
        </form>
      </section>
    </>
  );
}

function EditStudentSheet({
  student,
  avatars,
  onSaved,
  onClose,
}: {
  student: Student;
  avatars: string[];
  onSaved: () => Promise<void>;
  onClose: () => void;
}) {
  const [name, setName] = useState(student.name);
  const [nickname, setNickname] = useState(student.nickname);
  const [coachName, setCoachName] = useState(student.coach_name);
  const [avatar, setAvatar] = useState(student.avatar);
  const [themeColor, setThemeColor] = useState(student.theme_color);
  const [limit, setLimit] = useState(
    student.daily_limit_minutes ? String(student.daily_limit_minutes) : "",
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    try {
      await api.students.update(student.id, {
        name: name.trim(),
        nickname: nickname.trim(),
        coach_name: coachName.trim() || "教练",
        avatar,
        theme_color: themeColor,
        daily_limit_minutes: limit.trim() ? Number(limit.trim()) : null,
      });
      await onSaved();
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card">
      <div className="row between">
        <h2>编辑档案：{student.name}</h2>
        <button type="button" className="button ghost" onClick={onClose}>
          收起
        </button>
      </div>
      {error && <p className="banner danger">{error}</p>}
      <form onSubmit={submit} className="stack">
        <div className="grid-2">
          <label className="field">
            <span>名字</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
          </label>
          <label className="field">
            <span>小名（可选）</span>
            <input
              value={nickname}
              onChange={(e) => setNickname(e.target.value)}
            />
          </label>
          <label className="field">
            <span>教练怎么称呼</span>
            <input
              value={coachName}
              onChange={(e) => setCoachName(e.target.value)}
            />
          </label>
          <label className="field">
            <span>每天按几分钟排计划</span>
            <input
              type="number"
              min={10}
              max={600}
              value={limit}
              placeholder="留空按学段默认"
              onChange={(e) => setLimit(e.target.value)}
            />
          </label>
        </div>
        <div className="row wrap">
          <span className="muted small">头像：</span>
          {avatars.map((item) => (
            <button
              key={item}
              type="button"
              className={avatar === item ? "chip selected" : "chip"}
              onClick={() => setAvatar(item)}
            >
              {item}
            </button>
          ))}
          <span className="muted small">颜色：</span>
          {COLORS.map((color) => (
            <button
              key={color}
              type="button"
              className={themeColor === color ? "chip selected" : "chip"}
              style={{ borderColor: color }}
              onClick={() => setThemeColor(color)}
            >
              <span
                style={{
                  display: "inline-block",
                  width: 12,
                  height: 12,
                  borderRadius: "50%",
                  background: color,
                }}
              />
            </button>
          ))}
        </div>
        <div className="row">
          <button
            type="submit"
            className="button primary"
            disabled={saving || !name.trim()}
          >
            {saving ? "保存中…" : "保存修改"}
          </button>
        </div>
      </form>
    </section>
  );
}
