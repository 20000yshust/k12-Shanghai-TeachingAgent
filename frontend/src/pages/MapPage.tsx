// 作者: Niles Yang，商用必究
import { useEffect, useState, type FormEvent } from "react";
import {
  Link,
  useNavigate,
  useSearchParams,
  type NavigateFunction,
} from "react-router-dom";
import { api, describeError } from "../api";
import { useBoot } from "../boot";
import { gradeToShow, moment, tierLabel } from "../labels";
import { useStudent } from "../student";
import type {
  ExploreTopic,
  KpChapter,
  KpDetail,
  KpEdit,
  KpGrade,
  KpMeta,
  KpPoint,
  KpState,
  Tier,
} from "../types";

/** 载入数据文件之后的一句话：新建、更新了多少，退场了多少。 */
function loadedMessage(report: {
  created: number;
  updated: number;
  kept: number;
  retired: number;
  stranded: number;
}) {
  let text = `载入完成：新建 ${report.created} 条，更新 ${report.updated} 条，保留你改过的 ${report.kept} 条。`;
  if (report.retired) text += `数据文件里删掉的 ${report.retired} 条已经退场。`;
  if (report.stranded)
    text += `另有 ${report.stranded} 条数据文件里已经没有，因为你改过、或者还有练习记录用到，留着没删。`;
  return text;
}

interface Hit {
  grade: KpGrade;
  chapter: KpChapter;
  point: KpPoint;
}

export default function MapPage() {
  const navigate = useNavigate();
  const { current, subject, chooseSubject } = useStudent();
  const boot = useBoot();
  // 在知识地图里自己挑的科，记着是给哪个孩子挑的：换了孩子，就回到那个孩子平时练的科。
  const [own, setOwn] = useState<{
    forStudent: number | null;
    id: string;
  } | null>(null);
  const learned = current?.subjects ?? [];
  const mine = own && own.forStudent === (current?.id ?? null) ? own.id : null;
  // 知识地图看哪一科不依赖档案：这个孩子不学的科（或者还没有档案）也能看、能校对。
  const shown = mine ?? subject;
  const subjects =
    boot?.subjects.filter((item) => item.grades.length > 0) ?? [];

  return (
    <MapSheet
      // 按孩子和学科绑定：换了哪一样，整张地图从头来，上一科选中的点、搜的字都不再算数。
      key={`${current?.id ?? 0}:${shown}`}
      navigate={navigate}
      subject={shown}
      canPractise={current !== null && learned.includes(shown)}
      subjects={subjects}
      pick={(id) => {
        // 这个孩子学这一科：跟着左侧栏走，别的页面也换成这一科。
        if (learned.includes(id)) {
          setOwn(null);
          chooseSubject(id);
        } else {
          setOwn({ forStudent: current?.id ?? null, id });
        }
      }}
    />
  );
}

