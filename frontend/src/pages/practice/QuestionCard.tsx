import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../../api";
import PhotoPicker from "../../components/PhotoPicker";
import RichText from "../../components/RichText";
import Spinner from "../../components/Spinner";
import { answerHint, tierLabel, typingHint } from "../../labels";
import type {
  Action,
  Confirmation,
  Item,
  PaperItemOnCard,
  SessionView as View,
  Tier,
} from "../../types";
import { working } from "./useSession";

type Act = (action: Action) => Promise<View | null>;

interface CardProps {
  view: View;
  act: Act;
  acting: boolean;
}

interface TierProps extends CardProps {
  tiers: Tier[];
}

export default function QuestionCard({ view, act, acting, tiers }: TierProps) {
  const { item, confirmation, session } = view;
  const busy = working(view) || acting;
  // 错题复习：一道一道做以前做错的题的变式题，没有升降档。
  const reviewing = session.mode === "review";
  // 补漏诊断：学过、可还没练过的知识点，每个做一道题，交一次就定，不给提示。
  const diagnosing = session.mode === "diagnose";
  // 试卷讲评：卷子上没拿到分的题一道一道讲，不用再交。
  const onPaper = session.mode === "paper";

  if (confirmation) {
    return (
      <ConfirmationCard
        key={confirmation.id}
        view={view}
        act={act}
        acting={acting}
      />
    );
  }
  if (
    session.mode === "photo" &&
    (item === null || item.status === "skipped")
  ) {
    return <PhotoNext view={view} act={act} acting={acting} />;
  }
  if (item === null || item.status === "skipped" || item.status === "void") {
    return (
      <section className="card">
        <h2>这里暂时没有题</h2>
        <p className="muted small">
          {reviewing
            ? "这道复习题没出成。点一下，这道错题重新来。"
            : diagnosing
              ? "这个知识点的题没出成。点一下，重新出一道。"
              : "上一道题没出成。点一下，重新出一道。"}
        </p>
        <button
          type="button"
          className="button primary"
          disabled={busy}
          onClick={() => void act({ action: "next_question" })}
        >
          {reviewing ? "重新来这道" : "换一题"}
        </button>
      </section>
    );
  }
  if (item.status === "preparing") {
    // 高档位的题，出题和验题各要几十秒。先说一声，孩子不至于以为卡住了。
    const slow = item.tier >= 4 ? "难题要多想一会儿，通常一两分钟。" : "";
    return (
      <section className="card">
        <Spinner>
          {session.mode === "photo"
            ? "正在读题，解题员先独立解一遍。难题要多想一会儿，通常一分钟上下。"
            : reviewing || onPaper
              ? "正在照着你以前做错的题出一道变式题，出好了还要请验题员先做一遍。难题要多想一会儿。"
              : diagnosing
                ? "正在出这个知识点的题，出好了还要请验题员先做一遍。"
                : session.kp_ids.length > 1
                  ? "正在出组合题：要把几个知识点串在一起的题不好出，出好了还要请验题员先做一遍。可能要等几分钟。"
                  : `正在出${tierLabel(tiers, item.tier)}的题，出好了还要请验题员先做一遍。${slow}`}
        </Spinner>
      </section>
    );
  }
  if (item.status === "grading") {
    return (
      <section className="card">
        <Spinner>正在批改，一步一步看……</Spinner>
      </section>
    );
  }
  if (item.status === "confirming") {
    return (
      <section className="card">
        <Spinner>等你确认题目读得对不对。</Spinner>
      </section>
    );
  }
  if (item.paper) {
    return (
      <PaperQuestionCard
        key={item.id}
        item={item}
        paper={item.paper}
        view={view}
        act={act}
        acting={acting}
      />
    );
  }
  return (
    <ReadyCard
      key={item.id}
      item={item}
      view={view}
      act={act}
      acting={acting}
      tiers={tiers}
    />
  );
}

