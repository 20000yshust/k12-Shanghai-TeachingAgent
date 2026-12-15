// 作者: Niles Yang，商用必究
import { useEffect, useState, type CSSProperties } from "react";
import { api, describeError } from "../api";
import { day, moment } from "../labels";
import type {
  Profile,
  ProfileFacet,
  ProfileMilestone,
  ProfileRuler,
  ProfileSubjectScore,
  Student,
} from "../types";

// 尺子按学段叫（初中是“校内优秀 / 竞赛拓展”，高中是“优秀 / 清北”）。后端还没重启时没有，按高中说。
const RULER: ProfileRuler = {
  excellent: "优秀",
  top: "清北水平",
  line: "清北线",
};

// 曲线上画出来的分数线：几分往上算哪一档。
function goals(ruler: ProfileRuler): [number, string][] {
  return [
    [35, "打基础"],
    [60, "扎实"],
    [75, "良好"],
    [85, ruler.excellent],
    [95, ruler.line],
  ];
}
// 纵轴画到 30–102：分最低是 35（识记档稳了），不留一大截空白的。
const LOWEST = 30;
const HIGHEST = 102;
// 里程碑里还没拿到的，最多先亮几个。
const WAITING_SHOWN = 3;

const CURVE_NOTE =
  "每个点是那一天过完时的分，只用那天以前做过的题算。后来测到新的知识点，平均分会跟着变：那是摸清了底，不全是进步或者退步。";

function about(ruler: ProfileRuler): string {
  return `满分 100 分是${ruler.top}，比考试的 100 分难得多：60 分是考试的及格线，85 分是${ruler.excellent}，95 分往上才到${ruler.line}。练完一次、录一份做过的卷子，这里自己会更新。`;
}

const scoreWord = (score: number) => score.toFixed(1);

/** 涨了、落了，还是没变。 */
function moved(amount: number): string {
  if (amount > 0) return `涨了 ${amount} 分`;
  if (amount < 0) return `落了 ${-amount} 分`;
  return "没有变化";
}

/** 增长曲线：每过完一天的分，连起来。 */
function Curve({
  points,
  marks,
  ruler,
}: {
  points: Profile["curve"];
  marks: Profile["marks"];
  ruler: ProfileRuler;
}) {
  const width = 760;
  const height = 250;
  const left = 62;
  const right = 18;
  const top = 18;
  const bottom = 30;
  const toTime = (value: string) => new Date(`${value}T00:00:00`).getTime();
  const first = toTime(points[0].day);
  const last = toTime(points[points.length - 1].day);
  const span = last - first;
  const single = span === 0;
  const x = (value: string) =>
    single
      ? left + (width - left - right) / 2
      : left + ((toTime(value) - first) / span) * (width - left - right);
  const y = (score: number) =>
    top + (1 - (score - LOWEST) / (HIGHEST - LOWEST)) * (height - top - bottom);
  const floor = y(LOWEST);
  const line = points
    .map((point) => `${x(point.day)},${y(point.score)}`)
    .join(" ");
  const area = `${line} ${x(points[points.length - 1].day)},${floor} ${x(points[0].day)},${floor}`;
  // 日子写在两头，中间再匀出几个。
  const ticks = Array.from(
    new Set(
      [0, 0.25, 0.5, 0.75, 1].map((share) =>
        Math.round(share * (points.length - 1)),
      ),
    ),
  );
  return (
    <svg
      className="curve"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label="增长曲线"
    >
      {goals(ruler).map(([score, name]) => (
        <g key={score}>
          <line
            className={score >= 95 ? "curve-goal top" : "curve-goal"}
            x1={left}
            y1={y(score)}
            x2={width - right}
            y2={y(score)}
          />
          <text
            className="curve-label"
            x={left - 8}
            y={y(score)}
            textAnchor="end"
            dominantBaseline="middle"
          >
            {name} {score}
          </text>
        </g>
      ))}
      {marks.map(
        (mark) =>
          mark.day >= points[0].day &&
          mark.day <= points[points.length - 1].day && (
            <g key={`${mark.day}-${mark.label}`}>
              <line
                className="curve-mark"
                x1={x(mark.day)}
                y1={top}
                x2={x(mark.day)}
                y2={floor}
              />
              <text
                className="curve-label"
                x={x(mark.day)}
                y={top - 6}
                textAnchor="middle"
              >
                {mark.label}
              </text>
            </g>
          ),
      )}
      <polygon className="curve-area" points={area} />
      {points.length > 1 && <polyline className="curve-line" points={line} />}
      {points.map((point) => (
        <circle
          key={point.day}
          className={point.carried ? "curve-dot carried" : "curve-dot"}
          cx={x(point.day)}
          cy={y(point.score)}
          r={4.5}
        >
          <title>
            {point.carried
              ? `${day(point.day)}：这些天没练，还是 ${scoreWord(point.score)} 分`
              : `${day(point.day)}：${scoreWord(point.score)} 分`}
          </title>
        </circle>
      ))}
      {ticks.map((index) => (
        <text
          key={index}
          className="curve-label"
          x={x(points[index].day)}
          y={height - 8}
          textAnchor="end"
        >
          {day(points[index].day)}
        </text>
      ))}
    </svg>
  );
}

