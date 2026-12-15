// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../../api";
import { useBoot } from "../../boot";
import RichText from "../../components/RichText";
import Spinner from "../../components/Spinner";
import { useStudent } from "../../student";
import type {
  ExamCatalogue,
  ExamCut,
  ExamDraft,
  ExamPaper,
  ExamPatterns,
} from "../../types";

const KIND: Record<string, [string, string]> = {
  公开转录: ["公开转录", "ok"],
  回忆版: ["回忆版", "warn"],
};

function keyOf(stage: string, subject: string): string {
  return `${stage}|${subject}`;
}

function nameOf(paper: { year: number; season: string }): string {
  return `${paper.year} 年${paper.season}`;
}

function scoreWord(score: number): string {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

/** 题型目录里的代码对应的说法；认不出的不写。 */
const QTYPE: Record<string, string> = {
  choice: "选择",
  multi: "选择",
  fill: "填空",
  solve: "解答",
  calc: "计算",
  theme: "综合",
  material: "材料分析",
};

/** 真题库：上海中考、高考的卷子按题存着，看题、看规律。押题卷就是照这里的东西押的。 */
export default function ExamsPage() {
  const { subjectName } = useStudent();
  const boot = useBoot();
  const [catalogue, setCatalogue] = useState<ExamCatalogue | null>(null);
  const [error, setError] = useState("");
  // 看哪一科、哪一份、看题还是看规律。
  const [group, setGroup] = useState("");
  const [chosen, setChosen] = useState("");
  const [tab, setTab] = useState<"paper" | "rules">("paper");
  const [paper, setPaper] = useState<{ key: string; body: ExamPaper } | null>(
    null,
  );
  const [rules, setRules] = useState<{
    key: string;
    body: ExamPatterns;
  } | null>(null);
  // 参考答案给哪一份卷子敞开着。
  const [answersFor, setAnswersFor] = useState("");
  // 存进一份新的以后，目录和规律重读一遍。
  const [again, setAgain] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api.exams
      .catalogue()
      .then((found) => {
        if (cancelled) return;
        setCatalogue(found);
        const first = found.groups[0];
        // 头一回打开落在头一科上；后来重读，还停在原来那一科。
        if (first !== undefined)
          setGroup((old) => old || keyOf(first.stage, first.subject));
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [again]);

  // 没点过哪一份就看这一科最新的那一份。
  const found = catalogue?.groups.find(
    (one) => keyOf(one.stage, one.subject) === group,
  );
  const picked = found?.papers.find(
    (one) => `${one.year}|${one.season}` === chosen,
  );
  const wanted = picked ?? found?.papers[0];
  const paperKey =
    wanted === undefined ? "" : `${group}|${wanted.year}|${wanted.season}`;

  useEffect(() => {
    if (group === "") return;
    let cancelled = false;
    const [stage, subject] = group.split("|") as [string, string];
    api.exams
      .patterns(subject, stage)
      .then((body) => {
        if (!cancelled) setRules({ key: group, body });
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [group, again]);

  useEffect(() => {
    if (paperKey === "") return;
    let cancelled = false;
    const [stage, subject, year, season] = paperKey.split("|") as [
      string,
      string,
      string,
      string,
    ];
    api.exams
      .paper(subject, stage, Number(year), season)
      .then((body) => {
        if (!cancelled) setPaper({ key: paperKey, body });
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [paperKey]);

  if (catalogue === null) {
    return (
      <div>
        <h1 className="page-title">真题库</h1>
        {error ? (
          <p className="banner danger">{error}</p>
        ) : (
          <Spinner>正在读题库…</Spinner>
        )}
      </div>
    );
  }

  // 读到的那一份正是要看的这一份才算数：换了卷子，旧的那份不先顶着显示。
  const showing = paper !== null && paper.key === paperKey;
  const answers = answersFor === paperKey;

  return (
    <div className="exams">
      <h1 className="page-title">真题库</h1>
      <p className="muted">
        上海中考、高考的卷子按题存在这里，押题卷就是照它们押的。上海不公开发布试卷，
        网上流传的多是扫描图和回忆版，这里只收得到文字版的：每份卷子的卷头都写着出处，
        哪里可能不准也说清楚，用时心里有数。
      </p>

      {catalogue.groups.length === 0 ? (
        <p className="banner info">题库里还没有卷子。</p>
      ) : (
        <div className="exams-body">
          <aside className="exams-list">
            {catalogue.groups.map((one) => (
              <section key={keyOf(one.stage, one.subject)}>
                <h3>
                  {one.stage} · {subjectName(one.subject)}
                  <span className="muted small"> {one.papers.length} 份</span>
                </h3>
                <ul className="plain">
                  {one.papers.map((row) => {
                    const mine = keyOf(one.stage, one.subject);
                    const open =
                      mine === group &&
                      wanted?.year === row.year &&
                      wanted.season === row.season;
                    return (
                      <li key={`${row.year}|${row.season}`}>
                        <button
                          type="button"
                          className={`link${open ? " is-here" : ""}`}
                          onClick={() => {
                            setGroup(mine);
                            setChosen(`${row.year}|${row.season}`);
                            setTab("paper");
                          }}
                        >
                          {nameOf(row)}
                          <span className="muted small"> {row.count} 道</span>
                        </button>
                        {!row.complete && (
                          <span className="badge warn">不全</span>
                        )}
                      </li>
                    );
                  })}
                  <li>
                    <button
                      type="button"
                      className={`link${keyOf(one.stage, one.subject) === group && tab === "rules" ? " is-here" : ""}`}
                      onClick={() => {
                        setGroup(keyOf(one.stage, one.subject));
                        setTab("rules");
                      }}
                    >
                      这一科的规律
                    </button>
                  </li>
                </ul>
              </section>
            ))}
          </aside>

          <div className="exams-main">
            {tab === "rules" ? (
              rules !== null && rules.key === group ? (
                <Rules body={rules.body} />
              ) : (
                <Spinner>正在数…</Spinner>
              )
            ) : showing ? (
              <PaperView
                body={paper.body}
                answers={answers}
                onAnswers={(open) => setAnswersFor(open ? paperKey : "")}
              />
            ) : (
              <Spinner>正在读这份卷子…</Spinner>
            )}
            {error && <p className="banner danger">{error}</p>}
          </div>
        </div>
      )}

      <section className="card">
        <h2>往题库里添卷子</h2>
        <p className="muted">
          网上看到一份卷子的文字版，整段复制贴进来：程序按题号切开，先给你看切得对不对，
          点头了才存进题库。题里有没有图认得出来，考点认不出来（想标的，存好以后在文件里补）。
        </p>
        <AddPaper
          subjects={boot?.subjects ?? []}
          onAdded={(saved) => {
            setGroup(keyOf(saved.stage, saved.subject));
            setChosen(`${saved.year}|${saved.season}`);
            setTab("paper");
            setAgain((old) => old + 1);
          }}
        />
        <p className="muted small">
          存下来的文件在 <code>{catalogue.folder}</code>
          ，想改题目的文字、补考点，直接改那个文件
          （怎么写见“使用指导”里的“真题库”）。同一年同一科的卷子，你存的顶替自带的。
          真题版权归出题单位，题库只给自己家里用。
        </p>
        {catalogue.problems.length > 0 && (
          <p className="banner warn">
            有文件读不出来：{catalogue.problems.join("；")}。
          </p>
        )}
      </section>
    </div>
  );
}

type Saved = Pick<ExamDraft, "subject" | "stage" | "year" | "season">;

const BLANK: ExamDraft = {
  subject: "math",
  stage: "中考",
  year: new Date().getFullYear(),
  season: "",
  title: "",
  kind: "回忆版",
  source: "",
  quality: "",
  complete: true,
  text: "",
};

/** 贴一份卷子的文字进来：先切开看看，点头了再存。存了哪一份告诉外面，好翻开它。 */
function AddPaper({
  subjects,
  onAdded,
}: {
  subjects: { id: string; name: string }[];
  onAdded: (saved: Saved) => void;
}) {
  const [draft, setDraft] = useState<ExamDraft>(BLANK);
  // 切开的结果，连着切的时候填的是什么：填的东西后来改过，上回切的就不算数。
  const [cut, setCut] = useState<{ of: string; body: ExamCut } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const stamp = JSON.stringify(draft);
  const fresh = cut !== null && cut.of === stamp;
  const ready = draft.text.trim().length >= 20;

  function put(change: Partial<ExamDraft>) {
    setDraft((old) => ({ ...old, ...change }));
  }

  async function look() {
    if (draft.year < 2010 || draft.year > 2100) {
      setError("年份要写 2010 到 2100 之间的数。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const body = await api.exams.split(draft);
      setCut({ of: stamp, body });
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function keep() {
    if (!fresh) return;
    setBusy(true);
    setError("");
    try {
      await api.exams.add(draft);
      onAdded(draft);
      setDraft({ ...BLANK, subject: draft.subject, stage: draft.stage });
      setCut(null);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  const body = fresh ? cut.body : null;
  return (
    <div className="exams-add">
      <div className="grid-2">
        <label className="field">
          <span>哪一科</span>
          <select
            value={draft.subject}
            onChange={(event) => put({ subject: event.target.value })}
          >
            {subjects.map((one) => (
              <option key={one.id} value={one.id}>
                {one.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>中考还是高考</span>
          <select
            value={draft.stage}
            onChange={(event) =>
              put({
                stage: event.target.value,
                season: event.target.value === "中考" ? "" : "秋考",
              })
            }
          >
            <option value="中考">中考</option>
            <option value="高考">高考</option>
          </select>
        </label>
        <label className="field">
          <span>哪一年</span>
          <input
            type="number"
            min={2010}
            max={2100}
            value={draft.year}
            onChange={(event) => put({ year: Number(event.target.value) })}
          />
        </label>
        <label className="field">
          <span>哪一份（高考写春考、秋考；中考留空）</span>
          <input
            value={draft.season}
            maxLength={4}
            onChange={(event) => put({ season: event.target.value })}
          />
        </label>
      </div>
      <label className="field">
        <span>
          卷子的文字（从第一个大题贴起；卷首写着考试时间、满分的也带上）
        </span>
        <textarea
          rows={10}
          value={draft.text}
          placeholder={
            "一、选择题（本大题共 6 题，每题 4 分，满分 24 分）\n1. 下列各数中，是无理数的是（　）（4 分）"
          }
          onChange={(event) => put({ text: event.target.value })}
        />
      </label>
      <div className="row wrap">
        <label className="checkbox">
          <input
            type="checkbox"
            checked={draft.complete}
            onChange={(event) => put({ complete: event.target.checked })}
          />
          这份卷子是全的
        </label>
        <label className="field inline">
          <span>来历</span>
          <select
            value={draft.kind}
            onChange={(event) => put({ kind: event.target.value })}
          >
            <option value="回忆版">回忆版</option>
            <option value="公开转录">公开转录</option>
          </select>
        </label>
      </div>
      <label className="field">
        <span>从哪里看到的（网址或书名，可以留空）</span>
        <input
          value={draft.source}
          maxLength={200}
          onChange={(event) => put({ source: event.target.value })}
        />
      </label>
      <div className="row wrap">
        <button
          type="button"
          className="button"
          disabled={busy || !ready}
          onClick={() => void look()}
        >
          看看切得对不对
        </button>
        {fresh && (
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void keep()}
          >
            对，存进题库
          </button>
        )}
      </div>
      {error && <p className="banner danger">{error}</p>}
      {body !== null && (
        <div className="exams-cut">
          <h3>切出来是这样</h3>
          <p>
            共 {body.count} 道
            {body.minutes > 0 && `，考试时间 ${body.minutes} 分钟`}
            {body.total > 0 && `，满分 ${scoreWord(body.total)} 分`}
            {body.unscored > 0 && `；有 ${body.unscored} 道没认出分值`}。
            不对就改上面的文字，再切一次。
          </p>
          {body.sections.map((section, at) => (
            <div key={at}>
              <h4>
                {section.name}
                {section.note !== "" && (
                  <span className="muted small"> {section.note}</span>
                )}
              </h4>
              <ul className="plain">
                {section.questions.map((question) => (
                  <li key={question.number}>
                    <strong>{question.number}.</strong>
                    <span className="muted small">
                      （{scoreWord(question.score)} 分）
                    </span>
                    {question.lead !== "" && (
                      <span className="badge">带材料</span>
                    )}
                    {question.figure && (
                      <span className="badge warn">原图略</span>
                    )}{" "}
                    {question.head}…
                  </li>
                ))}
              </ul>
            </div>
          ))}
          {body.outside.length > 0 && (
            <p className="muted small">
              没归进题里的行：
              {body.outside.map((line) => `「${line}」`).join(" ")}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function PaperView({
  body,
  answers,
  onAnswers,
}: {
  body: ExamPaper;
  answers: boolean;
  onAnswers: (shown: boolean) => void;
}) {
  const kind = KIND[body.kind] ?? [body.kind, ""];
  const sum = body.sections.reduce(
    (total, section) =>
      total +
      section.questions.reduce((one, question) => one + question.score, 0),
    0,
  );
  return (
    <article className="card exams-paper">
      <h2>{body.title}</h2>
      <p className="row wrap">
        <span className={`badge ${kind[1]}`}>{kind[0]}</span>
        {!body.complete && <span className="badge warn">不全</span>}
        {body.minutes > 0 && (
          <span className="muted small">考试时间 {body.minutes} 分钟</span>
        )}
        {body.total > 0 && (
          <span className="muted small">满分 {scoreWord(body.total)} 分</span>
        )}
        <span className="muted small">共 {body.count} 道</span>
      </p>
      {sum > 0 && sum !== body.total && (
        <p className="muted small">
          各题标的分数加起来是 {scoreWord(sum)}{" "}
          分，和满分对不上：回忆版上有的题没记分值， 或者转录的时候有出入。
        </p>
      )}
      <p className="muted small">{body.quality}</p>
      {body.source !== "" && (
        <p className="muted small">
          出处：
          <a href={body.source} rel="noreferrer" target="_blank">
            {body.source.replace(/^https?:\/\//, "").slice(0, 60)}
          </a>
        </p>
      )}
      {body.answer_text.trim() !== "" && (
        <p>
          <button
            type="button"
            className="button ghost"
            onClick={() => onAnswers(!answers)}
          >
            {answers ? "收起参考答案" : "看参考答案（整段的，在卷子后面）"}
          </button>
        </p>
      )}
      {body.sections.map((section, at) => (
        <section className="exams-section" key={at}>
          {section.name !== "" && (
            <h3>
              {section.name}
              {section.note !== "" && (
                <span className="muted small"> {section.note}</span>
              )}
            </h3>
          )}
          {section.material.trim() !== "" && (
            <div className="muted exams-material">
              <RichText text={section.material} />
            </div>
          )}
          <ol className="plain exams-questions">
            {section.questions.map((question) => (
              <li key={question.at}>
                <p>
                  <strong>{question.number}.</strong>
                  {question.score > 0 && (
                    <span className="muted small">
                      （{scoreWord(question.score)} 分）
                    </span>
                  )}
                  {question.qtype !== "" &&
                    QTYPE[question.qtype] !== undefined && (
                      <span className="muted small">
                        {" "}
                        {QTYPE[question.qtype]}
                      </span>
                    )}
                  {question.kps.map((tag) => (
                    <span className="badge" key={tag}>
                      {tag}
                    </span>
                  ))}
                  {question.figure && (
                    <span className="badge warn">原图略</span>
                  )}
                </p>
                {question.lead.trim() !== "" && (
                  <div className="muted exams-material">
                    <RichText text={question.lead} />
                  </div>
                )}
                <RichText text={question.stem} />
              </li>
            ))}
          </ol>
        </section>
      ))}
      {answers && (
        <section className="exams-answers">
          <h3>参考答案</h3>
          <RichText text={body.answer_text} />
        </section>
      )}
    </article>
  );
}

function Rules({ body }: { body: ExamPatterns }) {
  return (
    <article className="card">
      <h2>这一科怎么考</h2>
      <p className="muted small">
        下面两样合在一起给押题卷定“每一道考什么、怎么考”，哪样是哪样分开写：
        <strong>考点频次</strong>是程序照题库里的卷子数出来的；
        <strong>卷面的排法</strong>
        是人按历年卷面整理的，题库里收不全的年份靠它补。
      </p>
      {body.papers.length === 0 ? (
        <p className="banner info">
          题库里还没有这一科的卷子，考点频次数不了。
        </p>
      ) : (
        <>
          <h3>题库里的卷子</h3>
          <ul className="plain">
            {body.papers.map((paper) => (
              <li key={`${paper.year}|${paper.season}`}>
                {nameOf(paper)}：{paper.title}（{paper.kind}
                {paper.complete ? "" : "，不全"}，{paper.count} 道）
              </li>
            ))}
          </ul>
          <h3>考点频次</h3>
          <p className="muted small">
            {body.questions} 道题里标了考点的有 {body.labelled}{" "}
            道；考过几份卷子多的排在前面。
          </p>
          {body.hot.length === 0 ? (
            <p className="banner info">这些卷子还没标考点。</p>
          ) : (
            <table className="exams-hot">
              <thead>
                <tr>
                  <th>考点</th>
                  <th>考过</th>
                  <th>在哪</th>
                </tr>
              </thead>
              <tbody>
                {body.hot.map((hot) => (
                  <tr key={hot.tag}>
                    <td>{hot.tag}</td>
                    <td>
                      {hot.papers.length} 份卷子里 {hot.count} 道题
                    </td>
                    <td className="muted small">{hot.where}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
      {body.rows.length > 0 && (
        <>
          <h3>卷面的排法</h3>
          <p className="muted small">{body.notes}</p>
          <ul className="plain exams-rows">
            {body.rows.map((row) => (
              <li key={`${row.section}${row.first}`}>
                <strong>
                  {row.section}
                  {row.first === row.last
                    ? ` 第 ${row.first} 道`
                    : ` 第 ${row.first} 到 ${row.last} 道`}
                </strong>
                ：常考 {row.topics.join("、")}。{row.how}
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="muted small">
        看明白了就去 <Link to="/papers?tab=mocks">模拟考试</Link> 出一份押题卷。
      </p>
    </article>
  );
}