/** 讲评时卷子上的一道题：题目、你当时写的、老师的批改。不用再交，跟教练说话就行。 */
function PaperQuestionCard({
  item,
  paper,
  view,
  act,
  acting,
}: CardProps & { item: Item; paper: PaperItemOnCard }) {
  const busy = working(view) || acting;
  const coach = view.student.coach_name;
  const scores = [
    paper.score_got !== null ? `得 ${paper.score_got} 分` : "",
    paper.score_full !== null ? `满分 ${paper.score_full} 分` : "",
  ].filter(Boolean);
  return (
    <>
      <section className="card question">
        <div className="row between wrap">
          <span className="badge primary">{paper.mark_word}</span>
          {scores.length > 0 && (
            <span className="muted small">{scores.join("，")}</span>
          )}
        </div>
        <RichText text={item.stem} />
        {item.figure_note && (
          <div className="muted small figure-note">
            图里有什么：
            <RichText text={item.figure_note} />
          </div>
        )}
        <div className="original-answer">
          <strong>你当时写的</strong>
          {paper.crop_url && (
            <a href={paper.crop_url} target="_blank" rel="noreferrer">
              <img
                className="photo-thumb"
                src={paper.crop_url}
                alt="你在卷面上的作答"
              />
            </a>
          )}
          {paper.student_answer ? (
            <RichText text={paper.student_answer} />
          ) : (
            <p className="muted">（没写）</p>
          )}
          {paper.teacher_comment && (
            <p>
              <span className="muted small">老师的批改：</span>
              {paper.teacher_comment}
            </p>
          )}
          {paper.error_name && (
            <p className="muted small">
              卷面上记的错因：{paper.error_name}
              {paper.first_error_step
                ? `，第 ${paper.first_error_step} 步先出错`
                : ""}
            </p>
          )}
        </div>
        {item.solution_steps.length > 0 && (
          <div className="solution-inline">
            <strong>参考解答（录入时核对过的）</strong>
            <RichText
              text={item.solution_steps
                .map((step, index) => `${index + 1}. ${step}`)
                .join("\n")}
            />
            {item.final_answer && (
              <p>
                <strong>答案：</strong>
                <RichText text={item.final_answer} />
              </p>
            )}
          </div>
        )}
        <div className="row wrap tools">
          {paper.variant_allowed && (
            <button
              type="button"
              className="button primary"
              disabled={busy}
              onClick={() => void act({ action: "variant" })}
            >
              做一道变式题
            </button>
          )}
          {item.solution_ready && (
            <button
              type="button"
              className="button"
              disabled={busy || item.viewed_solution}
              onClick={() => void act({ action: "view_solution" })}
            >
              看解答
            </button>
          )}
          <button
            type="button"
            className="button ghost"
            disabled={busy}
            onClick={() => void act({ action: "next_question" })}
          >
            这题先跳过
          </button>
        </div>
        <p className="muted small">
          先跟{coach}
          说说你当时是怎么想的，再听它讲。哪里没听懂就直说；这道想跳过也行。
        </p>
      </section>
    </>
  );
}

