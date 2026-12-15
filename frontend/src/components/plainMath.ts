// 作者: Niles Yang，商用必究
/** 直接打出来的算式（没有加 $ 记号的）：认出来，改成能排版的写法。
 *
 * 只管显示，不改存下来的文字：模型照旧读原文，页面上排成公式。
 * 认得保守：一段话里夹在汉字、中文标点之间的那一截，只有字母、数字、空白和算式符号，
 * 还带着等号、大于小于、乘方、根号，或者带着分数，才算算式。“km/h”“和/或”这种照原样写。
 */

// 一截算式由哪些字符组成。汉字、中文标点、问号叹号引号冒号都不在其中，它们把一段话切成几截。
const RUN =
  /[A-Za-z0-9\s+\-*/^=<>().,|₀-₉⁰¹²³⁴-⁹±×÷≤≥≠≈∠°∥⊥≅∽△√παβγδεζηθικλμνξορστυφχψω]+/g;

// 三个字母以上的“词”只认函数名：“speed = 5”“and/or”是话，不是算式。
const WORD = /[A-Za-z]{3,}/g;
const KNOWN = new Set([
  "sin",
  "cos",
  "tan",
  "cot",
  "sec",
  "csc",
  "log",
  "max",
  "min",
  "gcd",
  "lim",
  "sqrt",
  "arcsin",
  "arccos",
  "arctan",
]);

// 写出来就有的符号，换成排版的写法。
const SYMBOLS: [RegExp, string][] = [
  [/<=/g, "\\le "],
  [/>=/g, "\\ge "],
  [/!=/g, "\\ne "],
  [/\*/g, "\\times "],
  [/×/g, "\\times "],
  [/÷/g, "\\div "],
  [/±/g, "\\pm "],
  [/≤/g, "\\le "],
  [/≥/g, "\\ge "],
  [/≠/g, "\\ne "],
  [/≈/g, "\\approx "],
  [/∠/g, "\\angle "],
  [/°/g, "^\\circ "],
  [/∥/g, "\\parallel "],
  [/⊥/g, "\\perp "],
  [/≅/g, "\\cong "],
  [/∽/g, "\\sim "],
  [/△/g, "\\triangle "],
  [/√/g, "\\sqrt "],
];
const GREEK = "αβγδεζηθικλμνξορστυφχψω";
const NAMED: [RegExp, string][] = [
  [/\b(arc)(sin|cos|tan)\b/g, "\\$1$2 "],
  [/\b(sin|cos|tan|cot|sec|csc|log|max|min|gcd|lim)\b/g, "\\$1 "],
  [/\^(-?\d+)/g, "^{$1}"],
];
const DIGITS = "₀₁₂₃₄₅₆₇₈₉";
// 上标数字不连着排在字符表里（¹²³ 在别的区段），一个个对应。
const RAISED: Record<string, string> = {
  "⁰": "0",
  "¹": "1",
  "²": "2",
  "³": "3",
  "⁴": "4",
  "⁵": "5",
  "⁶": "6",
  "⁷": "7",
  "⁸": "8",
  "⁹": "9",
};

/** 这一截是不是算式。是就返回能排版的写法，不是返回 null。 */
export function plainMath(run: string): string | null {
  const body = run.trim();
  if (!body || !/[A-Za-z0-9]/.test(body)) return null;
  for (const word of body.match(WORD) ?? []) {
    if (!KNOWN.has(word)) return null;
  }
  const strong = /[=<>^]|sqrt\(/.test(body);
  // 只有斜杠的，斜杠两边要紧挨着数字或括号：“1/2”“(a+b)/2”是分数，“km/h”是单位。
  const fraction = /[\d)]\s*\/\s*[\d(]/.test(body);
  if (!strong && !fraction) return null;
  return toTex(body);
}

function toTex(body: string): string {
  // 打出来的 pi 和符号 π 都换成命令。这一步要排在最前面：换完以后别的规则不能再碰它。
  let text = body.replace(/\bpi\b/g, "\\pi ").replaceAll("π", "\\pi ");
  for (const [pattern, tex] of SYMBOLS) text = text.replace(pattern, tex);
  text = text.replace(
    /[₀-₉]+/g,
    (digits) =>
      "_{" + [...digits].map((one) => DIGITS.indexOf(one)).join("") + "}",
  );
  text = text.replace(
    /[⁰¹²³⁴-⁹]+/g,
    (digits) => "^{" + [...digits].map((one) => RAISED[one]).join("") + "}",
  );
  text = [...GREEK].reduce(
    (now, letter, at) => now.replaceAll(letter, `\\${NAMES[at]} `),
    text,
  );
  text = fold(text);
  text = fractionate(text);
  for (const [pattern, tex] of NAMED) text = text.replace(pattern, tex);
  return text.trim();
}

const NAMES = [
  "alpha",
  "beta",
  "gamma",
  "delta",
  "varepsilon",
  "zeta",
  "eta",
  "theta",
  "iota",
  "kappa",
  "lambda",
  "mu",
  "nu",
  "xi",
  "omicron",
  "rho",
  "sigma",
  "tau",
  "upsilon",
  "varphi",
  "chi",
  "psi",
  "omega",
];

/** 根号、带括号的乘方后面跟着的括号，换成花括号：sqrt(x+1) 变成 \sqrt{x+1}，x^(n+1) 变成 x^{n+1}。 */
function fold(text: string): string {
  let out = "";
  for (let at = 0; at < text.length;) {
    const head = ["sqrt(", "\\sqrt (", "^("].find((mark) =>
      text.startsWith(mark, at),
    );
    if (head === undefined) {
      out += text[at];
      at += 1;
      continue;
    }
    let depth = 1;
    let end = at + head.length;
    for (; end < text.length && depth > 0; end += 1) {
      if (text[end] === "(") depth += 1;
      if (text[end] === ")") depth -= 1;
    }
    if (depth !== 0) {
      // 括号没合上：照原样留着。
      out += text[at];
      at += 1;
      continue;
    }
    out +=
      (head === "^(" ? "^{" : "\\sqrt{") +
      fold(text.slice(at + head.length, end - 1)) +
      "}";
    at = end;
  }
  return out;
}

/** 斜杠两边是数字或括号的，写成分数。套着的（(a+b)/2 再乘 1/3）一轮一轮换。 */
function fractionate(text: string): string {
  for (let round = 0; round < 12; round += 1) {
    const next = text
      .replace(/\(([^()]*)\)\s*\/\s*\(([^()]*)\)/g, "\\frac{$1}{$2}")
      .replace(/\(([^()]*)\)\s*\/\s*(\d+(?:\.\d+)?)/g, "\\frac{$1}{$2}")
      .replace(/(\d+(?:\.\d+)?)\s*\/\s*\(([^()]*)\)/g, "\\frac{$1}{$2}")
      .replace(/(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)/g, "\\frac{$1}{$2}");
    if (next === text) break;
    text = next;
  }
  return text;
}

/** 一段普通文字切成几截：汉字、标点之间的一截算式在哪。奇数位的是可能的算式。 */
export function pieces(text: string): string[] {
  return text.split(new RegExp(`(${RUN.source})`, "g"));
}
