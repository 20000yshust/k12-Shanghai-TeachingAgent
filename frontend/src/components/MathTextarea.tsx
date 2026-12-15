// 作者: Niles Yang，商用必究
import { useRef } from "react";
import RichText from "./RichText";

/** 要写公式的输入框：旁边摆着“排出来是这样”的预览，下面一排常用符号，点一下插到光标处。
 *
 * 公式也可以直接打：x^2、1/2、sqrt(2)、x²=4、<= 都认，不用学写法（见 plainMath）。
 * 预览跟着输入框走，写错了马上看得出来。
 */

// 一样符号怎么插。“|”是选中的字放的地方：没选中就空着，光标停在那儿。
const PADS: { label: string; tex: string }[] = [
  { label: "分数", tex: "\\frac{|}{}" },
  { label: "根号", tex: "\\sqrt{|}" },
  { label: "上标", tex: "^{|}" },
  { label: "下标", tex: "_{|}" },
  { label: "×", tex: "\\times " },
  { label: "÷", tex: "\\div " },
  { label: "±", tex: "\\pm " },
  { label: "≤", tex: "\\le " },
  { label: "≥", tex: "\\ge " },
  { label: "≠", tex: "\\ne " },
  { label: "≈", tex: "\\approx " },
  { label: "∠", tex: "\\angle " },
  { label: "°", tex: "^\\circ " },
  { label: "π", tex: "\\pi " },
  { label: "α", tex: "\\alpha " },
  { label: "β", tex: "\\beta " },
  { label: "θ", tex: "\\theta " },
  { label: "△", tex: "\\triangle " },
  { label: "∥", tex: "\\parallel " },
  { label: "⊥", tex: "\\perp " },
  { label: "∵", tex: "\\because " },
  { label: "∴", tex: "\\therefore " },
];

export default function MathTextarea({
  value,
  onChange,
  rows = 5,
  placeholder = "",
}: {
  value: string;
  onChange: (text: string) => void;
  rows?: number;
  placeholder?: string;
}) {
  const box = useRef<HTMLTextAreaElement>(null);

  function pad(tex: string) {
    const area = box.current;
    if (area === null) return;
    const start = area.selectionStart;
    const end = area.selectionEnd;
    const [head, tail] = tex.split("|");
    const chosen = value.slice(start, end);
    const piece = (head ?? "") + chosen + (tail ?? "");
    // 这一行的光标前面有单数个 $：已经在公式里面，不用再加记号。
    const line = value.slice(value.lastIndexOf("\n", start - 1) + 1, start);
    const inside = (line.match(/\$/g) ?? []).length % 2 === 1;
    const text = inside ? piece : ` $${piece}$ `;
    const lead = (inside ? 0 : 2) + (head ?? "").length;
    onChange(value.slice(0, start) + text + value.slice(end));
    // 选中的字还选着，直接换成要填的数；没选中的，光标停在要填的地方。
    requestAnimationFrame(() => {
      area.focus();
      area.setSelectionRange(start + lead, start + lead + chosen.length);
    });
  }

  return (
    <div className="math-area">
      <textarea
        ref={box}
        rows={rows}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
      <div className="math-pads">
        {PADS.map((one) => (
          <button
            key={one.label}
            type="button"
            className="pad"
            title={one.tex.replace(/[{}|]/g, "")}
            onClick={() => pad(one.tex)}
          >
            {one.label}
          </button>
        ))}
      </div>
      {value.trim() !== "" && (
        <div className="math-preview">
          <span>排出来是这样：</span>
          <RichText text={value} />
        </div>
      )}
    </div>
  );
}