function ReadyCard({
  item,
  view,
  act,
  acting,
  tiers,
}: TierProps & { item: Item }) {
  const busy = working(view) || acting;
  const ownPhoto = view.session.mode === "photo";
  // 讲评里插进来的变式题，做法和错题复习一样：自己做完交，不用升降档。
  const reviewing =
    view.session.mode === "review" ||
    (view.session.mode === "paper" && item.source === "review");
  const diagnosing = view.session.mode === "diagnose";
  const nextHint = Math.min(item.max_hint_level + 1, 3);
  const photo = item.question_photo_id
    ? api.files.url(item.question_photo_id)
    : "";

  return (
    <>
      <section className="card question">
        <div className="row between wrap">
          <span className="badge primary">{tierLabel(tiers, item.tier)}</span>
          {item.attempts > 0 && (
            <span className="muted small">交过 {item.attempts} 次</span>
          )}
        </div>
        {photo && (
          <a href={photo} target="_blank" rel="noreferrer">
            <img className="photo-thumb" src={photo} alt="你拍的题目" />
          </a>
        )}
        <RichText text={item.stem} />
        {item.figure_note && (
          <div className="muted small figure-note">
            图里有什么：
            <RichText text={item.figure_note} />
          </div>
        )}

        {item.solution_steps.length > 0 && (
          <div className="solution-inline">
            <strong>参考解答</strong>
            <RichText
              text={item.solution_steps
                .map((step, index) => `${index + 1}. ${step}`)
                .join("\n")}
            />
            {item.final_answer && (
              <p>
                <strong>答案：</strong>
                <RichText text={item.final_answer} />
              </p>
            )}
          </div>
        )}

        {diagnosing ? (
          <p className="muted small">
            这是诊断，不给提示。会就做出来；不会就点“不会，空着交”，换下一个知识点。
          </p>
        ) : (
          <>
            <div className="row wrap tools">
              {[1, 2, 3].map((level) => (
                <button
                  key={level}
                  type="button"
                  className={
                    level <= item.max_hint_level ? "button used" : "button"
                  }
                  disabled={busy || level !== nextHint}
                  onClick={() => void act({ action: "hint", level })}
                >
                  {level <= item.max_hint_level
                    ? `提示 ${level}（再讲一遍）`
                    : `要提示 ${level}`}
                </button>
              ))}
              <button
                type="button"
                className="button"
                disabled={busy || item.viewed_solution}
                title={
                  item.solution_ready
                    ? ""
                    : "这道题没有核对过的参考解答，点下去是教练讲它自己的解法"
                }
                onClick={() => void act({ action: "view_solution" })}
              >
                {item.solution_ready ? "看解答" : "听教练讲解"}
              </button>
            </div>
            <p className="muted small">
              {ownPhoto
                ? "提示一级一级来：先给方向，再给关键一步。先自己想，想不出来再点。"
                : reviewing
                  ? "提示一级一级来：先给方向，再给关键一步。自己做出来才算这次复习过关；要了提示或者看了解答，这次不算，明天换个样子再来。"
                  : "提示一级一级来：先给方向，再给关键一步。独立做对，下一题就升一档；觉得难就说一声，下一题降一档。"}
            </p>
          </>
        )}
        {!item.solution_ready && (
          <p className="muted small">
            这道题解题员没能先解出来，没有核对过的参考答案。做出来后交给教练，它会仔细帮你一起检查。
          </p>
        )}

        <div className="row wrap tools">
          {ownPhoto ? (
            <button
              type="button"
              className="button ghost"
              disabled={busy}
              onClick={() => void act({ action: "next_question" })}
            >
              这道不做了，换一道
            </button>
          ) : reviewing ? (
            <button
              type="button"
              className="button ghost"
              disabled={busy}
              onClick={() => void act({ action: "next_question" })}
            >
              这道先跳过
            </button>
          ) : diagnosing ? (
            <button
              type="button"
              className="button ghost"
              disabled={busy}
              onClick={() => void act({ action: "next_question" })}
            >
              这个知识点跳过
            </button>
          ) : (
            <>
              <button
                type="button"
                className="button ghost"
                disabled={busy}
                onClick={() => void act({ action: "next_question" })}
              >
                换一题
              </button>
              <button
                type="button"
                className="button ghost"
                disabled={busy || item.tier <= 1}
                onClick={() =>
                  void act({ action: "next_question", direction: "easier" })
                }
              >
                太难了
              </button>
              <button
                type="button"
                className="button ghost"
                disabled={busy}
                onClick={() =>
                  void act({ action: "next_question", direction: "harder" })
                }
              >
                太简单了
              </button>
            </>
          )}
        </div>
      </section>

      {item.grading && <GradingCard item={item} act={act} acting={acting} />}
      <SubmitCard item={item} view={view} act={act} acting={acting} />
    </>
  );
}

