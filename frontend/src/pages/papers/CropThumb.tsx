// 作者: Niles Yang，商用必究
import { useRef, useState } from "react";
import { useWidth } from "./geometry";

const MAX_HEIGHT = 460;
// 缩略图最矮这么多像素：一行字的题也要看得清。
const MIN_HEIGHT = 84;

/** 从一页上裁出来的一块：这道题连同学生的作答。只按题目框显示那一块，不另外请求图片。 */
export default function CropThumb({
  url,
  box,
  label,
  maxHeight = MAX_HEIGHT,
}: {
  url: string;
  box: number[] | null;
  label?: string;
  maxHeight?: number;
}) {
  const element = useRef<HTMLDivElement>(null);
  const width = useWidth(element);
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);

  if (!box || box.length < 4) {
    return (
      <div ref={element} className="thumb empty">
        这道题还没有框。在左边的图上给它拖一个。
      </div>
    );
  }

  const [x0, y0, x1, y1] = box;
  const spanX = Math.max(30, x1 - x0);
  // 显示的范围就是框（千分比）。框太薄时（一行字的题）上下各多露出一点，
  // 手写的作答和老师的记号才看得清；多露出来的上下对称，不会只带出下一道题。
  let top = y0;
  let bottom = Math.max(y0 + 12, y1);
  // 页面上每一千分之一有多少像素：横向按宽度铺满，纵向乘上页面的高宽比（图是等比缩放的）。
  // 框太高、缩略图放不下时把整道题缩小放进去，不只露一段：
  // 孩子的最后一步和老师的记号常在最底下。
  const ratio = natural ? natural.h / natural.w : 0;
  let across = width > 0 && ratio > 0 ? width / spanX : 0;
  let down = across * ratio;
  if (down > 0 && (bottom - top) * down < MIN_HEIGHT) {
    const need = MIN_HEIGHT / down;
    top = Math.max(0, top - (need - (bottom - top)) / 2);
    bottom = Math.min(1000, top + need);
    top = Math.max(0, bottom - need);
  } else if (down > 0 && (bottom - top) * down > maxHeight) {
    down = maxHeight / (bottom - top);
    across = down / ratio;
  }
  const shown = down > 0 ? (bottom - top) * down : 120;

  return (
    <div ref={element} className="thumb" style={{ height: shown }}>
      {down > 0 && (
        <img
          src={url}
          alt={label ?? "卷面上的这道题"}
          style={{
            width: across * 1000,
            left: (width - spanX * across) / 2 - x0 * across,
            top: -top * down,
          }}
        />
      )}
      {!natural && (
        <img
          src={url}
          alt=""
          hidden
          onLoad={(event) =>
            setNatural({
              w: event.currentTarget.naturalWidth,
              h: event.currentTarget.naturalHeight,
            })
          }
        />
      )}
    </div>
  );
}
