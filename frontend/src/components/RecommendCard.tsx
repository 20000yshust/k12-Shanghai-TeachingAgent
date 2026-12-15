// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, describeError } from "../api";
import { day } from "../labels";
import type { WeeklyRecommendation } from "../types";

/** 这一周的课外推荐：推荐员从家长的拓展库里挑的，最多三条。一周只挑一次。 */
export default function RecommendCard({ studentId }: { studentId: number }) {
  const [row, setRow] = useState<WeeklyRecommendation | null>(null);
  const [empty, setEmpty] = useState(false);
  const [tries, setTries] = useState(0);
  const [gone, setGone] = useState(false);
  const [error, setError] = useState("");

  // 第一次来往往还在挑：稍后再读一次，读到为止（最多等十几秒）。
  useEffect(() => {
    let cancelled = false;
    api.recommendations
      .of(studentId)
      .then((found) => {
        if (cancelled) return;
        setRow(found.current);
        setEmpty(found.empty_library);
        if (!found.current && !found.empty_library && tries < 10) {
          window.setTimeout(() => setTries(tries + 1), 1500);
        }
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, tries]);

  async function dismiss() {
    if (!row) return;
    try {
      await api.recommendations.dismiss(row.id);
      setGone(true);
    } catch (reason) {
      setError(describeError(reason));
    }
  }

  /** 点开一条：后端记一笔，卡片跟着改成“看过了”。链接是卡片上带的那一个，后端只给白名单里的。 */
  async function opened(index: number) {
    if (!row) return;
    try {
      await api.recommendations.open(row.id, index);
      setRow((await api.recommendations.of(studentId)).current);
    } catch {
      // 记不上就不记，材料照样看。
    }
  }

  if (gone) return null;
  if (!row && !empty) {
    if (tries === 0) return null;
    return (
      <section className="card">
        <h2>这周的课外推荐</h2>
        <p className="muted small">推荐员正在拓展库里挑……</p>
        {error && <p className="banner danger">{error}</p>}
      </section>
    );
  }

  // 全都点开过的，说一句“都看过了”；一条都没有的，说库里为什么挑不出来。
  const seen =
    row !== null &&
    row.items.length > 0 &&
    row.items.every((pick) => pick.opened);
  return (
    <section className="card">
      <div className="row between wrap">
        <h2>这周的课外推荐</h2>
        <span className="muted small">
          {day(row?.week_start ?? "")}这一周
          {row?.status === "dismissed" && " · 不感兴趣"}
        </span>
      </div>
      {empty && (
        <p className="muted small">
          拓展库里暂时没有和你学过的、感兴趣的对得上的材料。可以让家长在
          <Link to="/library">拓展库</Link>里加一些。
        </p>
      )}
      {!empty && row && row.items.length === 0 && (
        <p className="muted small">{row.feedback}</p>
      )}
      {row && row.items.length > 0 && (
        <>
          <ul className="picks">
            {row.items.map((pick, index) => (
              <li key={pick.id} className="pick">
                <div>
                  <strong>{pick.title}</strong>
                  <p className="muted small">{pick.reason}</p>
                  {pick.license_tag && (
                    <p className="muted small">授权：{pick.license_tag}</p>
                  )}
                </div>
                {/* 真链接：点了就在新标签页里打开，不会被浏览器当成弹窗拦下。 */}
                <a
                  className={pick.opened ? "button ghost" : "button primary"}
                  href={pick.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => void opened(index)}
                >
                  {pick.opened ? "再去看" : "点开看"}
                </a>
              </li>
            ))}
          </ul>
          <p className="muted small">
            {seen
              ? "这一周的都看过了。"
              : "都在家长同意的网站上。看完有新问题，可以去"}
            {!seen && <Link to="/coach?tab=explore">课外探索</Link>}
            {!seen && "接着问。"}
          </p>
          {!seen && (
            <div className="row">
              <button
                type="button"
                className="button ghost"
                onClick={() => void dismiss()}
              >
                这周不感兴趣
              </button>
            </div>
          )}
        </>
      )}
      {error && <p className="banner danger">{error}</p>}
    </section>
  );
}
