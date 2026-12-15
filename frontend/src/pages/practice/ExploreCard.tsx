// 作者: Niles Yang，商用必究
import RichText from "../../components/RichText";
import type { SessionHead } from "../../types";

/** 课外探索里题目卡的位置：他问了什么、和哪些知识点有关、可以看的材料。只在聊着的时候显示。 */
export default function ExploreCard({
  session,
  onOpen,
}: {
  session: SessionHead;
  /** 点开一条材料：后端记一笔。 */
  onOpen: (index: number) => void;
}) {
  const info = session.explore;
  if (!info) return null;

  return (
    <>
      <section className="card">
        <h2>你想弄明白的</h2>
        <p className="explore-question">
          <RichText text={info.question} />
        </p>
        {info.kp_names.length > 0 && (
          <p className="muted small">
            和这些知识点有关：{info.kp_names.join("、")}
          </p>
        )}
        <p className="muted small">
          探索不算练习：档位和掌握度都不会变，只记下你对什么着迷。
        </p>
      </section>

      {/* 没有对得上的材料就直说，不硬塞一篇沾边的。 */}
      {info.picks.length > 0 ? (
        <section className="card">
          <h2>可以看看的材料</h2>
          <p className="muted small">
            都是家长同意的网站上的。看不懂没关系，回来接着问。
          </p>
          <ul className="picks">
            {info.picks.map((pick, index) => (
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
                  className="button"
                  href={pick.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() => onOpen(index)}
                >
                  {pick.opened ? "再去看" : "去看"}
                </a>
              </li>
            ))}
          </ul>
        </section>
      ) : (
        <section className="card">
          <h2>可以看看的材料</h2>
          <p className="muted small">
            拓展库里暂时没有讲这个的材料。有想不明白的，接着问就好。
          </p>
        </section>
      )}
    </>
  );
}
