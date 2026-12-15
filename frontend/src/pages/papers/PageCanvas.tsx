// 作者: Niles Yang，商用必究
import { useEffect, useRef, useState, type PointerEvent } from "react";
import type { DraftItem, PageColumn } from "../../types";
import { boxOn, columnAt, drawBox, moveBox, tidyBox } from "./geometry";

type Drag =
  | { key: string; mode: "top" | "bottom"; y: number; box: number[] }
  | { key: string; mode: "move"; y: number; box: number[] }
  | { key: string; mode: "draw"; point: { x: number; y: number } };

const SCALES = [
  { value: 1, label: "适应宽度" },
  { value: 1.6, label: "1.6 倍" },
  { value: 2.2, label: "2.2 倍" },
];

/** 一页试卷的图，上面画着每道题的框。
 *
 * 选中的那道题可以调：拖上沿、下沿（松手时吸到最近的行间空白），拖题号整个上下挪，
 * 或者在图上重新拖出一个框。
 */
export default function PageCanvas({
  url,
  page,
  pages,
  columns,
  items,
  activeKey,
  onSelect,
  onPage,
  onBox,
}: {
  url: string;
  page: number;
  pages: number[];
  columns: PageColumn[] | null;
  items: Pick<DraftItem, "key" | "number" | "boxes">[];
  activeKey: string | null;
  onSelect: (key: string) => void;
  onPage: (page: number) => void;
  onBox: (key: string, box: number[]) => void;
}) {
  const element = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [preview, setPreview] = useState<number[] | null>(null);
  const [scale, setScale] = useState(1);
  const [showGuides, setShowGuides] = useState(false);

  function point(event: PointerEvent) {
    const rect = element.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return {
      x: ((event.clientX - rect.left) / rect.width) * 1000,
      y: ((event.clientY - rect.top) / rect.height) * 1000,
    };
  }

  function begin(event: PointerEvent, next: Drag) {
    event.stopPropagation();
    event.preventDefault();
    element.current?.setPointerCapture(event.pointerId);
    setDrag(next);
    onSelect(next.key);
  }

  function edge(
    event: PointerEvent,
    item: Pick<DraftItem, "key" | "boxes">,
    mode: "top" | "bottom" | "move",
  ) {
    const box = boxOn(item, page);
    if (!box) return;
    begin(event, { key: item.key, mode, y: point(event).y, box });
  }

  // 按在图上没被别的框挡住的地方：给选中的那道题重新画框。
  function background(event: PointerEvent) {
    if (!activeKey) return;
    const where = point(event);
    begin(event, { key: activeKey, mode: "draw", point: where });
  }

  function move(event: PointerEvent) {
    if (!drag) return;
    const where = point(event);
    const column = columnAt(columns, where.x);
    if (drag.mode === "draw") {
      setPreview(drawBox(drag.point, where, column));
      return;
    }
    const delta = where.y - drag.y;
    const home = columnAt(columns, (drag.box[0] + drag.box[2]) / 2);
    if (drag.mode === "move") setPreview(moveBox(drag.box, delta, home));
    else if (drag.mode === "top")
      setPreview(
        tidyBox(
          [drag.box[0], drag.box[1] + delta, drag.box[2], drag.box[3]],
          home,
        ),
      );
    else
      setPreview(
        tidyBox(
          [drag.box[0], drag.box[1], drag.box[2], drag.box[3] + delta],
          home,
        ),
      );
  }

  function end() {
    if (drag && preview) onBox(drag.key, preview);
    setDrag(null);
    setPreview(null);
  }

  // 换了选中的题：图上滚到它的框。
  useEffect(() => {
    element.current
      ?.querySelector(".pbox.active")
      ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [activeKey, page]);

  function styleOf(box: number[]) {
    return {
      left: `${box[0] / 10}%`,
      top: `${box[1] / 10}%`,
      width: `${(box[2] - box[0]) / 10}%`,
      height: `${(box[3] - box[1]) / 10}%`,
    };
  }

  return (
    <div className="canvas-stack">
      <div className="row wrap canvas-tools">
        {pages.length > 1 && (
          <div className="segmented">
            {pages.map((number) => (
              <button
                key={number}
                type="button"
                className={number === page ? "selected" : ""}
                onClick={() => onPage(number)}
              >
                第 {number} 页
              </button>
            ))}
          </div>
        )}
        <div className="segmented">
          {SCALES.map((option) => (
            <button
              key={option.value}
              type="button"
              className={scale === option.value ? "selected" : ""}
              onClick={() => setScale(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={showGuides}
            onChange={(event) => setShowGuides(event.target.checked)}
          />
          显示行线
        </label>
        <span className="muted small">
          拖上下沿调框；在图上重新拖一个框也可以
        </span>
      </div>
      <div className="canvas-scroll">
        <div
          ref={element}
          className="canvas"
          style={{ width: `${scale * 100}%` }}
          onPointerDown={background}
          onPointerMove={move}
          onPointerUp={end}
          onPointerCancel={end}
        >
          {/* 这张图只是底图，点不到它，读屏软件也不必念。 */}
          <img src={url} alt="" draggable={false} />
          {showGuides &&
            columns?.map((column, index) =>
              column.gaps.map((gap) => (
                <span
                  key={`${index}-${gap}`}
                  className="guide-line"
                  style={{
                    left: `${column.x0 / 10}%`,
                    width: `${(column.x1 - column.x0) / 10}%`,
                    top: `${gap / 10}%`,
                  }}
                />
              )),
            )}
          {items.map((item) => {
            const box = boxOn(item, page);
            if (!box) return null;
            const active = item.key === activeKey;
            const shown = active && preview ? preview : box;
            return (
              <div
                key={item.key}
                className={active ? "pbox active" : "pbox"}
                style={styleOf(shown)}
                onPointerDown={(event) => {
                  // 没选中的框点一下就选中，不接着拖：免得一点就把它改了。
                  if (!active) {
                    event.stopPropagation();
                    onSelect(item.key);
                  }
                }}
              >
                {active ? (
                  <>
                    <span
                      className="pbox-grip"
                      title="拖动：整个框上下挪"
                      onPointerDown={(event) => edge(event, item, "move")}
                    >
                      {item.number || "？"}
                    </span>
                    <span
                      className="pbox-handle top"
                      title="拖动：调上沿"
                      onPointerDown={(event) => edge(event, item, "top")}
                    />
                    <span
                      className="pbox-handle bottom"
                      title="拖动：调下沿"
                      onPointerDown={(event) => edge(event, item, "bottom")}
                    />
                  </>
                ) : (
                  <span className="pbox-label">{item.number || "？"}</span>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
