// Turn a RAW file from a patched PS135 into a DNG. DNG holds the sensor's own values, with
// only the hot pixels filled in. The correction for the lens is stored beside them.
export const WIDTH = 4000, HEIGHT = 2668;
const STRIDE = 5000, BLACK = 64, WHITE = 1023;
export const SIZE = STRIDE * HEIGHT;

// What the camera is tuned to: how strong red and blue must be made for gray, by color of
// light in kelvin, and what the sensor's colors are, for warm light and for daylight.
const LIGHT = [
  [2300, 294, 741], [2800, 353, 631], [3700, 410, 475],
  [4700, 481, 402], [6500, 542, 359], [11000, 634, 313],
];
const COLOR_WARM = [0.9802, -0.3483, -0.0394, -0.4618, 1.4386, 0.1915, -0.086, 0.1809, 0.9203];
const COLOR_DAY = [0.6224, -0.0479, -0.0663, -0.7245, 1.4598, 0.2078, -0.4036, 0.4764, 0.5702];
const FORWARD_WARM = [0.7063, 0.1385, 0.1209, 0.1954, 0.8342, -0.0287, 0.0812, -0.3687, 1.1127];
const FORWARD_DAY = [0.8495, 0.0399, 0.0761, 0.3822, 0.7764, -0.1561, 0.202, -0.4791, 1.1005];
const SCREEN = [1.858, -0.734, -0.121, -0.314, 1.451, -0.136, 0.12, -0.699, 1.579];

// Red is weaker toward the corners. Measured over 64 photos, mostly of walls: how much to
// strengthen red and blue, on a grid from corner to corner. The camera itself doesn't.
const RED_GAIN = [[1.145, 1.154, 1.144, 1.125, 1.105, 1.091, 1.086, 1.091, 1.105, 1.127, 1.151, 1.169, 1.172], [1.149, 1.149, 1.131, 1.107, 1.084, 1.067, 1.061, 1.067, 1.083, 1.108, 1.136, 1.162, 1.173], [1.142, 1.135, 1.112, 1.084, 1.058, 1.041, 1.034, 1.04, 1.057, 1.084, 1.115, 1.145, 1.163], [1.131, 1.121, 1.095, 1.064, 1.037, 1.019, 1.012, 1.018, 1.035, 1.063, 1.096, 1.128, 1.149], [1.123, 1.111, 1.084, 1.053, 1.026, 1.007, 1.0, 1.006, 1.023, 1.051, 1.085, 1.118, 1.139], [1.119, 1.108, 1.082, 1.052, 1.025, 1.007, 1.0, 1.006, 1.023, 1.051, 1.084, 1.115, 1.136], [1.12, 1.112, 1.089, 1.061, 1.036, 1.018, 1.012, 1.017, 1.035, 1.061, 1.092, 1.122, 1.139], [1.121, 1.119, 1.101, 1.077, 1.054, 1.039, 1.033, 1.039, 1.055, 1.08, 1.109, 1.134, 1.146], [1.116, 1.124, 1.113, 1.094, 1.076, 1.063, 1.058, 1.064, 1.079, 1.102, 1.126, 1.146, 1.15]];
const BLUE_GAIN = [[1.041, 0.995, 0.971, 0.96, 0.957, 0.957, 0.958, 0.958, 0.957, 0.957, 0.959, 0.968, 0.989], [1.023, 0.989, 0.973, 0.97, 0.971, 0.975, 0.977, 0.977, 0.973, 0.968, 0.964, 0.965, 0.976], [1.008, 0.982, 0.973, 0.975, 0.98, 0.986, 0.989, 0.988, 0.983, 0.975, 0.967, 0.962, 0.965], [0.998, 0.977, 0.972, 0.977, 0.985, 0.993, 0.997, 0.996, 0.989, 0.979, 0.968, 0.96, 0.959], [0.994, 0.975, 0.972, 0.978, 0.987, 0.996, 1.0, 0.999, 0.993, 0.982, 0.97, 0.96, 0.958], [0.997, 0.977, 0.973, 0.979, 0.987, 0.995, 1.0, 0.999, 0.993, 0.983, 0.972, 0.964, 0.963], [1.008, 0.983, 0.976, 0.979, 0.985, 0.992, 0.996, 0.996, 0.991, 0.983, 0.974, 0.969, 0.972], [1.025, 0.993, 0.979, 0.977, 0.98, 0.985, 0.988, 0.988, 0.985, 0.98, 0.975, 0.975, 0.985], [1.048, 1.004, 0.982, 0.972, 0.971, 0.972, 0.973, 0.974, 0.973, 0.972, 0.973, 0.98, 0.999]];

