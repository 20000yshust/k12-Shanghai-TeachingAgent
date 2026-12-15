// 作者: Niles Yang，商用必究
// 二维码（QR Code，型号 2）：只做网址够用的那一小块——字节模式、纠错级 M、1 到 6 号。
// 手机传图的网址四十来个字符，3 号就够；1 到 6 号能放到 106 个字节。
// 不引第三方库：就这么几十行，打包少一个依赖。画成 SVG 在 QrCode.tsx。

// 字节模式下，各号能放几个字节（纠错级 M）。下标是号数。
const CAPACITY = [0, 14, 26, 42, 62, 84, 106];
// 纠错级 M 的分块：[块数, 每块的数据码字, 每块的纠错码字]。
const BLOCKS: [number, number, number][] = [
  [0, 0, 0],
  [1, 16, 10],
  [1, 28, 16],
  [1, 44, 26],
  [2, 32, 18],
  [2, 43, 24],
  [4, 27, 16],
];
// 对齐图案的中心落在第几格：6 号的那一个和右下角那一个（2 号起才有）。
const ALIGN_AT = [0, 0, 18, 22, 26, 30, 34];
// 数据区摆完码字以后多出来的那几个格子（补零，不装东西）：1 号没有，2 到 6 号各 7 个。
const LEFTOVER = [0, 0, 7, 7, 7, 7, 7];

// ---------- GF(256) 里的乘法和里德-所罗门纠错 ----------

const EXP = new Uint8Array(512);
const LOG = new Uint8Array(256);
{
  let value = 1;
  for (let power = 0; power < 255; power++) {
    EXP[power] = value;
    LOG[value] = power;
    value <<= 1;
    if (value & 0x100) value ^= 0x11d;
  }
  for (let power = 255; power < 512; power++) EXP[power] = EXP[power - 255];
}

function times(left: number, right: number): number {
  return left && right ? EXP[LOG[left] + LOG[right]] : 0;
}

/** 生成多项式 (x - α^0)(x - α^1)…(x - α^(degree-1))，最高次项的系数排在前面（它是 1）。 */
function generator(degree: number): number[] {
  let poly = [1];
  for (let power = 0; power < degree; power++) {
    const next = new Array<number>(poly.length + 1).fill(0);
    for (let at = 0; at < poly.length; at++) {
      next[at] ^= poly[at];
      next[at + 1] ^= times(poly[at], EXP[power]);
    }
    poly = next;
  }
  return poly;
}

/** data 除以生成多项式剩下的 degree 个码字，就是纠错码字。 */
function remainder(data: number[], degree: number): number[] {
  const poly = generator(degree);
  const rest = new Array<number>(degree).fill(0);
  for (const byte of data) {
    const factor = byte ^ (rest.shift() ?? 0);
    rest.push(0);
    for (let at = 0; at < degree; at++) rest[at] ^= times(poly[at + 1], factor);
  }
  return rest;
}

// ---------- 把一段文字编成码字 ----------

function utf8(text: string): number[] {
  return Array.from(new TextEncoder().encode(text));
}

