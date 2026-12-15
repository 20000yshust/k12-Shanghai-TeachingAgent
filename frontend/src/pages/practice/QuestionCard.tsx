// 作者: Niles Yang，商用必究
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../../api";
import PhotoPicker from "../../components/PhotoPicker";
import RichText from "../../components/RichText";
import MathTextarea from "../../components/MathTextarea";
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
import NextSteps from "./NextSteps";
import { working } from "./useSession";
import { atWorkPhrase } from "./workingPhrase";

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
  // 混合盲测：几节的内容混着出，题卡上不说是哪一节，孩子自己看条件想。
  const mixing = session.mode === "mix";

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
  // 解题辅导：没有题，或者放下的那道还没问完，就是“下一道题”的入口。
  // 问完了的题（做对了、看过解答）留在卡片上：说一声怎么收场的，给出去处。
  if (
    session.mode === "photo" &&
    (item === null || (item.status === "skipped" && !item.finished))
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
    // 高档位的题，出题和验题各要几十秒。先说一声，再写出现在是谁在干活，孩子不至于以为卡住了。
    const slow = item.tier >= 4 ? "难题要多想一会儿，通常一两分钟。" : "";
    // 解题辅导里点了“再练一道类似的”：这时是在出那道题，不是在读自己带来的题。
    const similar = session.mode === "photo" && item.source === "review";
    return (
      <Waiting
        view={view}
        slow={
          session.mode === "photo" && !similar
            ? "读题、找知识点、解题是一步一步来的。题长、带图，或者很难，解题员会想得久一点。"
            : "还没出好：要么出题员想得久，要么前几稿被验题员打回、正在重出，都是正常的。"
        }
      >
        {similar
          ? "正在照着你刚问的题出一道类似的，出好了还要请解题员先做一遍。难题要多想一会儿，通常一分钟上下。"
          : session.mode === "photo"
            ? "正在读题，解题员先独立解一遍。难题要多想一会儿，通常一分钟上下。"
            : reviewing || onPaper
              ? "正在照着你以前做错的题出一道变式题，出好了还要请验题员先做一遍。难题要多想一会儿。"
              : diagnosing
                ? "正在出这个知识点的题，出好了还要请验题员先做一遍。"
                : mixing
                  ? "正在出盲测的题，出好了还要请验题员先做一遍。"
                  : session.kp_ids.length > 1
                    ? "正在出组合题：要把几个知识点串在一起的题不好出，出好了还要请验题员先做一遍。通常一分钟上下。"
                    : `正在出${tierLabel(tiers, item.tier)}的题，出好了还要请验题员先做一遍。${slow}`}
      </Waiting>
    );
  }
  if (item.status === "grading") {
    return (
      <Waiting view={view} slow="这道题步骤多，批改员要多看一会儿。">
        正在批改，一步一步看……
      </Waiting>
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

/** 等模型的时候：先说在等什么，下面写现在是谁在干活、等了多久。看得到它在动，孩子不至于以为卡住了。 */
function Waiting({
  view,
  slow,
  children,
}: {
  view: View;
  slow: string;
  children: ReactNode;
}) {
  const seconds = useSeconds();
  const status = view.item?.status ?? "";
  const now = (view.at_work ?? [])
    .filter((entry) => FOR_STEP[status]?.includes(entry.role))
    .map((entry) => atWorkPhrase(entry, status))
    .join("，");
  return (
    <section className="card">
      <Spinner>{children}</Spinner>
      {seconds >= 3 && (
        <p className="waiting-note">
          {now ? `${now}。` : status === "grading" ? "批改员还在看。" : ""}
          已经等了 {seconds} 秒。
        </p>
      )}
      {seconds >= 45 && <p className="waiting-note">{slow}</p>}
    </section>
  );
}

// 这一步用得上的角色。上一道题落选的稿子还在后台收尾时，不能让它们出现在“正在批改”里。
const FOR_STEP: Record<string, readonly string[]> = {
  preparing: ["出题员", "验题员", "核对员", "录入员", "标注员"],
  grading: ["录入员", "批改员"],
};

/** 从显示出来那一刻起，过了几秒。 */
function useSeconds(): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(
      () => setSeconds((passed) => passed + 1),
      1000,
    );
    return () => window.clearInterval(timer);
  }, []);
  return seconds;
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
  // 解题辅导里点了“再练一道类似的”之后的那道题：做法和错题复习一样，自己做完交，不用升降档。
  const similar = ownPhoto && item.source === "review";
  // 讲评里插进来的变式题，做法和错题复习一样：自己做完交，不用升降档。
  const reviewing =
    view.session.mode === "review" ||
    ((view.session.mode === "paper" || similar) && item.source === "review");
  // 解题辅导：这道题问完了（做对了，或者看过解答；趁热做的那道类似的题交过一次就算）。
  const done = ownPhoto && item.finished;
  // 孩子点了“再问一道题”：卡片换成拍下一道的入口。这只是界面上的事，不用等后端。
  // 批改过的题后端不会改状态（对错、逐步判定都要留着看），所以这一下得记在这儿。
  const [leaving, setLeaving] = useState(false);
  // 问完了还想把这道题自己做一遍：点了才摆出交卷框，哪个去处都不是默认的。
  const [redoing, setRedoing] = useState(false);
  // 靠提示或者看解答才问完的，可以把原题合上解答再做一遍。自己独立做出来的不用；
  // 趁热做的那道类似的题交一次就定了。
  const canRedo = done && !similar && !item.solved_alone;
  // 交过一遍还没做对的，交卷框就一直摆着：批改卡上说的“改一改，再交一次”交的就是它。
  const redoOpen =
    canRedo &&
    (redoing ||
      (item.status === "graded" &&
        item.grading !== null &&
        !item.grading.final_correct));
  const diagnosing = view.session.mode === "diagnose";
  const nextHint = Math.min(item.max_hint_level + 1, 3);
  const photo = item.question_photo_id
    ? api.files.url(item.question_photo_id)
    : "";

  if (done && leaving) {
    return <PhotoNext view={view} act={act} acting={acting} />;
  }

  return (
    <>
      <section className="card question">
        <div className="row between wrap">
          <div className="row">
            <span className="badge primary">{tierLabel(tiers, item.tier)}</span>
            {item.blind && <span className="badge">盲测</span>}
            {item.warm && <span className="badge">热身题</span>}
          </div>
          {item.attempts > 0 && (
            <span className="muted small">交过 {item.attempts} 次</span>
          )}
        </div>
        {item.blind && (
          <p className="muted small">
            盲测：这道不说考哪一节。先看条件，想想该用学过的哪一样。
          </p>
        )}
        {item.warm && (
          <p className="muted small">
            这是热身题：隔了好些天没练的旧知识，先做一道顺手的，再练今天的。
          </p>
        )}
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
        {/* 教练讲题用的图都贴着对应的话摆在对话里（见 ChatFigure）；题目卡上不再重复。 */}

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

        {/* 问完了：这道题的卡片只剩题目和看过的解答。怎么说、接下来做什么，在下面的批改结果之后。 */}
        {done ? null : diagnosing ? (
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
                  disabled={busy || level > nextHint}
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
                : similar
                  ? "提示一级一级来：先给方向，再给关键一步。自己做得出来，刚才讲的才算会了。"
                  : reviewing
                    ? "提示一级一级来：先给方向，再给关键一步。自己做出来才算这次复习过关；要了提示或者看了解答，这次不算，明天换个样子再来。"
                    : view.session.mode === "mix"
                      ? "盲测考的是自己能不能想起来：先看条件想一会儿，实在想不出来再要提示、看解答。"
                      : "提示一级一级来：先给方向，再给关键一步。独立做对，下一题就升一档；觉得难就说一声，下一题降一档。"}
            </p>
          </>
        )}

        {!item.solution_ready && (
          <p className="muted small">
            这道题解题员没能先解出来，没有核对过的参考答案。做出来后交给教练，它会仔细帮你一起检查。
          </p>
        )}

        {!done && (
          <div className="row wrap tools">
            {ownPhoto && !similar ? (
              <button
                type="button"
                className="button ghost"
                disabled={busy}
                onClick={async () => {
                  await act({ action: "next_question" });
                  setLeaving(true);
                }}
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
                {/* 盲测一题换一个知识点、热身题做完就是今天的主菜：这两个不说升降档。 */}
                {!item.blind && !item.warm && (
                  <>
                    <button
                      type="button"
                      className="button ghost"
                      disabled={busy || item.tier <= 1}
                      onClick={() =>
                        void act({
                          action: "next_question",
                          direction: "easier",
                        })
                      }
                    >
                      太难了
                    </button>
                    <button
                      type="button"
                      className="button ghost"
                      disabled={busy}
                      onClick={() =>
                        void act({
                          action: "next_question",
                          direction: "harder",
                        })
                      }
                    >
                      太简单了
                    </button>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </section>

      {item.grading && (
        <GradingCard item={item} similar={similar} act={act} acting={acting} />
      )}
      {/* 没问完的一直能交；问完了的，点了“自己做一遍再交”才摆出来。 */}
      {(!done || redoOpen) && (
        <SubmitCard
          item={item}
          view={view}
          act={act}
          acting={acting}
          redo={done}
        />
      )}
      {done && (
        <QuestionDone
          item={item}
          view={view}
          act={act}
          acting={acting}
          onAgain={() => setLeaving(true)}
          onRedo={canRedo ? () => setRedoing(true) : null}
          redoOpen={redoOpen}
        />
      )}
    </>
  );
}

/** 解题辅导里一道题问完了：说一声这道题是怎么收场的，再给出去处。
 *  自己做一遍再交、再讲一遍关键一步、再练一道类似的、从这道题往下走、再问一道题——
 *  哪个都不是默认的，孩子自己点。 */
function QuestionDone({
  item,
  view,
  act,
  acting,
  onAgain,
  onRedo,
  redoOpen,
}: CardProps & {
  item: Item;
  onAgain: () => void;
  onRedo: (() => void) | null;
  // 交卷框已经摆出来了：那个按钮就不用再摆一次。
  redoOpen: boolean;
}) {
  const busy = working(view) || acting;
  // 他自己带来的题，没能独立做出来的在错题本里，才有“再练一道类似的”；趁热做的那道本身没有。
  const brought = item.source !== "review";
  // 趁热做的那道题过没过关，上面的批改卡已经说了，这里不重复。
  const said = !brought
    ? ""
    : item.solved_alone
      ? "这道题你自己做出来了。"
      : "这道题记进错题本了：过几天会换个样子再练一遍。";
  return (
    <section className="card question-done">
      <h3>这道题问完了</h3>
      {said && <p>{said}</p>}
      <div className="row wrap tools">
        {onRedo && (
          <>
            {!redoOpen && (
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={onRedo}
              >
                自己做一遍再交
              </button>
            )}
            {/* 看过解答以后三级提示都开着（后端认这个）：请教练把关键一步换个说法再讲。 */}
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void act({ action: "hint", level: 3 })}
            >
              再讲一遍关键一步
            </button>
          </>
        )}
        {brought && item.variant_allowed && (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => void act({ action: "variant" })}
          >
            再练一道类似的
          </button>
        )}
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={onAgain}
        >
          再问一道题
        </button>
      </div>
      {onRedo && (
        <p className="muted small">
          哪一步没看懂，也可以在对话框里直接问{view.student.coach_name}。
        </p>
      )}
      <NextSteps
        steps={view.session.next}
        studentId={view.session.student_id}
        subject={view.session.subject}
        title="从这道题往下走"
      />
    </section>
  );
}

function GradingCard({
  item,
  similar,
  act,
  acting,
}: {
  item: Item;
  // 解题辅导里趁热做的那道类似的题：过没过关的说法不说“复习”。
  similar: boolean;
  act: Act;
  acting: boolean;
}) {
  const grading = item.grading;
  if (!grading) return null;
  const steps = grading.steps;
  // 解题辅导里趁热做的那道类似的题，交一次就定了：下面已经说了明天再来一遍，不用再交。
  const again = similar ? "" : "改一改，再交一次。";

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
            : `第 ${grading.first_error_step ?? steps[0].index} 步先出了问题。${again}`}
        </p>
      )}
      {item.review?.passed !== null && item.review?.passed !== undefined && (
        <p
          className={
            item.review.passed ? "review-verdict ok" : "review-verdict"
          }
        >
          {item.review.passed
            ? similar
              ? "这道类似的题你自己做出来了。"
              : "这次复习算过关。"
            : similar
              ? "这道类似的题还没做出来，明天换个样子再来一遍。"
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

function SubmitCard({
  item,
  view,
  act,
  acting,
  redo = false,
}: CardProps & { item: Item; redo?: boolean }) {
  const [mode, setMode] = useState<"photo" | "text">("photo");
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 交成功一次，照片选择框清空一次。
  const [round, setRound] = useState(0);
  const again = item.status === "graded";
  // 解题辅导里一道题问完了，又想把它自己做一遍：这是头一回交，说法不一样。
  const redoing = redo && !again;
  // 补漏诊断里可以空着交：那就是“这个不会”，记一笔就换下一个知识点。
  const blank =
    view.session.mode === "diagnose" && mode === "text" && text.trim() === "";

  // “先给教练看看”：做到一半的过程、想问的一句。不批改，不算交作业。补漏诊断里没有这一说。
  const canDraft = view.session.mode !== "diagnose";

  // kind 是 submit（交作业，要批改）或者 draft（先给教练看看）。
  async function send(kind: "submit" | "draft", event: FormEvent) {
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
        const next = await act({ action: kind, artifact_id: uploaded.id });
        if (next) {
          setFile(null);
          setRound((value) => value + 1);
        }
      } else {
        const next = await act({ action: kind, text });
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
      <h2>
        {again
          ? "改好了？再交一次"
          : redoing
            ? "合上解答，自己再做一遍"
            : "在纸上做完了？"}
      </h2>
      {redoing && (
        <p className="muted small">
          做完交给教练看。看过解答以后做对的，过几天换个样子再练一遍才算数。
        </p>
      )}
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
        <MathTextarea
          rows={6}
          value={text}
          placeholder={answerHint(view.session.subject)}
          onChange={setText}
        />
      )}
      {error && <p className="banner danger">{error}</p>}
      <div className="row">
        <button
          type="button"
          className="button primary"
          disabled={sending || acting || !ready}
          onClick={(event) => void send("submit", event)}
        >
          {again
            ? "再交一次"
            : blank
              ? "不会，空着交"
              : redoing
                ? "交给教练看"
                : "交给教练"}
        </button>
        {canDraft && (
          <button
            type="button"
            className="button"
            disabled={sending || acting || !ready}
            onClick={(event) => void send("draft", event)}
          >
            先给教练看看
          </button>
        )}
      </div>
      {canDraft && (
        <p className="muted small">
          做到一半想听听意见，或者有想问的：点“先给教练看看”。不算交作业，教练只看你写了的。
        </p>
      )}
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
            <MathTextarea rows={5} value={stem} onChange={setStem} />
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
          <MathTextarea rows={6} value={lines} onChange={setLines} />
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
      <MathTextarea
        rows={4}
        value={typed}
        placeholder={`题目原文。${typingHint(view.session.subject)}`}
        onChange={setTyped}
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
        <Link className="button ghost" to="/tutor/new">
          不问了，回到解题辅导
        </Link>
      </div>
    </section>
  );
}