function MapSheet({
  navigate,
  subject,
  canPractise,
  subjects,
  pick,
}: {
  navigate: NavigateFunction;
  subject: string;
  // 能不能从这一科直接开始练：得有档案，而且这个孩子学这一科。
  canPractise: boolean;
  // 载入了知识库的学科，知识地图里都能切过去看。
  subjects: { id: string; name: string }[];
  pick: (id: string) => void;
}) {
  const { current, students, subjectName } = useStudent();
  const boot = useBoot();
  // 从别处带着一个知识点过来（解题辅导问完，“接着学”的那一个）：一打开就选中它。
  // 这张地图是按孩子和学科绑定的，从别的页过来总是重新打开，所以只认打开时地址上的那一个。
  const [params] = useSearchParams();
  const wanted = params.get("kp");
  const [meta, setMeta] = useState<KpMeta | null>(null);
  const [tree, setTree] = useState<KpGrade[]>([]);
  const [states, setStates] = useState<KpState[]>([]);
  // 这个孩子在哪些知识点上探索过课外的问题。
  const [topics, setTopics] = useState<ExploreTopic[]>([]);
  // 没自己挑过年级，就看这个孩子念几年级。
  const [picked, setPicked] = useState<number | null>(null);
  const [needle, setNeedle] = useState("");
  const [selected, setSelected] = useState<string | null>(wanted);
  const [editing, setEditing] = useState<string | null>(null);
  // 右边详情栏里改：那里改的点不一定在左边当前列出来的年级里。
  const [panelEditing, setPanelEditing] = useState(false);
  const [detail, setDetail] = useState<KpDetail | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const studentId = current?.id ?? null;

  // 档位的名字照这一科的学科包说。
  const tiers =
    boot?.subjects.find((item) => item.id === subject)?.difficulty_tiers ??
    meta?.difficulty_tiers ??
    [];
  const levels = meta?.levels ?? ["识记", "理解", "掌握", "运用"];
  // 带过来的那个知识点在哪一个年级。它不在这一科里，就当没带。
  const wantedGrade =
    wanted &&
    tree.find((item) =>
      item.chapters.some((chapter) =>
        chapter.points.some((point) => point.id === wanted),
      ),
    )?.grade;

  // 这一科的地图和元信息。
  useEffect(() => {
    api.kb
      .meta(subject)
      .then((next) => {
        setMeta(next);
        setError(null);
      })
      .catch((reason) => setError(describeError(reason)));
    api.kb
      .tree(subject)
      .then(setTree)
      .catch((reason) => setError(describeError(reason)));
  }, [subject]);

  // 这一科的知识库还没载入（元信息读回来了，一个知识点都没有）：
  // 给家长一个“载入”的入口，不用去翻设置。
  const missing = meta !== null && tree.length === 0;

  async function loadSubject() {
    try {
      const report = await api.kb.load(subject);
      const [nextTree, nextMeta] = await Promise.all([
        api.kb.tree(subject),
        api.kb.meta(subject),
      ]);
      setTree(nextTree);
      setMeta(nextMeta);
      setError(null);
      setMessage(loadedMessage(report));
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  useEffect(() => {
    if (studentId === null) return;
    api.memory
      .read(studentId)
      .then((page) => setStates(page.kp_states))
      .catch((reason) => setError(describeError(reason)));
    // 探索过的清单取不到，地图照样能看，只是不带探索标记。只列在这一科下面探索过的。
    api.explore
      .topics(studentId)
      .then((rows) =>
        setTopics(rows.filter((topic) => topic.subject === subject)),
      )
      .catch(() => {});
  }, [studentId, subject]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    api.kb
      .point(selected)
      .then((next) => {
        if (!cancelled) setDetail(next);
      })
      .catch((reason) => setError(describeError(reason)));
    return () => {
      cancelled = true;
    };
  }, [selected, tree]);

  const grade = gradeToShow(
    tree.map((item) => item.grade),
    current?.grade,
    picked,
    wantedGrade || undefined,
  );
  const tierOf = (kpId: string) => states.find((state) => state.kp_id === kpId);
  // 换了选中的点，旧详情先收起来，等新的取到再显示。
  const shownDetail = detail && detail.id === selected ? detail : null;
  const searched = needle.trim().toLowerCase();
  const hits: Hit[] = tree.flatMap((item) =>
    item.chapters.flatMap((chapter) =>
      chapter.points
        .filter(
          (point) =>
            point.name.toLowerCase().includes(searched) ||
            point.id.toLowerCase().includes(searched),
        )
        .map((point) => ({ grade: item, chapter, point })),
    ),
  );
  const shown = tree.find((item) => item.grade === grade);
  const explored = new Set(topics.flatMap((topic) => topic.kp_ids));
  const exploredHere = topics.filter((topic) =>
    topic.kp_ids.includes(selected ?? ""),
  );

  async function save(id: string, input: KpEdit) {
    try {
      const next = await api.kb.edit(id, input);
      setTree((previous) =>
        previous.map((item) => ({
          ...item,
          chapters: item.chapters.map((chapter) => ({
            ...chapter,
            points: chapter.points.map((point) =>
              point.id === id
                ? {
                    ...point,
                    name: next.name,
                    level: next.level,
                    tier_cap: next.tier_cap,
                    edited: next.edited,
                  }
                : point,
            ),
          })),
        })),
      );
      setEditing(null);
      setDetail(next);
      setMessage("已保存。以后重新载入数据文件，这一条不会被覆盖。");
      setError(null);
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  async function reload() {
    if (
      !window.confirm(
        `重新载入${subjectName(subject)}的数据文件？你校对过的条目会保留，数据文件里已经删掉的知识点会退场。`,
      )
    )
      return;
    try {
      const report = await api.kb.load(subject);
      setTree(await api.kb.tree(subject));
      setMessage(loadedMessage(report));
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  async function practise(kpId: string) {
    if (!canPractise || studentId === null) return;
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        kp_id: kpId,
      });
      navigate(`/practice/${view.session.id}`);
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  function row(hit: Hit, showGrade: boolean) {
    const { point } = hit;
    const state = tierOf(point.id);
    const notes = [
      showGrade ? hit.grade.name : "",
      point.level ? `要求 ${point.level}` : "",
      point.tier_cap ? `最高 ${tierLabel(tiers, point.tier_cap)}` : "",
      state ? `练到第 ${state.tier} 档` : "",
    ].filter(Boolean);

    if (editing === point.id) {
      return (
        <li key={point.id} className="kp-row editing">
          <EditForm
            point={point}
            levels={levels}
            tiers={tiers}
            onSave={(input) => void save(point.id, input)}
            onCancel={() => setEditing(null)}
          />
        </li>
      );
    }

    return (
      <li
        key={point.id}
        className={selected === point.id ? "kp-row selected" : "kp-row"}
      >
        <div className="kp-text">
          <button
            type="button"
            className="link"
            onClick={() => setSelected(point.id)}
          >
            {point.name}
          </button>
          {point.edited && <span className="badge muted">已校对</span>}
          {explored.has(point.id) && <span className="badge ok">探索过</span>}
          {notes.length > 0 && (
            <span className="muted small">{notes.join(" · ")}</span>
          )}
        </div>
        <div className="row">
          <button
            type="button"
            className="button ghost"
            onClick={() => setEditing(point.id)}
          >
            改
          </button>
          <button
            type="button"
            className="button"
            disabled={!canPractise}
            onClick={() => void practise(point.id)}
          >
            练
          </button>
        </div>
      </li>
    );
  }

  return (
    <>
      <h1 className="page-title">
        知识地图 <span className="badge">{subjectName(subject)}</span>
      </h1>
      {missing && (
        <p className="banner info">
          {subjectName(subject)}的知识库还没载入。
          <button
            type="button"
            className="button"
            onClick={() => void loadSubject()}
          >
            载入
          </button>
        </p>
      )}
      {/* 哪一版课本、哪几册核对过，写在“依据”里，不占页面上头的地方。 */}
      {meta && (
        <p className="muted">
          {meta.textbook} · {meta.region}。
        </p>
      )}
      {meta?.orientation && (
        <details className="muted small">
          <summary>教学定位说明</summary>
          <p>{meta.orientation}</p>
        </details>
      )}
      {message && (
        <p className="banner ok">
          {message}
          <button
            type="button"
            className="button ghost"
            onClick={() => setMessage("")}
          >
            知道了
          </button>
        </p>
      )}
      {error && (
        <p className="banner danger">
          {error}
          <button
            type="button"
            className="button ghost"
            onClick={() => setError(null)}
          >
            知道了
          </button>
        </p>
      )}

      <div className="row wrap toolbar">
        <div className="field inline">
          <span>学科</span>
          <div className="subject-chips">
            {subjects.map((item) => (
              <button
                key={item.id}
                type="button"
                className={item.id === subject ? "chip selected" : "chip"}
                aria-pressed={item.id === subject}
                onClick={() => pick(item.id)}
              >
                {item.name}
              </button>
            ))}
          </div>
        </div>
        <label className="field inline">
          <span>年级</span>
          <select
            value={grade}
            onChange={(event) => setPicked(Number(event.target.value))}
          >
            {tree.map((item) => (
              <option key={item.grade} value={item.grade}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field inline grow">
          <span>找知识点</span>
          <input
            value={needle}
            placeholder="搜这一科全部年级的知识点"
            onChange={(event) => setNeedle(event.target.value)}
          />
        </label>
        <button
          type="button"
          className="button ghost"
          onClick={() => void reload()}
        >
          重新载入数据文件
        </button>
        {meta && meta.sources.length > 0 && (
          <details className="sources">
            <summary>依据</summary>
            {meta.edition_note && <p>{meta.edition_note}</p>}
            <ul>
              {meta.sources.map((source) => (
                <li key={source}>{source}</li>
              ))}
            </ul>
          </details>
        )}
      </div>
      {!current && (
        <p className="muted small">
          {students.length > 0 ? "选一个孩子之后" : "建一个档案之后"}
          才能从这里开始练。 现在可以看、可以改。
          {students.length === 0 && <Link to="/family">去建档</Link>}
        </p>
      )}
      {current && !canPractise && (
        <p className="muted small">
          {current.nickname || current.name}的档案里没有这一科，这里只能看和改。
          <Link to="/family">想练，先在“学哪几科”里加上</Link>
        </p>
      )}

      {/* 六年级的孩子看物理：摆着的是八年级往后要学的，说一声。 */}
      {current && shown && shown.grade > current.grade && (
        <p className="muted small">
          {subjectName(subject)}他这个年级还没有课，这里列的是往后要学的。
        </p>
      )}

      {/* 探索地图：课内的知识点往外延伸到了哪里。 */}
      {topics.length > 0 && (
        <details className="explore-map">
          <summary>
            <strong>探索过的问题</strong> 一共 {topics.length} 个
          </summary>
          <ol>
            {topics.map((topic) => (
              <li key={topic.id}>
                <Link to={`/practice/${topic.session_id}`}>
                  {topic.question}
                </Link>
                <span className="muted small">
                  {topic.kp_names.join("、") || "没挂知识点"}
                  {topic.summary && ` · ${topic.summary}`}
                </span>
              </li>
            ))}
          </ol>
        </details>
      )}

      <div className="map-grid">
        <section className="card">
          {searched ? (
            <>
              <p className="muted small">全部年级里找到 {hits.length} 个。</p>
              <ul className="kp-list">{hits.map((hit) => row(hit, true))}</ul>
            </>
          ) : (
            shown?.chapters.map((chapter) => (
              <details key={chapter.label} className="chapter">
                <summary>
                  {chapter.label}
                  <span className="muted small">
                    {" "}
                    {chapter.points.length} 个知识点
                  </span>
                </summary>
                <ul className="kp-list">
                  {chapter.points.map((point) =>
                    row({ grade: shown, chapter, point }, false),
                  )}
                </ul>
              </details>
            ))
          )}
        </section>

        <aside className="card">
          {panelEditing && shownDetail ? (
            <>
              <h2>改这一条</h2>
              <EditForm
                point={shownDetail}
                levels={levels}
                tiers={tiers}
                onSave={(input) => {
                  setPanelEditing(false);
                  void save(shownDetail.id, input);
                }}
                onCancel={() => setPanelEditing(false)}
              />
            </>
          ) : shownDetail ? (
            <>
              <h2>{shownDetail.name}</h2>
              <p className="muted small">
                {shownDetail.grade_label} · {shownDetail.chapter} ·{" "}
                {shownDetail.strand}
              </p>
              {shownDetail.description && (
                <p className="muted small">{shownDetail.description}</p>
              )}
              <dl className="facts">
                <dt>要求</dt>
                <dd>{shownDetail.level}</dd>
                <dt>最高练到</dt>
                <dd>
                  {shownDetail.tier_cap
                    ? tierLabel(tiers, shownDetail.tier_cap)
                    : "—"}
                </dd>
                {tierOf(shownDetail.id) && (
                  <>
                    <dt>{current?.nickname || current?.name}练到</dt>
                    <dd>第 {tierOf(shownDetail.id)?.tier} 档</dd>
                  </>
                )}
              </dl>
              {shownDetail.requires.length > 0 && (
                <>
                  <p className="muted small">先学会这些再学它：</p>
                  <div className="row wrap">
                    {shownDetail.requires.map((required) => (
                      <button
                        key={required.id}
                        type="button"
                        className="chip"
                        onClick={() => {
                          const owner = tree.find((item) =>
                            item.chapters.some((chapter) =>
                              chapter.points.some(
                                (point) => point.id === required.id,
                              ),
                            ),
                          );
                          if (owner) setPicked(owner.grade);
                          setNeedle("");
                          setSelected(required.id);
                        }}
                      >
                        {required.name}
                      </button>
                    ))}
                  </div>
                </>
              )}
              {/* 课外探索：在这个知识点上，他追问过什么、聊出了什么。 */}
              {exploredHere.length > 0 && (
                <>
                  <p className="muted small">
                    {current?.nickname || current?.name}在这个知识点上探索过：
                  </p>
                  <ul className="history">
                    {exploredHere.map((topic) => (
                      <li key={topic.id}>
                        <Link
                          to={`/practice/${topic.session_id}`}
                          className="history-row"
                        >
                          <span>{topic.question}</span>
                          <span className="muted small">
                            {topic.summary || moment(topic.created_at)}
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                </>
              )}
              <p className="muted small">
                有和它有关、又想知道“为什么”的问题？
                <Link to="/coach?tab=explore">去课外探索</Link>
              </p>
              {shownDetail.edited_at && (
                <p className="muted small">
                  校对于 {moment(shownDetail.edited_at)}
                </p>
              )}
              <div className="row">
                <button
                  type="button"
                  className="button primary"
                  disabled={!canPractise}
                  onClick={() => void practise(shownDetail.id)}
                >
                  练这个
                </button>
                <button
                  type="button"
                  className="button"
                  onClick={() => setPanelEditing(true)}
                >
                  改这一条
                </button>
              </div>
            </>
          ) : (
            <p className="muted">点一个知识点，看要求、先修关系，或者改它。</p>
          )}
        </aside>
      </div>
    </>
  );
}

function EditForm({
  point,
  levels,
  tiers,
  onSave,
  onCancel,
}: {
  point: KpPoint;
  levels: string[];
  tiers: Tier[];
  onSave: (input: KpEdit) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(point.name);
  const [level, setLevel] = useState(point.level);
  const [cap, setCap] = useState(point.tier_cap ?? 4);

  function submit(event: FormEvent) {
    event.preventDefault();
    onSave({ name: name.trim(), requirement: level, tier_cap: cap });
  }

  return (
    <form className="edit-form" onSubmit={submit}>
      <label className="field">
        <span>名字</span>
        <input value={name} onChange={(event) => setName(event.target.value)} />
      </label>
      <label className="field">
        <span>这个年级要求到</span>
        <select
          value={level}
          onChange={(event) => setLevel(event.target.value)}
        >
          {levels.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>最高练到第几档</span>
        <select
          value={cap}
          onChange={(event) => setCap(Number(event.target.value))}
        >
          {tiers.map((tier) => (
            <option key={tier.id} value={tier.id}>
              {tierLabel(tiers, tier.id)}
            </option>
          ))}
        </select>
      </label>
      <div className="row">
        <button
          type="submit"
          className="button primary"
          disabled={name.trim() === ""}
        >
          保存
        </button>
        <button type="button" className="button ghost" onClick={onCancel}>
          取消
        </button>
      </div>
      <p className="muted small">改过的以后不会被数据文件覆盖。</p>
    </form>
  );
}
