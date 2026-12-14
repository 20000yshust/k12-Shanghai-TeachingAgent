import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../../api";
import MathTextarea from "../../components/MathTextarea";
import PhotoPicker from "../../components/PhotoPicker";
import { moment, typingHint } from "../../labels";
import { useStudent } from "../../student";
import type { SessionInfo } from "../../types";
import SourcePicker from "./SourcePicker";

const WAYS = [
  { id: "photo", label: "拍一道题" },
  { id: "page", label: "PDF 或一整页" },
  { id: "typed", label: "打字" },
] as const;

type Way = (typeof WAYS)[number]["id"];

/** 解题辅导的开始区：把一道不会做的题交给教练。 */
export default function HelpPage() {
  const { current, subject } = useStudent();
  // 按编号绑定：换了孩子、换了学科，选到一半的题从头来。
  return <HelpStart key={`${current?.id ?? 0}:${subject}`} />;
}

function HelpStart() {
  const navigate = useNavigate();
  const { current, students, subject, subjectName } = useStudent();
  const [way, setWay] = useState<Way>("photo");
  const [photo, setPhoto] = useState<File | null>(null);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<SessionInfo | null>(null);
  const studentId = current?.id ?? null;

  useEffect(() => {
    if (studentId === null) return;
    api.sessions
      .history(studentId)
      .then((history) =>
        setOpen(history.find((session) => session.status !== "ended") ?? null),
      )
      .catch(() => {
        // 查不到就当没有没做完的。
      });
  }, [studentId]);

  if (!current) {
    return (
      <>
        <h1 className="page-title">解题辅导</h1>
        <section className="card">
          {students.length === 0
            ? "先给孩子建一份档案，再来解题辅导。"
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

  async function begin(input: { artifact_id?: number; text?: string }) {
    if (studentId === null) return;
    setBusy(true);
    setError(null);
    try {
      const view = await api.sessions.start({
        student_id: studentId,
        kp_id: "",
        subject,
        ...input,
      });
      navigate(`/practice/${view.session.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function beginPhoto() {
    if (!photo) return;
    setBusy(true);
    try {
      const uploaded = await api.files.upload(
        studentId ?? 0,
        "question_photo",
        photo,
      );
      await begin({ artifact_id: uploaded.id });
    } catch (reason) {
      setError(describeError(reason));
      setBusy(false);
    }
  }

  async function fromPage(input: {
    artifact_id: number;
    box: number[];
    number: string;
    head: string;
    uploaded: number[];
  }) {
    if (studentId === null) return;
    setBusy(true);
    setError(null);
    try {
      const view = await api.help.start({
        student_id: studentId,
        subject,
        ...input,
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
        有一道题不会做？ <span className="badge">{subjectName(subject)}</span>
      </h1>
      <p className="muted">
        把题交给{coach}：它先自己解一遍，再带着你想，不会一上来就把答案告诉你。
      </p>
      <p className="muted small">
        现在按{subjectName(subject)}
        来读题、解题。是别的学科的题，在左边“练哪一科”里换一科。
        做不出来也没关系，这道题会记进错题本，过几天换个样子再练。
      </p>
      {error && <p className="banner danger">{error}</p>}

      {open && (
        <section className="card">
          <div className="row between wrap">
            <div>
              {/* 没结束的那一次不一定是解题辅导：别的练习没收尾，也从这里找得回来。 */}
              <strong>
                {open.mode === "photo"
                  ? "上次还有一次辅导没结束"
                  : "上次那一次练习还没结束"}
              </strong>
              <p className="muted small">
                {moment(open.started_at)}开始的。
                {open.mode === "photo"
                  ? "接着那次，谈过的才记得住。"
                  : "接着做完，做过的才记下来。"}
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
          <div className="segmented">
            {WAYS.map((entry) => (
              <button
                key={entry.id}
                type="button"
                className={way === entry.id ? "selected" : ""}
                onClick={() => setWay(entry.id)}
              >
                {entry.label}
              </button>
            ))}
          </div>

          {way === "photo" && (
            <div className="stack compact">
              <p className="muted small">
                把这一道题拍清楚，配图也要拍全。拍完先给你看一眼读得对不对。
              </p>
              <PhotoPicker
                button="拍这道题"
                hint="一道题一张，别把旁边的题拍进来太多。"
                onPick={setPhoto}
              />
              <div className="row">
                <button
                  type="button"
                  className="button primary"
                  disabled={!photo || busy}
                  onClick={() => void beginPhoto()}
                >
                  {busy ? "正在开始……" : "把这道题交给教练"}
                </button>
              </div>
            </div>
          )}

          {way === "page" && (
            <div className="stack compact">
              <p className="muted small">
                电子版的练习册或试卷，传进来后选出有这道题的一页，再点出是哪一道。
              </p>
              {studentId !== null && (
                <SourcePicker
                  studentId={studentId}
                  subject={subject}
                  onStart={fromPage}
                />
              )}
            </div>
          )}

          {way === "typed" && (
            <div className="stack compact">
              <p className="muted small">
                把题目原样打出来。{typingHint(subject)}
              </p>
              <MathTextarea
                rows={7}
                value={typed}
                placeholder="在这里输入题目……"
                onChange={setTyped}
              />
              <div className="row">
                <button
                  type="button"
                  className="button primary"
                  disabled={typed.trim() === "" || busy}
                  onClick={() => void begin({ text: typed.trim() })}
                >
                  {busy ? "正在开始……" : "把这道题交给教练"}
                </button>
              </div>
            </div>
          )}
        </section>

        <aside className="stack">
          <section className="card">
            <h2>接下来会怎样</h2>
            <ol className="steps">
              <li>录入员读题，你确认读得对。</li>
              <li>解题员先独立解一遍，难题可能要想一分多钟。</li>
              <li>
                {coach}
                问你试到了哪一步，顺着你的思路带。想要提示就点，实在不行再看解答。
              </li>
              <li>做出来就交给它批。没做出来的题会进错题本。</li>
            </ol>
          </section>
        </aside>
      </div>
    </>
  );
}
