// Finds the official firmware in whatever Rewindpix's download turned out to be: the
// updater's ZIP, the updater itself, or the firmware on its own. Nothing is ever run.
import { sha256 } from "./patcher.js";

export const LARGEST = 200_000_000;

const view = (data) => new DataView(data.buffer, data.byteOffset, data.byteLength);

async function inflate(data, size) {
  const reader = new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
  const out = new Uint8Array(size);
  for (let at = 0; ; ) {
    const { done, value } = await reader.read();
    if (done) return at === size ? out : null;
    if (at + value.length > size) return null;
    out.set(value, at);
    at += value.length;
  }
}

/** The programs and firmware files inside a ZIP. */
async function* unzip(data) {
  const v = view(data);
  let end = data.length - 22;
  while (end >= 0 && v.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0) return;
  let at = v.getUint32(end + 16, true);
  for (let left = v.getUint16(end + 10, true); left; left--) {
    if (at + 46 > data.length || v.getUint32(at, true) !== 0x02014b50) return;
    const method = v.getUint16(at + 10, true), packed = v.getUint32(at + 20, true);
    const size = v.getUint32(at + 24, true), from = v.getUint32(at + 42, true);
    const long = v.getUint16(at + 28, true);
    const name = new TextDecoder().decode(data.subarray(at + 46, at + 46 + long));
    at += 46 + long + v.getUint16(at + 30, true) + v.getUint16(at + 32, true);
    if (!/\.(exe|bin)$/i.test(name) || size > LARGEST || from + 30 > data.length) continue;
    const start = from + 30 + v.getUint16(from + 26, true) + v.getUint16(from + 28, true);
    const body = data.subarray(start, start + packed);
    if (method === 0) yield body;
    else if (method === 8) {
      const out = await inflate(body, size).catch(() => null);
      if (out) yield out;
    }
  }
}

/** Every place an official image could start, by its size, then its hash. */
async function inside(data, releases) {
  const v = view(data);
  for (const release of releases)
    for (let at = 0; at + release.size <= data.length; at++) {
      if (v.getUint32(at + 0x1c, true) !== release.size) continue;
      const image = data.slice(at, at + release.size);
      if ((await sha256(image)) === release.official) return { release, image };
    }
  return null;
}

/** The first of these releases inside the file, or null. */
export async function find(data, releases) {
  const direct = await inside(data, releases);
  if (direct) return direct;
  if (data.length > 22 && view(data).getUint32(0, true) === 0x04034b50)
    for await (const file of unzip(data)) {
      const found = await inside(file, releases);
      if (found) return found;
    }
  return null;
}