/** The sensor's 10-bit values. Four pixels in five bytes, low bits first. */
export function pixels(bytes) {
  if (bytes.length < SIZE) throw new Error("This is not a RAW file from a PS135.");
  const out = new Uint16Array(WIDTH * HEIGHT);
  for (let from = 0, to = 0; from < SIZE; from += 5) {
    const a = bytes[from], b = bytes[from + 1], c = bytes[from + 2], d = bytes[from + 3], e = bytes[from + 4];
    out[to++] = a | (b & 3) << 8;
    out[to++] = b >> 2 | (c & 15) << 6;
    out[to++] = c >> 4 | (d & 63) << 4;
    out[to++] = d >> 6 | e << 2;
  }
  return out;
}

/** Fill in the hot pixels: a few of the sensor's pixels glow by themselves, as white or
 * colored dots, and more so at slow speeds. Changes sensor, and returns how many it filled in.
 * A hot pixel stands far above the eight around it of its own color, compared to how much
 * those differ, so noise and texture stay. The lens spreads a real point of light, such as a
 * star, over the pixels that touch it. A hot pixel is alone. */
export function cool(sensor) {
  const same = [-2 * WIDTH - 2, -2 * WIDTH, -2 * WIDTH + 2, -2, 2, 2 * WIDTH - 2, 2 * WIDTH, 2 * WIDTH + 2];
  let count = 0;
  for (let y = 3; y < HEIGHT - 3; y++)
    for (let x = 3; x < WIDTH - 3; x++) {
      const at = y * WIDTH + x, value = sensor[at];
      if (value - sensor[at - 2] <= 20 || value - sensor[at + 2] <= 20) continue;
      let low = WHITE, high = 0, sum = 0;
      for (const step of same) {
        const v = sensor[at + step];
        sum += v;
        if (v < low) low = v;
        if (v > high) high = v;
      }
      const above = value - high;
      if (above <= 20 || above <= 2 * (high - low)) continue;
      const touching = (step) => (sensor[at - step] + sensor[at + step] - sensor[at - 3 * step] - sensor[at + 3 * step]) / 2;
      if (Math.max(touching(1), touching(WIDTH)) > above / 4) continue;
      sensor[at] = Math.round(sum / 8);
      count++;
    }
  return count;
}

/** Between the four nearest points of a grid. x and y go from 0 to 1. */
function gain(grid, x, y) {
  const at = x * (grid[0].length - 1), down = y * (grid.length - 1);
  const i = Math.min(Math.floor(at), grid[0].length - 2), j = Math.min(Math.floor(down), grid.length - 2);
  const u = at - i, v = down - j;
  return (grid[j][i] * (1 - u) + grid[j][i + 1] * u) * (1 - v) + (grid[j + 1][i] * (1 - u) + grid[j + 1][i + 1] * u) * v;
}

/** A small picture: the average red, green and blue of each block, corrected for the lens. */
export function shrink(sensor, block = 20) {
  const width = WIDTH / block, height = Math.floor(HEIGHT / block), data = new Float32Array(width * height * 3);
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++) {
      let red = 0, green = 0, blue = 0;
      for (let j = 0; j < block; j += 2)
        for (let i = 0; i < block; i += 2) {
          const at = (y * block + j) * WIDTH + x * block + i;
          red += sensor[at];
          green += sensor[at + 1] + sensor[at + WIDTH];
          blue += sensor[at + WIDTH + 1];
        }
      const count = block * block / 4, u = (x + 0.5) / width, v = (y + 0.5) / height, to = (y * width + x) * 3;
      data[to] = (red / count - BLACK) * gain(RED_GAIN, u, v);
      data[to + 1] = green / count / 2 - BLACK;
      data[to + 2] = (blue / count - BLACK) * gain(BLUE_GAIN, u, v);
    }
  return { width, height, data };
}

const median = (list) => list.sort((a, b) => a - b)[list.length >> 1];

/** How alike two pictures of the same size are, from -1 to 1. picture is RGBA. */
export function likeness(small, picture) {
  let n = 0, a = 0, b = 0, aa = 0, bb = 0, ab = 0;
  for (let i = 0; i < small.width * small.height; i++) {
    const g = small.data[i * 3 + 1], p = picture[i * 4 + 1];
    if (g > 850 || p > 245) continue;
    const x = Math.sqrt(Math.max(g, 0)), y = p;
    n++; a += x; b += y; aa += x * x; bb += y * y; ab += x * y;
  }
  return (n * ab - a * b) / Math.sqrt((n * aa - a * a) * (n * bb - b * b)) || 0;
}