/** 能力六边形。还看不出来的那条边画到圆心，标成灰色。 */
function Radar({ facets }: { facets: ProfileFacet[] }) {
  const size = 340;
  const middle = size / 2;
  const radius = 96;
  const angle = (index: number) =>
    -Math.PI / 2 + (index * 2 * Math.PI) / facets.length;
  const at = (index: number, share: number): [number, number] => [
    middle + Math.cos(angle(index)) * radius * share,
    middle + Math.sin(angle(index)) * radius * share,
  ];
  const ring = (share: number) =>
    facets.map((_, index) => at(index, share).join(",")).join(" ");
  const shape = facets
    .map((facet, index) => at(index, (facet.value ?? 0) / 100).join(","))
    .join(" ");
  return (
    <svg
      className="radar"
      viewBox={`0 0 ${size} ${size}`}
      role="img"
      aria-label="能力六边形"
    >
      {[0.25, 0.5, 0.75, 1].map((share) => (
        <polygon key={share} className="radar-ring" points={ring(share)} />
      ))}
      {facets.map((facet, index) => {
        const [x, y] = at(index, 1);
        return (
          <line
            key={facet.id}
            className="radar-axis"
            x1={middle}
            y1={middle}
            x2={x}
            y2={y}
          />
        );
      })}
      <polygon className="radar-shape" points={shape} />
      {facets.map((facet, index) => {
        const [x, y] = at(index, (facet.value ?? 0) / 100);
        return (
          <circle
            key={facet.id}
            className={facet.value === null ? "radar-dot unknown" : "radar-dot"}
            cx={x}
            cy={y}
            r={4}
          >
            <title>
              {`${facet.name}：${facet.value === null ? "还看不出来" : `${facet.value} 分`}`}
            </title>
          </circle>
        );
      })}
      {facets.map((facet, index) => {
        const [x, y] = at(index, 1.2);
        const turn = Math.cos(angle(index));
        return (
          <text
            key={facet.id}
            className={
              facet.value === null ? "radar-label unknown" : "radar-label"
            }
            x={x}
            y={y}
            textAnchor={turn > 0.2 ? "start" : turn < -0.2 ? "end" : "middle"}
            dominantBaseline="middle"
          >
            {facet.name} {facet.value ?? "—"}
          </text>
        );
      })}
    </svg>
  );
}

function Milestones({ rows }: { rows: ProfileMilestone[] }) {
  const earned = rows.filter((row) => row.earned !== null);
  const waiting = rows.filter((row) => row.earned === null);
  const shown = waiting.slice(0, WAITING_SHOWN);
  return (
    <div className="stack compact">
      {earned.length === 0 && (
        <p className="muted small">还没有拿到。练完第一次，第一个就到手了。</p>
      )}
      <div className="row wrap">
        {earned.map((row) => (
          <span
            key={row.id}
            className="badge ok"
            title={`${day(row.earned ?? "")}拿到`}
          >
            {row.icon} {row.name}
          </span>
        ))}
        {shown.map((row) => (
          <span key={row.id} className="badge muted" title={row.note}>
            {row.icon} {row.name}
            {row.progress ? ` ${row.progress[0]}/${row.progress[1]}` : ""}
          </span>
        ))}
        {waiting.length > shown.length && (
          <span className="muted small">
            还有 {waiting.length - shown.length} 个没亮出来
          </span>
        )}
      </div>
    </div>
  );
}

/** 学科画像：一科现在什么水平（满分 100 是这个学段拔高拓展的水平）、能力六边形、增长曲线。
 * 练完一次、录完一份卷子，再打开就是新的。 */