function GradingCard({
  item,
  act,
  acting,
}: {
  item: Item;
  act: Act;
  acting: boolean;
}) {
  const grading = item.grading;
  if (!grading) return null;
  const steps = grading.steps;

  return (
    <section
      className={grading.final_correct ? "card grading ok" : "card grading"}
    >
      <div className="row between wrap">
        <strong>
          {grading.final_correct
            ? "做对了！"
            : steps.length === 0
              ? "这次没能批改"
              : `还差一点：${grading.error_name}`}
        </strong>
        {item.work_photo_id && (
          <a
            href={api.files.url(item.work_photo_id)}
            target="_blank"
            rel="noreferrer"
          >
            对照我的照片
          </a>
        )}
      </div>
      {!grading.final_correct && steps.length > 0 && (
        <p className="muted small">
          {/* 每一步都对、只是没做到底：不能说第几步出了问题。 */}
          {grading.first_error_step === null &&
          steps.every((step) => step.correct)
            ? "写出来的步骤都对，还没有做完。接着往下做。"
            : `第 ${grading.first_error_step ?? steps[0].index} 步先出了问题。改一改，再交一次。`}
        </p>
      )}
      {item.review?.passed !== null && item.review?.passed !== undefined && (
        <p
          className={
            item.review.passed ? "review-verdict ok" : "review-verdict"
          }
        >
          {item.review.passed
            ? "这次复习算过关。"
            : "这次复习还不算过关，明天换个样子再来一遍。"}
        </p>
      )}
      {steps.length > 0 && (
        <ol className="steps-check">
          {steps.map((step) => (
            <li key={step.index} className={step.correct ? "ok" : "bad"}>
              <span className="mark" aria-hidden>
                {step.correct ? "✓" : "✗"}
              </span>
              <div>
                <RichText text={step.text} />
                {step.issue && <RichText text={step.issue} />}
              </div>
            </li>
          ))}
        </ol>
      )}
      {item.can_reopen_reading && (
        <div className="row wrap">
          <button
            type="button"
            className="button ghost"
            disabled={acting}
            onClick={() => void act({ action: "reopen_reading" })}
          >
            读错了？改一改再批
          </button>
        </div>
      )}
    </section>
  );
}

function SubmitCard({ item, view, act, acting }: CardProps & { item: Item }) {
  const [mode, setMode] = useState<"photo" | "text">("photo");
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 交成功一次，照片选择框清空一次。
  const [round, setRound] = useState(0);
  const again = item.status === "graded";
  // 补漏诊断里可以空着交：那就是“这个不会”，记一笔就换下一个知识点。
  const blank =
    view.session.mode === "diagnose" && mode === "text" && text.trim() === "";

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      if (mode === "photo") {
        if (!file) return;
        const uploaded = await api.files.upload(
          view.session.student_id,
          "work_photo",
          file,
        );
        const next = await act({ action: "submit", artifact_id: uploaded.id });
        if (next) {
          setFile(null);
          setRound((value) => value + 1);
        }
      } else {
        const next = await act({ action: "submit", text });
        if (next) setText("");
      }
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setSending(false);
    }
  }

  const ready = mode === "photo" ? file !== null : blank || text.trim() !== "";

  return (
    <section className="card">
      <h2>{again ? "改好了？再交一次" : "在纸上做完了？"}</h2>
      <div className="segmented">
        <button
          type="button"
          className={mode === "photo" ? "selected" : ""}
          onClick={() => setMode("photo")}
        >
          拍照交
        </button>
        <button
          type="button"
          className={mode === "text" ? "selected" : ""}
          onClick={() => setMode("text")}
        >
          打字交
        </button>
      </div>
      {mode === "photo" ? (
        <PhotoPicker
          key={round}
          button="拍我的作答"
          hint="一步一步写清楚，拍全，别拍到阴影。"
          onPick={setFile}
        />
      ) : (
        <textarea
          rows={6}
          value={text}
          placeholder={answerHint(view.session.subject)}
          onChange={(event) => setText(event.target.value)}
        />
      )}
      {error && <p className="banner danger">{error}</p>}
      <div className="row">
        <button
          type="button"
          className="button primary"
          disabled={sending || acting || !ready}
          onClick={(event) => void submit(event)}
        >
          {again ? "再交一次" : blank ? "不会，空着交" : "交给教练"}
        </button>
      </div>
    </section>
  );
}

function ConfirmationCard({ view, act, acting }: CardProps) {
  const card = view.confirmation;
  if (!card) return null;
  // 按卡片编号绑定：换了一张卡，里面填的字从头来。
  return (
    <ConfirmationForm
      key={card.id}
      card={card}
      act={act}
      acting={acting}
      fromPage={Boolean(view.item?.from_page)}
    />
  );
}