/** What gray looks like to the sensor in this photo: red and blue, for a green of 1.
 * plain is the unfiltered JPEG at the size of small, as RGBA, if there is one. */
export function grayOf(small, plain) {
  const reds = [], blues = [];
  const good = (i) => small.data[i + 1] > 15 && Math.max(small.data[i], small.data[i + 1], small.data[i + 2]) < 850;
  const count = small.width * small.height;
  if (plain) {
    for (let k = 0; k < count; k++) {
      const [r, g, b] = [plain[k * 4], plain[k * 4 + 1], plain[k * 4 + 2]];
      if (!good(k * 3) || Math.max(r, g, b) - Math.min(r, g, b) > 5 || r + g + b < 90) continue;
      reds.push(small.data[k * 3] / small.data[k * 3 + 1]);
      blues.push(small.data[k * 3 + 2] / small.data[k * 3 + 1]);
    }
    if (reds.length >= 100) return { gray: [median(reds), median(blues)], from: "jpeg" };
  }
  // Otherwise the light that makes the most of the picture gray.
  let best = -1, gray;
  for (let step = 0; step <= 120; step++) {
    const mired = 435 - step * 2.7, next = Math.max(1, LIGHT.findIndex(([k]) => 1e6 / k <= mired));
    const [k0, r0, b0] = LIGHT[next - 1], [k1, r1, b1] = LIGHT[next];
    const part = (1e6 / k0 - mired) / (1e6 / k0 - 1e6 / k1);
    const red = 256 / (r0 + (r1 - r0) * part), blue = 256 / (b0 + (b1 - b0) * part);
    let score = 0;
    for (let i = 0; i < count * 3; i += 3) {
      if (!good(i)) continue;
      const g = small.data[i + 1];
      const x = Math.log(Math.max(small.data[i] / g, 0.02) / red), y = Math.log(Math.max(small.data[i + 2] / g, 0.02) / blue);
      score += Math.exp(-(x * x + y * y) / 0.005);
    }
    if (score > best) [best, gray] = [score, [red, blue]];
  }
  return { gray, from: "guess" };
}

/** A quick look at the photo, as RGBA. */
export function preview(small, [red, blue]) {
  const count = small.width * small.height, out = new Uint8ClampedArray(count * 4), levels = [];
  for (let i = 0; i < count; i++) levels.push(small.data[i * 3 + 1]);
  levels.sort((a, b) => a - b);
  const top = Math.min(Math.max(levels[Math.floor(count * 0.98)], 60), WHITE - BLACK);
  for (let i = 0; i < count; i++) {
    const c = [small.data[i * 3] / red, small.data[i * 3 + 1], small.data[i * 3 + 2] / blue].map((v) => Math.min(Math.max(v / top, 0), 1));
    for (let k = 0; k < 3; k++) {
      const v = Math.max(SCREEN[k * 3] * c[0] + SCREEN[k * 3 + 1] * c[1] + SCREEN[k * 3 + 2] * c[2], 0);
      out[i * 4 + k] = 255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055);
    }
    out[i * 4 + 3] = 255;
  }
  return out;
}

/** When and how a JPEG was taken. Empty if it doesn't say. */
export function details(jpeg) {
  const view = new DataView(jpeg.buffer, jpeg.byteOffset, Math.min(jpeg.length, 65536)), found = {};
  try {
    let at = 2;
    while (view.getUint32(at + 4) !== 0x45786966) {
      if (view.getUint8(at) !== 0xff) return found;
      at += 2 + view.getUint16(at + 2);
    }
    const start = at + 10, little = view.getUint16(start) === 0x4949;
    const u16 = (i) => view.getUint16(start + i, little), u32 = (i) => view.getUint32(start + i, little);
    const read = (folder) => {
      for (let i = 0; i < u16(folder); i++) {
        const entry = folder + 2 + 12 * i, tag = u16(entry), where = u32(entry + 8);
        if (tag === 0x8769) read(where);
        if (tag === 0x829a) found.exposure = [u32(where), u32(where + 4)];
        if (tag === 0x8827) found.iso = u16(entry + 8);
        if (tag === 0x9003) found.time = String.fromCharCode(...jpeg.subarray(start + where, start + where + 19));
      }
    };
    read(u32(4));
  } catch (error) {
    if (!(error instanceof RangeError)) throw error;
  }
  return /^\d{4}(:\d\d){2} \d\d(:\d\d){2}$/.test(found.time ?? "0000:00:00 00:00:00") ? found : { ...found, time: undefined };
}

