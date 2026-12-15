// 作者: Niles Yang，商用必究
import { useEffect, useState, type FormEvent } from "react";
import { api, describeError } from "../api";
import { useBoot } from "../boot";
import { moment } from "../labels";
import { useStudent } from "../student";
import type { ExtensionItem, ExtensionSite } from "../types";

const KINDS: [string, string][] = [
  ["article", "文章"],
  ["video", "视频"],
  ["simulation", "小仿真"],
];

const FILTERS: [string, string][] = [
  ["", "全部"],
  ["candidate", "等你抽检"],
  ["approved", "已通过"],
  ["retired", "已下架"],
];

const BADGE: Record<string, string> = {
  candidate: "warn",
  approved: "ok",
  retired: "muted",
};

type Fields = {
  title: string;
  url: string;
  /** 哪一科的材料。写摘要、挂知识点时只看这一科。 */
  subject: string;
  kind: string;
  license_tag: string;
  kp_ids: string[];
  summary: string;
  text: string;
};

const EMPTY: Fields = {
  title: "",
  url: "",
  subject: "",
  kind: "article",
  license_tag: "",
  kp_ids: [],
  summary: "",
  text: "",
};

/** 家长的拓展库：哪些网站可以看，库里有哪些材料，哪条抽检过了。 */
export default function LibraryPage() {
  const boot = useBoot();
  // 新登记的材料先算左侧栏正看着的那一科的，家长在表单里还能改。
  const { subject, ready } = useStudent();
  const [sites, setSites] = useState<ExtensionSite[]>([]);
  const [items, setItems] = useState<ExtensionItem[]>([]);
  // 每一科能挂的知识点。
  const [pointsOf, setPointsOf] = useState<
    Record<string, { id: string; name: string }[]>
  >({});
  const [filter, setFilter] = useState("");
  const [host, setHost] = useState("");
  const [siteName, setSiteName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<number | null>(null); // 正在写摘要的那条
  const [editing, setEditing] = useState<number | null>(null);
  // 每登记成功一次加一：登记表单换一个新的，字段清空。
  const [formKey, setFormKey] = useState(0);

  // 读白名单和库里的材料。做过一件事以后重新读一遍。
  async function load() {
    const [nextSites, nextItems] = await Promise.all([
      api.extensions.sites(),
      api.extensions.items(),
    ]);
    setSites(nextSites);
    setItems(nextItems);
  }

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.extensions.sites(), api.extensions.items()])
      .then(([nextSites, nextItems]) => {
        if (cancelled) return;
        setSites(nextSites);
        setItems(nextItems);
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // 知识点清单取不到也能登记，只是不能手挑知识点。每一科各取一份。
  const subjectIds = boot?.subjects.map((subject) => subject.id).join(",");
  useEffect(() => {
    if (!boot) return;
    Promise.all(
      boot.subjects.map((subject) => api.kb.tree(subject.id).catch(() => [])),
    ).then((trees) =>
      setPointsOf(
        Object.fromEntries(
          boot.subjects.map((subject, at) => [
            subject.id,
            trees[at].flatMap((grade) =>
              grade.chapters.flatMap((chapter) => chapter.points),
            ),
          ]),
        ),
      ),
    );
    // subjectIds 是各科编号拼起来的一句话：换了装的学科才重取。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subjectIds]);

  // 每个站点下登记了几条：移出白名单之前心里有数。
  const counts: Record<string, number> = {};
  for (const item of items) counts[item.host] = (counts[item.host] ?? 0) + 1;

  const subjects = (boot?.subjects ?? []).map(({ id, name }) => ({ id, name }));

  // 出错的时候把上一件事的“做好了”收起来，别一红一绿两条一起挂着。
  function fail(reason: unknown) {
    setNotice("");
    setError(describeError(reason));
  }

  async function run(work: () => Promise<unknown>, done: string) {
    setError(null);
    try {
      await work();
      await load();
      setNotice(done);
    } catch (reason) {
      fail(reason);
    }
  }

  async function addSite(event: FormEvent) {
    event.preventDefault();
    const wanted = host.trim();
    if (wanted === "") return;
    await run(async () => {
      await api.extensions.addSite({ host: wanted, name: siteName.trim() });
      setHost("");
      setSiteName("");
    }, `“${wanted}”加上了。`);
  }

  function removeSite(site: ExtensionSite) {
    const count = counts[site.host] ?? 0;
    const question =
      count > 0
        ? `不再允许“${site.host}”？库里有 ${count} 条材料在这个站点上，以后不会推荐给孩子。`
        : `不再允许“${site.host}”？`;
    if (!window.confirm(question)) return;
    void run(
      () => api.extensions.removeSite(site.id),
      `“${site.host}”不再允许了。`,
    );
  }

  async function digest(item: ExtensionItem) {
    setBusy(item.id);
    setError(null);
    try {
      const next = await api.extensions.digest(item.id);
      await load();
      setNotice(
        next.kp_ids.length > 0 || next.summary
          ? `“${next.title}”的摘要和知识点写好了。看一眼，没问题就点“通过”。`
          : `“${next.title}”没写出摘要，可以自己在“改”里写一句。`,
      );
    } catch (reason) {
      setNotice("");
      setError(
        `${describeError(reason)} 可以打开那个网页，把正文复制进来，点“改”贴进去，再点“写摘要”。`,
      );
    } finally {
      setBusy(null);
    }
  }

  function retire(item: ExtensionItem) {
    const answer = window.prompt(`为什么下架“${item.title}”？（可以不写）`);
    if (answer === null) return;
    void run(
      () => api.extensions.retire(item.id, answer.trim()),
      `“${item.title}”下架了，不会再推荐。`,
    );
  }

  const shown = items.filter((item) => filter === "" || item.status === filter);

  return (
    <>
      <h1 className="page-title">拓展库</h1>
      <p className="muted">
        孩子课外探索的时候，教练从这里给他挑可以看的材料。只有你允许的网站才能登记；
        登记以后要你抽检通过，才会推荐给孩子。
      </p>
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
      {notice && (
        <p className="banner ok">
          {notice}
          <button
            type="button"
            className="button ghost"
            onClick={() => setNotice("")}
          >
            知道了
          </button>
        </p>
      )}

      <div className="grid-2">
        <section className="card">
          <h2>允许的网站</h2>
          <p className="muted small">
            写域名，比如
            zh.wikipedia.org。只有这些域名下的页面才能登记、才能给孩子看。
          </p>
          {sites.length === 0 && (
            <p className="muted small">还没有允许任何网站。</p>
          )}
          <ul className="history">
            {sites.map((site) => (
              <li key={site.id}>
                <div className="row between wrap library-site">
                  <div>
                    <strong>{site.host}</strong>
                    {site.name && <span className="muted"> {site.name}</span>}
                    <p className="muted small">
                      {moment(site.allowed_at)}允许
                      {counts[site.host]
                        ? ` · 库里有 ${counts[site.host]} 条`
                        : ""}
                    </p>
                  </div>
                  <button
                    type="button"
                    className="button ghost"
                    onClick={() => removeSite(site)}
                  >
                    不再允许
                  </button>
                </div>
              </li>
            ))}
          </ul>
          <form className="row wrap" onSubmit={(event) => void addSite(event)}>
            <label className="field inline grow">
              <span>域名</span>
              <input
                value={host}
                placeholder="zh.wikipedia.org"
                onChange={(event) => setHost(event.target.value)}
              />
            </label>
            <label className="field inline">
              <span>叫什么</span>
              <input
                value={siteName}
                placeholder="维基百科（可以不写）"
                onChange={(event) => setSiteName(event.target.value)}
              />
            </label>
            <button
              type="submit"
              className="button primary"
              disabled={host.trim() === ""}
            >
              允许这个网站
            </button>
          </form>
        </section>

        <section className="card">
          <h2>登记一条材料</h2>
          <p className="muted small">
            一篇文章、一个视频、一个小仿真。登记了先不算数，写好摘要、你抽检通过了才会推荐。
          </p>
          {sites.length === 0 ? (
            <p className="muted small">
              先在左边允许一个网站，再登记它的页面。
            </p>
          ) : boot === null || !ready ? (
            // 学科清单和档案还没读出来时先不出表单：下拉框里还没有学科可选，也还不知道左侧栏
            // 看的是哪一科。表单里记下的学科只在出来的那一刻定一次，早了会定错。
            <p className="muted small">正在读取……</p>
          ) : (
            <ItemForm
              // 登记成功以后换一个新的表单：字段清空，不会手滑再登记一遍。
              key={formKey}
              initial={{ ...EMPTY, subject }}
              subjects={subjects}
              pointsOf={pointsOf}
              submitting="登记中……"
              submitLabel="登记"
              onSave={async (fields) => {
                await api.extensions.register({
                  title: fields.title,
                  url: fields.url,
                  subject: fields.subject,
                  kind: fields.kind,
                  license_tag: fields.license_tag,
                  kp_ids: fields.kp_ids,
                  summary: fields.summary,
                  text: fields.text,
                });
              }}
              onDone={() => {
                setFormKey((key) => key + 1);
                setNotice(
                  "登记好了。点“写摘要”，推荐员会抓正文、写一句中文摘要、挂上知识点。",
                );
                // 刚登记的那条要出现在下面的清单里。
                load().catch((reason) => setError(describeError(reason)));
              }}
              onError={setError}
            />
          )}
        </section>
      </div>

      <section className="card">
        <div className="row between wrap">
          <h2>库里的材料</h2>
          <div className="segmented">
            {FILTERS.map(([key, label]) => (
              <button
                key={key}
                type="button"
                className={filter === key ? "selected" : ""}
                onClick={() => setFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        {items.length === 0 ? (
          <p className="muted">
            库里还没有材料。登记一条，点“写摘要”，看过没问题再点“通过”。
          </p>
        ) : (
          <ul className="library">
            {shown.map((item) => (
              <li key={item.id} className="library-item">
                <div className="row between wrap">
                  <div>
                    <strong>{item.title}</strong>{" "}
                    <span className={`badge ${BADGE[item.status] ?? "muted"}`}>
                      {item.status_word}
                    </span>
                    {item.subject_name && (
                      <span className="badge">{item.subject_name}</span>
                    )}
                    {!item.allowed && (
                      <span className="badge danger">站点不在白名单里</span>
                    )}
                    <p className="muted small">
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {item.host}
                      </a>{" "}
                      · {item.kind_word} · 授权：
                      {item.license_tag || "没登记"}
                      {item.times_opened > 0 &&
                        ` · 孩子点开过 ${item.times_opened} 次`}
                      {item.checked_at && ` · ${moment(item.checked_at)}抽检`}
                    </p>
                  </div>
                  <div className="row wrap">
                    <button
                      type="button"
                      className="button"
                      disabled={busy !== null}
                      onClick={() => void digest(item)}
                    >
                      {busy === item.id ? "正在写……" : "写摘要"}
                    </button>
                    <button
                      type="button"
                      className="button ghost"
                      disabled={busy !== null}
                      onClick={() =>
                        setEditing(editing === item.id ? null : item.id)
                      }
                    >
                      改
                    </button>
                    {item.status === "candidate" && (
                      <button
                        type="button"
                        className="button primary"
                        disabled={!item.allowed || busy !== null}
                        title={item.allowed ? "" : "先把这个站点加回白名单"}
                        onClick={() =>
                          void run(
                            () => api.extensions.approve(item.id),
                            `“${item.title}”通过了，以后可以推荐。`,
                          )
                        }
                      >
                        通过
                      </button>
                    )}
                    {item.status !== "retired" && (
                      <button
                        type="button"
                        className="button ghost"
                        disabled={busy !== null}
                        onClick={() => retire(item)}
                      >
                        下架
                      </button>
                    )}
                  </div>
                </div>
                {item.kp_names.length > 0 && (
                  <p className="muted small">
                    知识点：{item.kp_names.join("、")}
                  </p>
                )}
                <p>{item.summary || "还没写摘要。"}</p>
                {item.note && <p className="muted small">备注：{item.note}</p>}
                {item.text_length === 0 && (
                  <p className="muted small">
                    库里还没有正文。点“写摘要”会去那个网页上抓；抓不到（有的网站不让程序读），就打开网页把字复制下来，点“改”贴进去。
                  </p>
                )}
                {editing === item.id && (
                  <ItemForm
                    initial={{
                      title: item.title,
                      url: item.url,
                      subject: item.subject,
                      kind: item.kind,
                      license_tag: item.license_tag,
                      kp_ids: item.kp_ids,
                      summary: item.summary,
                      text: "",
                    }}
                    subjects={subjects}
                    pointsOf={pointsOf}
                    locked
                    submitting="保存中……"
                    submitLabel="保存"
                    onSave={async (fields) => {
                      await api.extensions.edit(item.id, {
                        title: fields.title,
                        subject: fields.subject,
                        kind: fields.kind,
                        license_tag: fields.license_tag,
                        summary: fields.summary,
                        ...(fields.text.trim() ? { text: fields.text } : {}),
                      });
                    }}
                    onDone={() => {
                      setEditing(null);
                      setNotice("改好了。");
                      void load().catch(fail);
                    }}
                    onError={setError}
                  />
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

/** 登记和改一条材料用的同一张表。改的时候链接锁着：要换链接就重新登记。 */
function ItemForm({
  initial,
  subjects,
  pointsOf,
  locked = false,
  submitting,
  submitLabel,
  onSave,
  onDone,
  onError,
}: {
  initial: Fields;
  /** 能选的学科。 */
  subjects: { id: string; name: string }[];
  /** 每一科能挂的知识点。 */
  pointsOf: Record<string, { id: string; name: string }[]>;
  /** 改的时候不给改链接。 */
  locked?: boolean;
  submitting: string;
  submitLabel: string;
  onSave: (fields: Fields) => Promise<void>;
  onDone: () => void;
  onError: (message: string) => void;
}) {
  const [fields, setFields] = useState<Fields>({
    ...initial,
    subject: initial.subject || subjects[0]?.id || "math",
  });
  // 能挂的知识点只有选中的那一科的。
  const allPoints = Object.values(pointsOf).flat();
  const points = pointsOf[fields.subject] ?? [];
  const [kpText, setKpText] = useState(
    allPoints
      .filter((point) => initial.kp_ids.includes(point.id))
      .map((point) => `${point.id} ${point.name}`)
      .join("；"),
  );
  const [sending, setSending] = useState(false);
  const set = <K extends keyof Fields>(key: K, value: Fields[K]) =>
    setFields((previous) => ({ ...previous, [key]: value }));

  // 知识点写成“编号 名字”，用分号或逗号隔开；只认清单里有的编号。
  function kpIds(text: string): string[] {
    const wanted = new Set(
      text
        .split(/[；;，,\n]/)
        .map((part) => part.trim().split(/\s+/)[0])
        .filter(Boolean),
    );
    return points
      .filter((point) => wanted.has(point.id))
      .map((point) => point.id);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    try {
      await onSave(fields);
      onDone();
    } catch (reason) {
      onError(describeError(reason));
    } finally {
      setSending(false);
    }
  }

  return (
    <form className="stack compact" onSubmit={(event) => void submit(event)}>
      <label className="field">
        <span>链接</span>
        <input
          value={fields.url}
          placeholder="https://……"
          disabled={locked}
          readOnly={locked}
          onChange={(event) => set("url", event.target.value)}
        />
      </label>
      <label className="field">
        <span>标题</span>
        <input
          value={fields.title}
          onChange={(event) => set("title", event.target.value)}
        />
      </label>
      <label className="field">
        <span>哪一科的材料</span>
        <select
          value={fields.subject}
          onChange={(event) => {
            // 换了学科，原来挂的知识点多半是别的学科的：清掉重挑。
            set("subject", event.target.value);
            setKpText("");
            set("kp_ids", []);
          }}
        >
          {subjects.map((subject) => (
            <option key={subject.id} value={subject.id}>
              {subject.name}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>类型</span>
        <select
          value={fields.kind}
          onChange={(event) => set("kind", event.target.value)}
        >
          {KINDS.map(([id, word]) => (
            <option key={id} value={id}>
              {word}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>授权说明</span>
        <input
          value={fields.license_tag}
          placeholder="比如 CC BY-NC、自己写的"
          onChange={(event) => set("license_tag", event.target.value)}
        />
      </label>
      {locked ? (
        // 知识点是推荐员挂的，这里只看；写摘要的时候会重新挂。
        <p className="muted small">
          知识点：
          {initial.kp_ids
            .map((id) => allPoints.find((point) => point.id === id)?.name ?? id)
            .join("、") || "还没挂，点“写摘要”会挂上"}
        </p>
      ) : (
        <label className="field">
          <span>知识点（可以不写）</span>
          <input
            value={kpText}
            list="library-kps"
            placeholder="写摘要时会自动挂；想自己定就从清单里选"
            onChange={(event) => {
              setKpText(event.target.value);
              set("kp_ids", kpIds(event.target.value));
            }}
          />
        </label>
      )}
      {!locked && (
        <datalist id="library-kps">
          {points.map((point) => (
            <option key={point.id} value={`${point.id} ${point.name}`} />
          ))}
        </datalist>
      )}
      <label className="field">
        <span>一句摘要（可以不写，写了推荐员就不动它）</span>
        <textarea
          rows={2}
          maxLength={600}
          value={fields.summary}
          onChange={(event) => set("summary", event.target.value)}
        />
      </label>
      <label className="field">
        <span>正文（那个网站不让程序抓的时候，把网页上的字贴在这里）</span>
        <textarea
          rows={4}
          maxLength={20000}
          value={fields.text}
          placeholder="可以留空。留空的话，写摘要时自己去抓。"
          onChange={(event) => set("text", event.target.value)}
        />
      </label>
      <div className="row">
        <button
          type="submit"
          className="button primary"
          disabled={
            sending || fields.title.trim() === "" || fields.url.trim() === ""
          }
        >
          {sending ? submitting : submitLabel}
        </button>
      </div>
    </form>
  );
}
