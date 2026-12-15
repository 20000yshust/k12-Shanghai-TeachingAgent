// 作者: Niles Yang，商用必究
import { useMemo } from "react";
import { encode } from "./qrMatrix";

// 四边留的白边：识别的时候要的，标准写的是四格。
const QUIET = 4;

/** 一段文字（多半是网址）的二维码，画成 SVG：缩放不糊，也不用多下载一张图。放不下就什么都不画。 */
export default function QrCode({
  text,
  label,
  size = 196,
}: {
  text: string;
  label: string;
  size?: number;
}) {
  const code = useMemo(() => encode(text), [text]);
  if (!code) return null;
  const span = code.size + QUIET * 2;
  const squares: string[] = [];
  code.dark.forEach((row, down) =>
    row.forEach((dark, across) => {
      if (dark) squares.push(`M${across + QUIET} ${down + QUIET}h1v1h-1z`);
    }),
  );
  return (
    <svg
      className="qr-code"
      viewBox={`0 0 ${span} ${span}`}
      width={size}
      height={size}
      role="img"
      aria-label={label}
      shapeRendering="crispEdges"
    >
      <rect width={span} height={span} fill="#fff" />
      <path d={squares.join("")} fill="currentColor" />
    </svg>
  );
}