// The parts of a TIFF file. Each value is [type, bytes].
const pack = (size, method) => (...values) => {
  const view = new DataView(new ArrayBuffer(size * values.length));
  values.forEach((v, i) => view[method](i * size, v, true));
  return new Uint8Array(view.buffer);
};
const bytes = (...v) => [1, Uint8Array.from(v)];
const text = (v) => [2, new TextEncoder().encode(v + "\0")];
const short = (...v) => [3, pack(2, "setUint16")(...v)];
const long = (...v) => [4, pack(4, "setUint32")(...v)];
const fractions = (type, list) => [type, pack(4, "setInt32")(...list.flatMap((v) => [Math.round(v * 10000), 10000]))];
const SIZES = { 1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 10: 8 };

function folder(tags, at) {
  const list = Object.entries(tags).sort(([a], [b]) => a - b), start = 2 + 12 * list.length + 4;
  let size = start;
  for (const [, [, value]] of list) if (value.length > 4) size += value.length + (value.length & 1);
  const out = new Uint8Array(size), view = new DataView(out.buffer);
  view.setUint16(0, list.length, true);
  let spot = start;
  list.forEach(([tag, [type, value]], i) => {
    const entry = 2 + 12 * i;
    view.setUint16(entry, tag, true);
    view.setUint16(entry + 2, type, true);
    view.setUint32(entry + 4, value.length / SIZES[type], true);
    if (value.length <= 4) return out.set(value, entry + 8);
    view.setUint32(entry + 8, at + spot, true);
    out.set(value, spot);
    spot += value.length + (value.length & 1);
  });
  return out;
}

/** The lens correction as DNG describes it: one grid for each color of the sensor. */
function lens() {
  const flat = RED_GAIN.map((row) => row.map(() => 1));
  const maps = [[0, 0, RED_GAIN], [0, 1, flat], [1, 0, flat], [1, 1, BLUE_GAIN]];
  const rows = flat.length, columns = flat[0].length, size = 76 + 4 * rows * columns;
  const view = new DataView(new ArrayBuffer(4 + maps.length * (16 + size)));
  let at = 0;
  const u32 = (...v) => v.forEach((i) => { view.setUint32(at, i); at += 4; });
  u32(maps.length);
  for (const [top, left, grid] of maps) {
    u32(9, 0x01030000, 1, size, top, left, HEIGHT, WIDTH, 0, 1, 2, 2, rows, columns);
    for (const v of [1 / (rows - 1), 1 / (columns - 1), 0, 0]) { view.setFloat64(at, v); at += 8; }
    u32(1);
    for (const v of grid.flat()) { view.setFloat32(at, v); at += 4; }
  }
  return [7, new Uint8Array(view.buffer)];
}

/** The DNG file. gray is from grayOf, info from details. */
export function dng(sensor, name, gray, info = {}) {
  const about = {};
  if (info.exposure) about[0x829a] = [5, pack(4, "setUint32")(...info.exposure)];
  if (info.iso) about[0x8827] = short(info.iso);
  if (info.time) about[0x9003] = text(info.time);
  const main = (data, exif) => ({
    254: long(0), 256: long(WIDTH), 257: long(HEIGHT), 258: short(16), 259: short(1), 262: short(32803),
    271: text("Rewindpix"), 272: text("PS135"), 273: long(data), 274: short(1), 277: short(1),
    278: long(HEIGHT), 279: long(sensor.length * 2), 284: short(1), 305: text("Overwind"),
    ...(info.time && { 306: text(info.time) }),
    33421: short(2, 2), 33422: bytes(0, 1, 1, 2), 34665: long(exif),
    50706: bytes(1, 4, 0, 0), 50707: bytes(1, 3, 0, 0), 50708: text("Rewindpix PS135"),
    50714: short(BLACK), 50717: short(WHITE),
    50721: fractions(10, COLOR_WARM), 50722: fractions(10, COLOR_DAY), 50728: fractions(5, [gray[0], 1, gray[1]]),
    50778: short(17), 50779: short(21), 50827: [1, new TextEncoder().encode(name)],
    50964: fractions(10, FORWARD_WARM), 50965: fractions(10, FORWARD_DAY), 51009: lens(),
  });
  const exif = 8 + folder(main(0, 0), 8).length, more = folder(about, exif), data = (exif + more.length + 15) & ~15;
  const out = new Uint8Array(data + sensor.length * 2);
  out.set([0x49, 0x49, 42, 0, 8]);
  out.set(folder(main(data, exif), 8), 8);
  out.set(more, exif);
  if (new Uint8Array(Uint16Array.of(1).buffer)[0]) out.set(new Uint8Array(sensor.buffer), data);
  else sensor.forEach((v, i) => out.set([v & 255, v >> 8], data + 2 * i));
  return out;
}
