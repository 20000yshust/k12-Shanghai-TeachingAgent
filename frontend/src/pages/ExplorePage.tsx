// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../api";
import { moment } from "../labels";
import { useStudent } from "../student";
import type { ExploreTopic, SessionInfo } from "../types";

// 想不出问什么的时候，点一个就能开始。各科的例子不一样。
const EXAMPLES: Record<string, string[]> = {
  math: [
    "为什么圆周率算不尽？",
    "无穷大加一是多少？",
    "0.999… 到底等不等于 1？",
    "为什么负负得正？",
  ],
  physics: [
    "为什么天空是蓝的？",
    "为什么冰会浮在水上？",
    "磁铁为什么能吸铁？",
    "为什么声音在夜里传得更远？",
  ],
  chemistry: [
    "为什么铁会生锈？",
    "为什么切洋葱会流泪？",
    "汽水里的气泡是什么？",
    "蜡烛烧完变成了什么？",
  ],
  english: [
    "“OK”这个词是怎么来的？",
    "为什么英语的 I 永远大写？",
    "星期几的名字是怎么来的？",
    "break a leg 为什么是祝人好运？",
  ],
  chinese: [
    "“东西”为什么既是方向又是物品？",
    "古诗为什么要押韵？",
    "汉字是从图画变来的吗？",
    "李白和杜甫写的诗有什么不一样？",
  ],
  biology: [
    "人为什么要睡觉？",
    "为什么伤口会自己愈合？",
    "光合作用放出的氧气是从哪里来的？",
    "为什么有的双胞胎长得不一样？",
  ],
  geography: [
    "为什么上海夏天闷热、冬天湿冷？",
    "为什么月亮有时大白天也看得见？",
    "长江到了入海口为什么变得那么宽？",
    "沙尘暴的沙子是从哪里来的？",
  ],
  history: [
    "丝绸之路上的商人怎么互相听懂对方说话？",
    "古人没有钟，怎么知道时间？",
    "纸出现以前，人们把字写在哪儿？",
    "一个朝代为什么会灭亡？",
  ],
  politics: [
    "为什么要有法律？",
    "为什么要交税？",
    "网上的话是不是想说什么都行？",
    "为什么要少数服从多数？",
  ],
};

/** 课外探索的开始区：带着一个想知道“为什么”的问题来找教练聊。 */
export default function ExplorePage() {
  const { current, subject } = useStudent();
  // 按编号和学科绑定：换了孩子，或者换了一科，问到一半的从头来。
  return <ExploreStart key={`${current?.id ?? 0}:${subject}`} />;
}

function ExploreStart() {
  const navigate = useNavigate();
  const { current, students, subject, subjectName } = useStudent();
  const examples = EXAMPLES[subject] ?? EXAMPLES.math;
  const [question, setQuestion] = useState("");
  const [open, setOpen] = useState<SessionInfo | null>(null);
  const [topics, setTopics] = useState<ExploreTopic[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const studentId = current?.id ?? null;

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    Promise.all([
      api.sessions.history(studentId),
      // 探索过的清单取不到不影响开始聊。
      api.explore.topics(studentId).catch(() => [] as ExploreTopic[]),
    ])
      .then(([history, nextTopics]) => {
        if (cancelled) return;
        // 没结束的那次探索：别的练习没练完不在这儿提，“今日”页自己会提。
        setOpen(
          history.find(
            (session) =>
              session.status !== "ended" && session.mode === "explore",
          ) ?? null,
        );
        // 探索过的只列现在选的这一科挂上的；没挂上知识点的不算在哪一科。
        setTopics(
          nextTopics.filter(
            (topic) => !topic.subject || topic.subject === subject,
          ),
        );
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, subject]);

  if (!current) {
    return (
      <>
        <h1 className="page-title">课外探索</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，再来探索。"
            : "正在读取档案……"}
          <div className="row wrap">
            <Link className="button primary" to="/family">
              去建档案
            </Link>
          </div>
        </section>
      </>
    );
  }

  const coach = current.coach_name;
  // 探索地图里一个话题一行，聊过的带一句小结。
  const done = topics.filter((topic) => topic.summary !== "");

  async function begin(text: string) {
    if (studentId === null || text.trim() === "") return;
    setBusy(true);
    setError(null);
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        explore: true,
        text: text.trim(),
        subject,
      });
      navigate(`/practice/${view.session.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1 className="page-title">
        有一个问题想知道为什么？{" "}
        <span className="badge">{subjectName(subject)}</span>
      </h1>
      <p className="muted">
        上课没来得及问的、书上没讲的，都可以拿来问{coach}
        。它先弄清楚你问的是什么，再带着你一步一步想。这里没有题、不打分，
        聊完它会记住你对什么着迷，以后挑{subjectName(subject)}
        的课外材料给你。想聊别的科，在左侧栏“练哪一科”里换一科。
      </p>
      {error && <p className="banner danger">{error}</p>}

      {open && (
        <section className="card">
          <div className="row between wrap">
            <div>
              <strong>上次还有一个问题没聊完</strong>
              <p className="muted small">
                “{open.title}” · {moment(open.started_at)}
                开始的。接着那次，聊过的才记得住。
              </p>
            </div>
            <Link className="button primary" to={`/practice/${open.id}`}>
              接着那次
            </Link>
          </div>
        </section>
      )}

      <div className="start-grid">
        <section className="card">
          <h2>你想弄明白什么？</h2>
          <div className="stack compact">
            <p className="muted small">
              用一句话说出来就行，说不清楚也可以，{coach}会先问你。
            </p>
            <textarea
              rows={3}
              value={question}
              maxLength={500}
              placeholder={`比如：${examples[0]}`}
              onChange={(event) => setQuestion(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  void begin(question);
                }
              }}
            />
            <div className="row">
              <button
                type="button"
                className="button primary"
                disabled={question.trim() === "" || busy}
                onClick={() => void begin(question)}
              >
                {busy ? `${coach}正在听……` : "开始探索"}
              </button>
            </div>
            <p className="muted small">不知道问什么？点一个试试：</p>
            <div className="row wrap">
              {examples.map((example) => (
                <button
                  key={example}
                  type="button"
                  className="chip"
                  disabled={busy}
                  onClick={() => void begin(example)}
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        </section>

        <aside className="stack">
          <section className="card">
            <h2>接下来会怎样</h2>
            <ol className="steps">
              <li>
                先给这个问题挂上和它有关的知识点，再从家长同意的网站里找一篇可以看的材料。
              </li>
              <li>
                {coach}
                和你一问一答地聊。它说到的人名、年份，会先核对一遍再讲给你。
              </li>
              <li>
                聊完记下你对什么着迷。探索不算练习，档位和掌握度都不会变。
              </li>
            </ol>
            <p className="muted small">想聊多久都行，聊到你自己点结束。</p>
          </section>

          <section className="card">
            <h2>探索过的</h2>
            {done.length === 0 && <p className="muted small">还没探索过。</p>}
            <ul className="history">
              {done.map((topic) => (
                <li key={topic.id}>
                  <Link
                    to={`/practice/${topic.session_id}`}
                    className="history-row"
                  >
                    <span className="muted small">
                      {moment(topic.created_at)}
                    </span>
                    <span>{topic.question}</span>
                    <span className="muted small">{topic.summary}</span>
                  </Link>
                </li>
              ))}
            </ul>
            {done.length > 0 && (
              <p className="muted small">
                挂在知识点上的那些，在<Link to="/map">知识地图</Link>上能看到。
              </p>
            )}
          </section>
        </aside>
      </div>
    </>
  );
}