/** 按号数选好版本，编出全部码字（数据和纠错，按标准的次序交错好）。放不下返回空。 */
export function codewords(
  text: string,
): { version: number; bytes: number[] } | null {
  const input = utf8(text);
  const version = CAPACITY.findIndex((room) => room >= input.length);
  if (version < 1) return null;
  const [blocks, each, check] = BLOCKS[version];
  const room = blocks * each;

  // 位流：模式 0100，字符数（8 位，10 号以内都是），字节本身，结束符，补零到整字节。
  const bits: number[] = [];
  const push = (value: number, width: number) => {
    for (let at = width - 1; at >= 0; at--) bits.push((value >> at) & 1);
  };
  push(0b0100, 4);
  push(input.length, 8);
  for (const byte of input) push(byte, 8);
  const free = room * 8 - bits.length;
  push(0, Math.min(4, free));
  while (bits.length % 8) bits.push(0);
  const data: number[] = [];
  for (let at = 0; at < bits.length; at += 8) {
    data.push(
      (bits[at] << 7) |
        (bits[at + 1] << 6) |
        (bits[at + 2] << 5) |
        (bits[at + 3] << 4) |
        (bits[at + 4] << 3) |
        (bits[at + 5] << 2) |
        (bits[at + 6] << 1) |
        bits[at + 7],
    );
  }
  // 还没填满的数据位补上两个约定的字节，交替着来。
  for (let at = data.length; at < room; at++) data.push(at % 2 ? 0x11 : 0xec);

  // 分块各算纠错，再按块交错：先各个块的第 1 个数据码字，再第 2 个……纠错码字跟在后面。
  const columns: number[][] = [];
  const checks: number[][] = [];
  for (let block = 0; block < blocks; block++) {
    const mine = data.slice(block * each, (block + 1) * each);
    columns.push(mine);
    checks.push(remainder(mine, check));
  }
  const out: number[] = [];
  for (let at = 0; at < each; at++)
    for (const column of columns) out.push(column[at]);
  for (let at = 0; at < check; at++)
    for (const column of checks) out.push(column[at]);
  return { version, bytes: out };
}

// ---------- 摆进方格 ----------

function maskBit(mask: number, row: number, column: number): boolean {
  switch (mask) {
    case 0:
      return (row + column) % 2 === 0;
    case 1:
      return row % 2 === 0;
    case 2:
      return column % 3 === 0;
    case 3:
      return (row + column) % 3 === 0;
    case 4:
      return (Math.floor(row / 2) + Math.floor(column / 3)) % 2 === 0;
    case 5:
      return ((row * column) % 2) + ((row * column) % 3) === 0;
    case 6:
      return (((row * column) % 2) + ((row * column) % 3)) % 2 === 0;
    default:
      return (((row + column) % 2) + ((row * column) % 3)) % 2 === 0;
  }
}

/** 纠错级 M、第 mask 种遮罩的 15 位格式信息。 */
function formatBits(mask: number): number {
  const data = mask; // 纠错级 M 是 00，所以只剩遮罩号那三位。
  let rest = data << 10;
  for (let at = 14; at >= 10; at--) {
    if ((rest >> at) & 1) rest ^= 0b10100110111 << (at - 10);
  }
  return ((data << 10) | rest) ^ 0b101010000010010;
}