function ConfirmationForm({
  card,
  act,
  acting,
  fromPage,
}: {
  card: Confirmation;
  act: Act;
  acting: boolean;
  // 这道题是从一页上挑出来的：读错了是回去重新挑，不是重新拍。
  fromPage: boolean;
}) {
  const cardId = card.id;
  const isQuestion = card.kind === "question_read";
  const { payload } = card;
  const [lines, setLines] = useState((payload.lines ?? []).join("\n"));
  const [stem, setStem] = useState(payload.stem ?? "");
  const [figureNote, setFigureNote] = useState(payload.figure_note ?? "");
  const photo = payload.artifact_id ? api.files.url(payload.artifact_id) : "";

  function accept() {
    void act(
      isQuestion
        ? {
            action: "confirm",
            confirmation_id: cardId,
            status: "accepted",
            stem,
            figure_note: figureNote,
          }
        : {
            action: "confirm",
            confirmation_id: cardId,
            status: "accepted",
            lines: lines
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean),
          },
    );
  }

  function reject() {
    void act({
      action: "confirm",
      confirmation_id: cardId,
      status: "rejected",
    });
  }

  const filled = isQuestion ? stem.trim() !== "" : lines.trim() !== "";

  return (
    <section className="card confirm">
      <h2>{isQuestion ? "题目读得对吗？" : "你写的是这些吗？"}</h2>
      <p className="muted small">
        {isQuestion
          ? "对着照片看一眼。读错了直接改，改完按你改的来。"
          : "对着照片看一眼。哪一步读错了就改哪一行，改完按你改的重新批。"}
      </p>
      {photo && (
        <a href={photo} target="_blank" rel="noreferrer">
          <img className="photo-preview" src={photo} alt="你的照片" />
        </a>
      )}
      {isQuestion ? (
        <>
          <label className="field">
            <span>题目</span>
            <textarea
              rows={5}
              value={stem}
              onChange={(event) => setStem(event.target.value)}
            />
          </label>
          <label className="field">
            <span>图里有什么（有图就写一句）</span>
            <input
              value={figureNote}
              onChange={(event) => setFigureNote(event.target.value)}
            />
          </label>
        </>
      ) : (
        <label className="field">
          <span>我读到的每一步（一行一步）</span>
          <textarea
            rows={6}
            value={lines}
            onChange={(event) => setLines(event.target.value)}
          />
        </label>
      )}
      <div className="row wrap">
        <button
          type="button"
          className="button primary"
          disabled={acting || !filled}
          onClick={accept}
        >
          {isQuestion ? "题目没问题" : "就是这样，继续批"}
        </button>
        <button
          type="button"
          className="button"
          disabled={acting}
          onClick={reject}
        >
          {isQuestion
            ? fromPage
              ? "读得不对，回去重新挑"
              : "读得不对，我重新拍"
            : "读错了，我重新交"}
        </button>
      </div>
    </section>
  );
}

function PhotoNext({ view, act, acting }: CardProps) {
  const [file, setFile] = useState<File | null>(null);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function next(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    setSending(true);
    setError(null);
    try {
      const uploaded = await api.files.upload(
        view.session.student_id,
        "question_photo",
        file,
      );
      await act({ action: "add_own_question", artifact_id: uploaded.id });
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setSending(false);
    }
  }

  async function nextTyped() {
    const text = typed.trim();
    if (!text) return;
    setSending(true);
    setError(null);
    try {
      await act({ action: "add_own_question", text });
      setTyped("");
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="card">
      <h2>下一道题</h2>
      <PhotoPicker
        button="拍下一道题"
        hint="把题目拍清楚，图也要拍全。"
        onPick={setFile}
      />
      <p className="muted small">或者把题目打出来：</p>
      <textarea
        rows={4}
        value={typed}
        placeholder={`题目原文。${typingHint(view.session.subject)}`}
        onChange={(event) => setTyped(event.target.value)}
      />
      {error && <p className="banner danger">{error}</p>}
      <div className="row wrap">
        <button
          type="button"
          className="button primary"
          disabled={!file || sending || acting}
          onClick={(event) => void next(event)}
        >
          开始问这道题
        </button>
        <button
          type="button"
          className="button primary"
          disabled={typed.trim() === "" || sending || acting}
          onClick={() => void nextTyped()}
        >
          问打出来的这道
        </button>
        <Link className="button ghost" to="/help">
          不问了，回到解题辅导
        </Link>
      </div>
    </section>
  );
}
