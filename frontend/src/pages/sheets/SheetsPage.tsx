// 作者: Niles Yang，商用必究
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, describeError } from "../../api";
import { useBoot } from "../../boot";
import { moment, tierLabel } from "../../labels";
import { useStudent } from "../../student";
import type { QTypeOption, WeakPoint, WorksheetView } from "../../types";

// 打开页面先勾上几个薄弱点：最该先练的排在前面。
const DEFAULT_PICKED = 6;
const MODES: [string, string][] = [
  ["now", "孩子现在练到第几档，就出第几档"],
  ["up", "比现在练的高一档"],
  ["4", "固定出第 4 档"],
  ["5", "固定出第 5 档"],
  ["6", "固定出第 6 档"],
];
const STATUS: Record<string, [string, string]> = {
  drafting: ["正在出", "primary"],
  ready: ["出好了", "ok"],
  interrupted: ["出到一半停了", "warn"],
};

type Loaded = {
  key: string;
  weak: WeakPoint[];
  sheets: WorksheetView[];
  types: QTypeOption[];
  stage: string;
};

// 勾上的题型和各出几道。
type Picked = Record<string, number>;

// 刚打开页面默认勾上什么：围着知识点出的单题都勾上；阅读、作文这类整篇的先不勾，要练再勾。
function firstPick(types: QTypeOption[]): Picked {
  return Object.fromEntries(
    types.filter((item) => item.single).map((item) => [item.code, 1]),
  );
}

// 按卷面配一套：每种题型都勾上，出几道照卷面上的样子。
function paperPick(types: QTypeOption[]): Picked {
  return Object.fromEntries(types.map((item) => [item.code, item.count]));
}

function checked(kinds: Picked): Picked {
  return Object.fromEntries(
    Object.entries(kinds).filter(([, count]) => count >= 1),
  );
}

// 这张卷子一共出几道：单题是“每个知识点出几道”，整篇的是“这种题型出几篇”，组合题是另加的。
function totalOf(
  kinds: Picked,
  types: QTypeOption[],
  points: number,
  perKp: number,
  combos: number,
): number {
  let total = 0;
  let singles = 0;
  for (const item of types) {
    if (!kinds[item.code]) continue;
    if (item.single) singles += 1;
    else total += kinds[item.code];
  }
  return total + (singles && points ? points * perKp : 0) + combos;
}

