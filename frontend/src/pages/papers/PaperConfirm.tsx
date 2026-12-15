// 作者: Niles Yang，商用必究
import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { useBoot } from "../../boot";
import type { EditableItem, KpGrade, PageColumn, PaperView } from "../../types";
import { boxOn, nudge as nudgeBox, withBox } from "./geometry";
import ItemEditor, { type KpOption } from "./ItemEditor";
import PageCanvas from "./PageCanvas";

/** 左边是卷面，右边是系统读出来的每一道题。家长对着看，改好再入库。 */
export default function PaperConfirm({
  view,
  acting,
  run,
}: {
  view: PaperView;
  acting: boolean;
  run: (work: () => Promise<PaperView>) => Promise<PaperView | null>;
}) {
  const paper = view.paper;
  const boot = useBoot();
  const [items, setItems] = useState<EditableItem[]>(
    () =>
      // 稿子里的每道题都带着全部字段；万一缺了（旧版本的稿子），按空值补上再编辑。
      view.draft?.items.map((item) => ({
        ...item,
        stem: item.stem ?? "",
        options: item.options ?? [],
        solution_steps: item.solution_steps ?? [],
        final_answer: item.final_answer ?? "",
        key_idea: item.key_idea ?? "",
      })) ?? [],
  );
  const [active, setActive] = useState(0);
  const [pinned, setPinned] = useState<number | null>(null);
  const [fields, setFields] = useState({
    title: paper.title,
    exam_date: paper.exam_date,
    total_score: paper.total_score ?? "",
    score: paper.score ?? "",
  });
  const [guides, setGuides] = useState<Record<number, PageColumn[]>>({});
  const [tree, setTree] = useState<KpGrade[]>([]);

  const confirmation = view.confirmation;
  const at = Math.min(active, Math.max(0, items.length - 1));
  const current = items[at];
  // 左边显示哪一页：跟着选中的题；家长自己点过页码就看那一页。
  const page = pinned ?? current?.page ?? 1;
  const pageUrl =
    view.pages.find((entry) => entry.number === page)?.url ??
    view.pages[0]?.url ??
    "";
  const mustCheck = items.filter(
    (item) => item.must_check && !item.mark_checked,
  );
  // 加了一道题还没填题目：入库时它会被悄悄丢掉，所以填好之前不让交。
  const unfinished = items.filter(
    (item) => !item.stem.trim() && !item.student_answer.trim(),
  );
  const pending = new Set(
    [...mustCheck, ...unfinished].map((item) => item.key),
  );

  // 选中第几道题，左边跟着翻到它那一页。
  function select(index: number) {
    setActive(index);
    setPinned(null);
  }

  // 知识点只能挂这份卷子所属的那一科的。
  useEffect(() => {
    api.kb
      .tree(paper.subject)
      .then(setTree)
      .catch(() => {
        // 拿不到知识地图，知识点就只能去掉，不能加。
      });
  }, [paper.subject]);

  // 每一页上行与行之间的空白：拖框时照它吸附。拿不到就不吸附。
  useEffect(() => {
    for (const entry of view.pages) {
      api.papers
        .guides(paper.id, entry.number)
        .then((found) =>
          setGuides((state) => ({ ...state, [entry.number]: found.columns })),
        )
        .catch(() => setGuides((state) => ({ ...state, [entry.number]: [] })));
    }
  }, [paper.id, view.pages]);

  const kps = useMemo<KpOption[]>(() => {
    const options: KpOption[] = [];
    for (const grade of tree) {
      if (grade.grade > paper.grade) continue;
      for (const chapter of grade.chapters) {
        for (const point of chapter.points) {
          options.push({
            id: point.id,
            name: point.name,
            grade: grade.grade,
            gradeName: grade.name,
          });
        }
      }
    }
    // 本年级的排在前面，最可能是它考到的。
    return options.sort((a, b) => b.grade - a.grade);
  }, [tree, paper.grade]);

  const tiers =
    boot?.subjects.find((subject) => subject.id === paper.subject)
      ?.difficulty_tiers ?? [];

  function update(key: string, patch: Partial<EditableItem>) {
    setItems((state) =>
      state.map((item) => (item.key === key ? { ...item, ...patch } : item)),
    );
  }

  // 录入员漏了一道题：在当前这道后面补一道，题号顺着往后排。框由家长在左边的图上拖。
  function add() {
    const at = Math.min(active, items.length);
    const numbers = items
      .map((item) => Number(item.number))
      .filter((value) => Number.isInteger(value) && value > 0);
    const neighbour = items[Math.max(0, at - 1)];
    setItems((state) => {
      const fresh: EditableItem = {
        key: `new-${Date.now()}`,
        page,
        boxes: [],
        number: numbers.length ? String(Math.max(...numbers) + 1) : "",
        stem: "",
        options: [],
        kind: neighbour?.kind ?? "solve",
        figure_note: "",
        student_answer: "",
        teacher_mark: "",
        score_full: null,
        score_got: null,
        unclear: [],
        kp_ids: [],
        kp_names: [],
        tier: neighbour?.tier ?? 3,
        tier_name: neighbour?.tier_name ?? "",
        solution_steps: [],
        final_answer: "",
        key_idea: "",
        mark: "none",
        mark_source: "none",
        mark_word: "没判",
        must_check: false,
      };
      return [...state.slice(0, at), fresh, ...state.slice(at)];
    });
    setPinned(null);
    setActive(at);
  }

  function nudge(edge: "top" | "bottom", direction: 1 | -1) {
    if (!current) return;
    const box = boxOn(current, page);
    if (!box) return;
    const moved = nudgeBox(box, edge, direction, guides[page]?.[0] ?? null);
    if (moved !== box)
      update(current.key, { boxes: withBox(current, page, moved) });
  }

  async function submit() {
    if (!confirmation) return;
    await run(() =>
      api.confirmations.resolvePaper(confirmation.id, {
        status: "accepted",
        items,
        title: fields.title.trim(),
        exam_date: fields.exam_date.trim(),
        total_score:
          fields.total_score === "" ? null : Number(fields.total_score),
        score: fields.score === "" ? null : Number(fields.score),
      }),
    );
  }

  async function reject() {
    if (!confirmation) return;
    if (!window.confirm("读得不对就不入库。这份卷子会留着，可以从头重读一遍。"))
      return;
    await run(() =>
      api.confirmations.resolvePaper(confirmation.id, { status: "rejected" }),
    );
  }

  if (!current) {
    return (
      <section className="card confirm">
        <h2>一道题都没读出来</h2>
        <p className="muted">
          这份卷子读不出题目。可以重新读一遍，或者换清楚一点的照片。
        </p>
        <div className="row">
          <button
            type="button"
            className="button"
            onClick={reject}
            disabled={acting}
          >
            读错了，重来
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="card confirm paper-confirm">
      <div className="row between wrap">
        <div>
          <h2>对着卷面核对一遍</h2>
          <p className="muted">
            左边是卷面，右边是系统读出来的题。框不准的题，缩略图里就不是这道题：用“上沿、下沿”调到是为止。
          </p>
        </div>
        {mustCheck.length > 0 && (
          <span className="badge warn">
            还有 {mustCheck.length} 道老师批改过的题要你定对错
          </span>
        )}
      </div>

      {view.draft && view.draft.notes.length > 0 && (
        <ul className="notes">
          {view.draft.notes.map((note, index) => (
            <li key={index}>{note}</li>
          ))}
        </ul>
      )}

      <div className="row wrap paper-fields">
        <label className="field inline">
          <span>卷子叫什么</span>
          <input
            value={fields.title}
            maxLength={120}
            onChange={(event) =>
              setFields({ ...fields, title: event.target.value })
            }
          />
        </label>
        <label className="field inline">
          <span>哪天考的</span>
          <input
            type="date"
            value={fields.exam_date}
            onChange={(event) =>
              setFields({ ...fields, exam_date: event.target.value })
            }
          />
        </label>
        <label className="field inline">
          <span>满分</span>
          <input
            type="number"
            min={0}
            step={0.5}
            value={fields.total_score}
            placeholder="可不填"
            onChange={(event) =>
              setFields({ ...fields, total_score: event.target.value })
            }
          />
        </label>
        <label className="field inline">
          <span>得分</span>
          <input
            type="number"
            min={0}
            step={0.5}
            value={fields.score}
            placeholder="可不填"
            onChange={(event) =>
              setFields({ ...fields, score: event.target.value })
            }
          />
        </label>
      </div>

      <div className="item-chips">
        {items.map((item, index) => (
          <button
            key={item.key}
            type="button"
            className={
              index === at
                ? "chip selected"
                : pending.has(item.key)
                  ? "chip todo"
                  : "chip"
            }
            title={`第 ${item.page} 页`}
            onClick={() => select(index)}
          >
            {item.number || "？"}
          </button>
        ))}
        <button
          type="button"
          className="chip add"
          onClick={add}
          title="在选中的这道题后面补一道"
        >
          ＋ 加一道题
        </button>
      </div>

      <div className="paper-grid">
        <div className="paper-left">
          <PageCanvas
            key={page}
            url={pageUrl}
            page={page}
            pages={view.pages.map((entry) => entry.number)}
            onPage={setPinned}
            columns={guides[page] ?? null}
            items={items.filter((item) =>
              item.boxes.some(([number]) => number === page),
            )}
            activeKey={current.key}
            onSelect={(key) =>
              select(items.findIndex((item) => item.key === key))
            }
            onBox={(key, box) => {
              const item = items.find((entry) => entry.key === key);
              if (item) update(key, { boxes: withBox(item, page, box) });
            }}
          />
        </div>

        <ItemEditor
          key={current.key}
          item={current}
          index={at}
          total={items.length}
          pageUrl={pageUrl}
          box={boxOn(current, page)}
          kps={kps}
          tiers={tiers}
          update={(patch) => update(current.key, patch)}
          remove={() => {
            setItems((state) =>
              state.filter((item) => item.key !== current.key),
            );
          }}
          nudge={nudge}
          step={(direction) =>
            select(Math.min(items.length - 1, Math.max(0, at + direction)))
          }
        />
      </div>

      <div className="row between wrap paper-actions">
        <button
          type="button"
          className="button ghost danger-text"
          onClick={reject}
          disabled={acting}
        >
          读错了，重来
        </button>
        <div className="row">
          <span className="muted">
            共 {items.length} 道
            {mustCheck.length > 0 && `，还有 ${mustCheck.length} 道要你定对错`}
            {unfinished.length > 0 && `，还有 ${unfinished.length} 道没填题目`}
          </span>
          <button
            type="button"
            className="button primary"
            disabled={
              acting ||
              mustCheck.length > 0 ||
              unfinished.length > 0 ||
              items.length === 0
            }
            onClick={submit}
          >
            {acting ? "正在入库…" : "都核对过了，入库"}
          </button>
        </div>
      </div>
    </section>
  );
}