export default function ProfilePanel({
  student,
  subjects,
  ready,
  subject,
  onSubject,
  onClose,
}: {
  student: Student;
  /** 这个孩子学的每一科。每一科的分还没读出来之前，score 是空的。 */
  subjects: ProfileSubjectScore[];
  /** 每一科的分读出来了没有。没读出来之前不说“还没练”。 */
  ready: boolean;
  subject: string;
  onSubject: (subject: string) => void;
  onClose: () => void;
}) {
  const [loaded, setLoaded] = useState<{
    subject: string;
    data: Profile;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.students
      .profile(student.id, subject)
      .then((data) => {
        if (cancelled) return;
        setLoaded({ subject, data });
        setError(null);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [student.id, subject]);

  const data = loaded?.subject === subject ? loaded.data : null;
  const growth = data?.growth ?? null;
  const ruler = data?.ruler ?? RULER;
  // 只录过卷子、还没在这里做过题：分是从卷子算的，画像上要说清楚。
  const papersOnly =
    data !== null &&
    data.facts.items === 0 &&
    (data.facts.paper_items ?? 0) > 0;
  const lift = (data?.moves ?? []).reduce((sum, row) => sum + row.lift, 0);

  return (
    <section
      className="card profile"
      style={{ "--tint": student.theme_color } as CSSProperties}
    >
      <div className="row between wrap">
        <div>
          <h2>
            {student.name}的学科画像：{data?.subject_name ?? ""}
          </h2>
          <p className="muted small">{about(ruler)}</p>
        </div>
        <button type="button" className="button ghost" onClick={onClose}>
          先收起
        </button>
      </div>

      <div className="row wrap">
        {subjects.map((row) => (
          <button
            key={row.subject}
            type="button"
            className={row.subject === subject ? "chip selected" : "chip"}
            onClick={() => onSubject(row.subject)}
          >
            {row.name}
            <strong>
              {row.score !== null
                ? ` ${scoreWord(row.score)}`
                : ready
                  ? " 还没练"
                  : ""}
            </strong>
          </button>
        ))}
      </div>

      {error && <p className="banner danger">{error}</p>}
      {!data && !error && <p className="muted">正在按记录算……</p>}
      {data && data.score === null && (
        <>
          <p className="banner info">
            这一科还没有记录。练完一次练习，或者录一份做过的卷子，画像就有了。
          </p>
          <HowItWorks scale={data.scale} />
        </>
      )}
      {data && data.score !== null && data.band && (
        <>
          {papersOnly && (
            <p className="banner info">
              {`现在的分主要依据录进来的 ${data.facts.papers} 份卷子测算（卷子上 ${
                data.facts.paper_items ?? 0
              } 道题）。准确、独立、挑战、稳定这四项看的是他怎么做题，在这里做过几道题就有了。`}
            </p>
          )}
          <div className="profile-top">
            <div className="profile-score">
              <p className="profile-number">
                {scoreWord(data.score)}
                <small>/100</small>
              </p>
              <div className="row wrap">
                <span className="badge primary">{data.band.name}</span>
                {data.fresh && (
                  <span
                    className="badge muted"
                    title="练过的还少，多练几次分数才准"
                  >
                    初步
                  </span>
                )}
              </div>
              <p>{data.band.note}。</p>
              {data.band.next ? (
                <p>
                  {`离“${data.band.next.name}”还差 `}
                  <strong>{data.band.next.gap} 分</strong>。
                </p>
              ) : (
                <p>已经在最高一档了。</p>
              )}
              {growth && (
                <p className="muted">
                  {`${day(growth.first_day)}测到的 ${growth.kps} 个知识点，到现在${moved(growth.gain)}。`}
                  {growth.more > 0 &&
                    `后来又测到 ${growth.more} 个，所以现在是 ${scoreWord(data.score)} 分。`}
                  {growth.gain_28 !== null &&
                    growth.gain_28 !== growth.gain &&
                    `近四周${moved(growth.gain_28)}。`}
                </p>
              )}
            </div>
            <Radar facets={data.facets} />
            <ul className="profile-legend">
              {data.facets.map((facet) => (
                <li key={facet.id} title={facet.note}>
                  <strong>
                    {facet.name}{" "}
                    <span className={facet.value === null ? "muted" : ""}>
                      {facet.value === null ? "—" : facet.value}
                    </span>
                  </strong>
                  <span className="muted small">{facet.note}</span>
                </li>
              ))}
            </ul>
          </div>

          {/* 画像分拆成三样说：只练过的那几个知识点分再高，也撑不起整个学段（分母的幸存者偏差）。 */}
          {data.aspects && (
            <div>
              <h3>这个分的三个来历</h3>
              <div className="profile-aspects">
                {[
                  [
                    "覆盖率",
                    data.aspects.coverage,
                    `学过的知识点里练过 ${data.aspects.practised} 个`,
                  ],
                  [
                    "深度",
                    data.aspects.depth,
                    "练过的现在还站得多高；隔久了没练的往回收一点算",
                  ],
                  [
                    "保鲜度",
                    data.aspects.freshness,
                    `练过的里最近练过的有 ${data.aspects.fresh} 个`,
                  ],
                ].map(([name, value, note]) => (
                  <div key={String(name)} className="profile-bar">
                    <div className="row between">
                      <span>{name}</span>
                      <span className="muted small">
                        {scoreWord(Number(value))}
                      </span>
                    </div>
                    <div className="bar">
                      <span
                        style={{ width: `${Math.min(100, Number(value))}%` }}
                      />
                    </div>
                    <span className="muted small">{note}</span>
                  </div>
                ))}
              </div>
              <p className="muted small">
                {`上面的 ${scoreWord(data.score)} 分是练过的知识点的平均；学过的里面只练了 ${data.aspects.coverage}%，按整个学段算就是 ${scoreWord(data.aspects.overall)} 分（覆盖率 × 深度）。保鲜度掉下来的，排计划时会先排一道热身题。`}
              </p>
            </div>
          )}

          <div>
            <h3>增长曲线</h3>
            <p className="muted small">
              {CURVE_NOTE}
              {data.curve.length <= 1 && " 才练了一天，多练几天才连得成线。"}
            </p>
            <Curve points={data.curve} marks={data.marks} ruler={ruler} />
          </div>

          <div className="profile-grid">
            <div>
              <h3>哪块强、哪块弱</h3>
              {data.strands.map((row) => (
                <div key={row.name} className="profile-bar">
                  <div className="row between">
                    <span>{row.name}</span>
                    <span className="muted small">
                      {scoreWord(row.score)} 分 · {row.kps} 个知识点
                    </span>
                  </div>
                  <div className="bar">
                    <span
                      style={{
                        width: `${((row.score - LOWEST) / (100 - LOWEST)) * 100}%`,
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
            <div>
              <h3>提分最快的地方</h3>
              {data.moves.length === 0 && (
                <p className="muted small">练过的都接近本年级的最高档了。</p>
              )}
              <ol className="profile-moves">
                {data.moves.map((row) => (
                  <li key={row.kp_id}>
                    <strong>{row.name}</strong>{" "}
                    <span className="badge muted">{row.status_word}</span>
                    <br />
                    <span className="muted small">
                      {`现在 ${scoreWord(row.score)} 分，练到 ${row.target} 分${
                        row.status_word === "稳"
                          ? "（再上一个台阶）"
                          : "（练稳）"
                      }：这一科大约涨 ${row.lift} 分`}
                    </span>
                  </li>
                ))}
              </ol>
              {data.moves.length > 1 && (
                <p className="muted small">
                  这几个都练上去，大约一共涨 {lift.toFixed(1)} 分。
                </p>
              )}
            </div>
            <div>
              <h3>里程碑</h3>
              <Milestones rows={data.milestones} />
            </div>
          </div>

          {/* 跨章的那一层：思想方法（分类讨论、数形结合……）用得顺不顺；还有平时一道题用多久。 */}
          <div className="profile-grid">
            <div>
              <h3>思想方法</h3>
              {data.methods && data.methods.stories.length > 0 ? (
                <>
                  <ol className="profile-moves">
                    {data.methods.stories.slice(0, 6).map((row) => (
                      <li key={row.method_id}>
                        <strong>{row.name ?? row.method_id}</strong>{" "}
                        <span className="badge muted">
                          {row.items} 道里自己做对 {row.clean} 道
                        </span>
                        <br />
                        <span className="muted small">
                          {[
                            row.streak > 0
                              ? `最近连着做对 ${row.streak} 道`
                              : "最近一道没做出来",
                            row.top > 0 ? `做对过第 ${row.top} 档的` : "",
                            data.methods?.weak.some(
                              (weak) => weak.method_id === row.method_id,
                            )
                              ? "要留意：练的时候多想想什么时候用它"
                              : "",
                          ]
                            .filter(Boolean)
                            .join("，")}
                        </span>
                      </li>
                    ))}
                  </ol>
                  <p className="muted small">
                    一道题用到哪种方法，是出题的时候定下的。要留意的那几种，练到时会多问一句
                    “这道题为什么想到用它”。
                  </p>
                </>
              ) : (
                <p className="muted small">
                  做过几道题，才看得出哪种思想方法（分类讨论、数形结合……）用得顺。
                </p>
              )}
            </div>
            <div>
              <h3>做题的快慢</h3>
              {data.pacing &&
              data.pacing.items > 0 &&
              data.pacing.median !== null ? (
                <p className="muted small">
                  {`在这里做的 ${data.pacing.items} 道题，一道从出来到交，通常 ${Math.round(data.pacing.median / 60)} 分钟上下；${
                    data.pacing.quick > 0
                      ? `有 ${data.pacing.quick} 道不到 ${data.pacing.quick_seconds} 秒就看了解答，是秒看的。`
                      : "没有哪道是没想就看解答的。"
                  } 考场上的配速，先照这个看个大概。`}
                </p>
              ) : (
                <p className="muted small">
                  做过的题还不够看出一道题通常用多久。
                </p>
              )}
            </div>
          </div>

          {data.notes.length > 0 && (
            <div>
              <h3>教练的观察</h3>
              <ul className="profile-notes">
                {data.notes.map((note) => (
                  <li key={note.id}>
                    <span className="badge muted">{note.kind_word}</span>{" "}
                    {note.kp_names.length > 0 && (
                      <span className="muted small">
                        {note.kp_names.join("、")}：
                      </span>
                    )}
                    {note.text}
                  </li>
                ))}
              </ul>
              <p className="muted small">
                觉得哪条不对，到“成长”页的“教练对我的了解”里改或者收起来。
              </p>
            </div>
          )}

          <p className="muted small">
            {papersOnly
              ? `到这里还没有做过题；录进来的 ${data.facts.papers} 份卷子上共 ${data.facts.paper_items ?? 0} 道题，分是从它们算的。`
              : `到现在练了 ${data.facts.sessions} 回、${data.facts.minutes} 分钟、${data.facts.items} 道题${
                  (data.facts.paper_items ?? 0) > 0
                    ? `，卷子上另有 ${data.facts.paper_items} 道题`
                    : ""
                }，测到 ${data.coverage.inside} 个知识点（${data.coverage.scope_word}一共 ${data.coverage.scope} 个，${data.coverage.percent}%）。没测到的还不算，测到了分数才准。`}
            {data.facts.skipped > 0 &&
              `另有 ${data.facts.skipped} 道题没交就过去了（空着交、看了解答或者换掉了），不算在分里。`}
            {`上次有记录：${data.facts.updated_at ? moment(data.facts.updated_at) : "—"}。`}
          </p>
          <HowItWorks scale={data.scale} />
        </>
      )}
    </section>
  );
}

/** 这个 100 分是怎么算的。给家长和孩子都讲得通。 */
function HowItWorks({
  scale,
}: {
  scale: { tier: number; word: string; score: number }[];
}) {
  return (
    <details className="profile-how">
      <summary>这个分是怎么算的</summary>
      <p>
        每个练过的知识点都有一段“掌握度”，是按每一道题的对错、第几档、用没用提示一点一点累加出来的。
        稳做哪一档的题，就折成哪一档的分；一科的分是所有练过的知识点的平均。
      </p>
      <p>
        每个知识点的分先按做过几道题打折：只做过一道的只算一半，两道算三分之二，做得越多越接近记录算出来的分。
        所以刚练不久分数偏低是正常的，多练几道自己会上来。尺子和考试对齐：中档题稳了只是及格线上一点，较难的题稳了才是良好。
      </p>
      <table className="data">
        <thead>
          <tr>
            <th>稳做哪一档的题</th>
            <th>折成多少分</th>
          </tr>
        </thead>
        <tbody>
          {scale.map((row) => (
            <tr key={row.tier}>
              <td>
                第 {row.tier} 档 · {row.word}
              </td>
              <td>{row.score}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">
        能力六边形里，准确、独立、挑战、稳定看的是做题；坚持、好奇看的是平常怎么学。
        画像不存分数，每次打开都按记录重新算一遍。
      </p>
    </details>
  );
}