export default function SheetsPage() {
  const { current, subject, subjectName } = useStudent();
  const boot = useBoot();
  const navigate = useNavigate();
  const tiers =
    boot?.subjects.find((item) => item.id === subject)?.difficulty_tiers ?? [];
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [kinds, setKinds] = useState<Picked>({});
  const [perKp, setPerKp] = useState(2);
  const [mode, setMode] = useState("up");
  const [combo, setCombo] = useState({ size: 0, count: 1 });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const studentId = current?.id ?? null;
  // 薄弱点、题型和出过的卷子是哪个孩子、哪一科的。换了人或者换了科，读齐了才算数。
  const key = `${studentId}:${subject}`;
  const shown = loaded !== null && loaded.key === key ? loaded : null;
  const weak = shown?.weak ?? [];
  const types = shown?.types ?? [];

  useEffect(() => {
    if (studentId === null) return;
    let cancelled = false;
    const asked = `${studentId}:${subject}`;
    Promise.all([
      api.worksheets.weak(studentId, subject),
      api.worksheets.list(studentId, subject),
      api.worksheets.types(studentId, subject),
    ])
      .then(([points, sheets, catalogue]) => {
        if (cancelled) return;
        setLoaded({
          key: asked,
          weak: points,
          sheets,
          types: catalogue.types,
          stage: catalogue.stage,
        });
        setPicked(points.slice(0, DEFAULT_PICKED).map((point) => point.kp_id));
        setKinds(firstPick(catalogue.types));
      })
      .catch((reason) => {
        if (!cancelled) setError(describeError(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [studentId, subject]);

  // 勾了的单题题型：有它们才围着知识点出题。
  const singles = types.filter((item) => item.single && kinds[item.code]);
  const groups = types.filter((item) => !item.single);
  // 组合题要把勾上的知识点几个几个串起来：勾的不够一组，就先不出。
  const combosReady = combo.size === 0 || picked.length >= combo.size;
  const combos = combo.size > 0 && combosReady ? combo.count : 0;
  const total = totalOf(kinds, types, picked.length, perKp, combos);
  const said = !combosReady
    ? `组合题每组要 ${combo.size} 个知识点，先多勾几个`
    : total > 0
      ? `一共出 ${total} 道。${
          combos > 0 ? `其中 ${combos} 道是组合题，出一道要一两分钟；` : ""
        }整张一起出，等的是最慢的那一道：单题一道十几秒到一两分钟，阅读、作文这类整篇的要几分钟；可以先离开，卷子留在这里。`
      : groups.length === 0
        ? "先勾上至少一个知识点"
        : singles.length > 0
          ? "单题围着知识点出：先勾上至少一个知识点，或者再勾一种整篇的题型"
          : "先勾上至少一种题型";

  async function start() {
    if (studentId === null || total === 0 || !combosReady) return;
    setBusy(true);
    setError("");
    try {
      const sheet = await api.worksheets.create({
        student_id: studentId,
        subject,
        kp_ids: picked,
        per_kp: perKp,
        tier_mode: mode,
        qtypes: checked(kinds),
        combo_size: combo.size,
        combo_count: combo.size > 0 ? combo.count : 0,
      });
      navigate(`/sheets/${sheet.id}`);
    } catch (reason) {
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  }

  function toggle(kpId: string) {
    setPicked((previous) =>
      previous.includes(kpId)
        ? previous.filter((id) => id !== kpId)
        : [...previous, kpId],
    );
  }

  function setCount(item: QTypeOption, count: number) {
    setKinds((previous) => ({ ...previous, [item.code]: count }));
  }

  function typeRow(item: QTypeOption) {
    const count = kinds[item.code] ?? 0;
    return (
      <li key={item.code}>
        <label>
          <input
            type="checkbox"
            checked={count > 0}
            onChange={() => setCount(item, count > 0 ? 0 : 1)}
          />
          <span className="sheet-type-name">{item.name}</span>
          <span className="muted small">{item.note}</span>
          {count > 0 && item.most > 1 && (
            <select
              className="sheet-count"
              aria-label={`${item.name}出几道`}
              value={count}
              onChange={(event) => setCount(item, Number(event.target.value))}
            >
              {Array.from({ length: item.most }, (_, at) => at + 1).map(
                (each) => (
                  <option key={each} value={each}>
                    {each} 道
                  </option>
                ),
              )}
            </select>
          )}
        </label>
      </li>
    );
  }

  return (
    <div className="sheets">
      <h1 className="page-title">家长出题</h1>
      <p className="muted">
        挑孩子还不稳、不会的知识点，照考试卷面上的题型出一张练习卷，打印出来或者导出成
        PDF 给他在纸上做。每道题都由出题员出、验题员独立核对，对上了才进卷子。
      </p>

      <section className="card">
        <h2>出一张练习卷</h2>
        {studentId === null ? (
          <p className="banner info">
            还没有档案。<Link to="/family">先给孩子建一个</Link>。
          </p>
        ) : shown === null ? (
          <p className="muted">正在找{subjectName(subject)}的薄弱点和题型…</p>
        ) : (
          <>
            <div className="row between wrap">
              <h3>针对哪些知识点</h3>
              <div className="row">
                <button
                  type="button"
                  className="link"
                  onClick={() => setPicked(weak.map((point) => point.kp_id))}
                >
                  全选
                </button>
                <button
                  type="button"
                  className="link"
                  onClick={() => setPicked([])}
                >
                  都不选
                </button>
              </div>
            </div>
            {weak.length === 0 ? (
              <p className="muted">
                {subjectName(subject)}暂时没有记录上的薄弱点。练过几次、或者
                <Link to="/papers">录一份做过的卷子</Link>之后，这里会列出来；
                现在也可以只按下面的题型出。
              </p>
            ) : (
              <ul className="sheet-picks">
                {weak.map((point) => (
                  <li key={point.kp_id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={picked.includes(point.kp_id)}
                        onChange={() => toggle(point.kp_id)}
                      />
                      <span className="sheet-pick-name">{point.name}</span>
                      <span className="badge warn">{point.status_word}</span>
                      <span className="muted small">
                        {point.reason}
                        {point.tier
                          ? ` · 现在${tierLabel(tiers, point.tier)}`
                          : ""}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}

            <div className="row between wrap">
              <h3>出哪些题型</h3>
              <div className="row">
                <button
                  type="button"
                  className="link"
                  onClick={() => setKinds(paperPick(types))}
                >
                  按{shown.stage}卷面配一套
                </button>
                <button
                  type="button"
                  className="link"
                  onClick={() => setKinds({})}
                >
                  都不选
                </button>
              </div>
            </div>
            <p className="muted small">
              照上海{shown.stage}
              卷面上有的题型定的，可以随意组合。单题围着上面勾的知识点出；
              阅读、完形、作文这类整篇的不绑某一个知识点，挑的知识点只管选材。
            </p>
            <ul className="sheet-types">
              {groups.length > 0 && (
                <li className="sheet-type-caption">围着知识点出的</li>
              )}
              {types.filter((item) => item.single).map(typeRow)}
              {groups.length > 0 && (
                <li className="sheet-type-caption">
                  整篇的（不绑某一个知识点）
                </li>
              )}
              {groups.map(typeRow)}
            </ul>

            {singles.length > 0 && picked.length > 0 && (
              <div className="field sheet-radios">
                <span>每个知识点出几道</span>
                {[1, 2, 3].map((count) => (
                  <label key={count} className="sheet-radio">
                    <input
                      type="radio"
                      name="per-kp"
                      checked={perKp === count}
                      onChange={() => setPerKp(count)}
                    />
                    {count} 道
                  </label>
                ))}
              </div>
            )}
            <div className="field sheet-radios">
              <span>组合题</span>
              {[0, 2, 3].map((size) => (
                <label key={size} className="sheet-radio">
                  <input
                    type="radio"
                    name="combo"
                    checked={combo.size === size}
                    onChange={() =>
                      setCombo((previous) => ({ ...previous, size }))
                    }
                  />
                  {size === 0 ? "不出" : `${size} 个知识点串一道`}
                </label>
              ))}
            </div>
            {combo.size > 0 && (
              <>
                <div className="field sheet-radios">
                  <span>组合题出几道</span>
                  {[1, 2, 3, 4, 5, 6].map((count) => (
                    <label key={count} className="sheet-radio">
                      <input
                        type="radio"
                        name="combo-count"
                        checked={combo.count === count}
                        onChange={() =>
                          setCombo((previous) => ({ ...previous, count }))
                        }
                      />
                      {count} 道
                    </label>
                  ))}
                </div>
                <p className="muted small">
                  组合题排在卷子最后：把勾上的知识点挨着串起来，一道比一道往后挪一个，
                  每个知识点都必须用上，验题员少认一个就不收。难度跟着这几个里排得最低的那一个走。
                  出一道要一两分钟，比单题贵。
                </p>
              </>
            )}
            <div className="field sheet-radios">
              <span>出多难</span>
              {MODES.map(([value, label]) => (
                <label key={value} className="sheet-radio">
                  <input
                    type="radio"
                    name="mode"
                    checked={mode === value}
                    onChange={() => setMode(value)}
                  />
                  {label}
                </label>
              ))}
            </div>

            <div className="row wrap sheet-start">
              <button
                type="button"
                className="button primary"
                disabled={busy || total === 0 || !combosReady}
                onClick={() => void start()}
              >
                开始出题
              </button>
              <span className="muted small">{said}</span>
            </div>
          </>
        )}
        {error && <p className="banner danger">{error}</p>}
      </section>

      <section className="card">
        <h2>出过的练习卷</h2>
        {shown === null || shown.sheets.length === 0 ? (
          <p className="muted">{shown ? "还没出过。" : ""}</p>
        ) : (
          <ul className="sheet-list">
            {shown.sheets.map((sheet) => (
              <li key={sheet.id}>
                <Link to={`/sheets/${sheet.id}`}>{sheet.title}</Link>
                <span className="muted small">
                  {moment(sheet.created_at)} · 出好了 {sheet.ok} / {sheet.total}{" "}
                  道
                </span>
                <span className={`badge ${STATUS[sheet.status][1]}`}>
                  {STATUS[sheet.status][0]}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