/** 一次完整的摆放：功能图案、数据、遮罩、格式信息。 */
function build(version: number, bytes: number[], mask: number): boolean[][] {
  const size = 17 + 4 * version;
  const cells: boolean[][] = Array.from({ length: size }, () =>
    new Array<boolean>(size).fill(false),
  );
  const used: boolean[][] = Array.from({ length: size }, () =>
    new Array<boolean>(size).fill(false),
  );
  const put = (row: number, column: number, dark: boolean) => {
    cells[row][column] = dark;
    used[row][column] = true;
  };

  // 三个角的定位图案，连着外面一圈留白一起画。
  for (const [top, left] of [
    [0, 0],
    [0, size - 7],
    [size - 7, 0],
  ]) {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const row = top + dr;
        const column = left + dc;
        if (row < 0 || row >= size || column < 0 || column >= size) continue;
        const inside = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const ring = dr === 0 || dr === 6 || dc === 0 || dc === 6;
        const core = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
        put(row, column, inside && (ring || core));
      }
    }
  }
  // 对齐图案：5×5 的环套着一个点。
  const align = ALIGN_AT[version];
  if (align) {
    for (const row of [6, align]) {
      for (const column of [6, align]) {
        if (used[row][column]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            put(
              row + dr,
              column + dc,
              Math.max(Math.abs(dr), Math.abs(dc)) !== 1,
            );
          }
        }
      }
    }
  }
  // 校正图形：第六行、第六列上黑白相间的一条。
  for (let at = 8; at < size - 8; at++) {
    if (!used[6][at]) put(6, at, at % 2 === 0);
    if (!used[at][6]) put(at, 6, at % 2 === 0);
  }
  // 固定的那个黑格。
  put(size - 8, 8, true);
  // 格式信息的两块地方先占住。
  for (let at = 0; at < 9; at++) {
    used[8][at] = true;
    used[at][8] = true;
  }
  for (let at = 0; at < 8; at++) {
    used[8][size - 1 - at] = true;
    used[size - 1 - at][8] = true;
  }

  // 数据从右下角起，两列两列往上（再往下）蛇形摆放，跳过第六列。
  const total = bytes.length * 8;
  let index = 0;
  let upward = true;
  for (let column = size - 1; column > 0; column -= 2) {
    if (column === 6) column--;
    for (let step = 0; step < size; step++) {
      const row = upward ? size - 1 - step : step;
      for (const at of [column, column - 1]) {
        if (used[row][at]) continue;
        let dark = false;
        if (index < total)
          dark = ((bytes[index >> 3] >> (7 - (index & 7))) & 1) === 1;
        index++;
        if (maskBit(mask, row, at)) dark = !dark;
        cells[row][at] = dark;
      }
    }
    upward = !upward;
  }
  if (index !== total + LEFTOVER[version]) {
    throw new Error(`二维码的数据没摆完：${index} / ${total}`);
  }

  // 格式信息画两遍，一遍在左上角，一遍拆在右上、左下。
  const format = formatBits(mask);
  for (let bit = 0; bit < 15; bit++) {
    const dark = ((format >> (14 - bit)) & 1) === 1;
    if (bit < 6) put(8, bit, dark);
    else if (bit < 8) put(8, bit + 1, dark);
    else if (bit === 8) put(7, 8, dark);
    else put(14 - bit, 8, dark);
    if (bit < 7) put(size - 1 - bit, 8, dark);
    else put(8, size - 15 + bit, dark);
  }
  return cells;
}

// ---------- 挑一种最好认的遮罩 ----------

function penalty(cells: boolean[][]): number {
  const size = cells.length;
  let score = 0;
  const lines: boolean[][] = [
    ...cells,
    ...cells.map((_, column) => cells.map((row) => row[column])),
  ];
  for (const line of lines) {
    // 五个以上同色连成一排。
    let run = 1;
    for (let at = 1; at <= line.length; at++) {
      if (at < line.length && line[at] === line[at - 1]) run++;
      else {
        if (run >= 5) score += 3 + (run - 5);
        run = 1;
      }
    }
    // 像定位图案的那一串：1011101，边上带着四格空白。
    const word = line.map((dark) => (dark ? "1" : "0")).join("");
    for (const _found of word.matchAll(/(?=10111010000|00001011101)/g))
      score += 40;
  }
  // 同色的 2×2 小块。
  for (let row = 0; row < size - 1; row++) {
    for (let column = 0; column < size - 1; column++) {
      const dark = cells[row][column];
      if (
        cells[row][column + 1] === dark &&
        cells[row + 1][column] === dark &&
        cells[row + 1][column + 1] === dark
      ) {
        score += 3;
      }
    }
  }
  // 黑格占的比例离一半越远越扣分。
  let dark = 0;
  for (const line of cells) for (const cell of line) if (cell) dark++;
  score += Math.floor(Math.abs((dark * 100) / (size * size) - 50) / 5) * 10;
  return score;
}

/** 编出一张二维码：哪一格是黑的。网址放不下（超过 106 个字节）返回空。 */
export function encode(
  text: string,
): { size: number; dark: boolean[][] } | null {
  const made = codewords(text);
  if (!made) return null;
  let best: boolean[][] | null = null;
  let bestScore = Infinity;
  for (let mask = 0; mask < 8; mask++) {
    const cells = build(made.version, made.bytes, mask);
    const score = penalty(cells);
    if (score < bestScore) {
      best = cells;
      bestScore = score;
    }
  }
  return best ? { size: best.length, dark: best } : null;
}
