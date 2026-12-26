// node --test tests/dng.test.js
import assert from "node:assert/strict";
import test from "node:test";
import { HEIGHT, SIZE, WIDTH, cool, details, dng, grayOf, likeness, pixels, shrink } from "../docs/dng.js";

/** Pack 10-bit values the way the camera does. */
function pack(sensor) {
  const out = new Uint8Array(SIZE + 288);
  sensor.forEach((v, i) => {
    const bit = i * 10, at = bit >> 3, shifted = v << (bit & 7);
    out[at] |= shifted;
    out[at + 1] |= shifted >> 8;
  });
  return out;
}

/** A gray scene, dark to light, seen through a sensor that needs these gains. */
const scene = (red, blue) =>
  new Uint16Array(WIDTH * HEIGHT).map((_, i) => {
    const x = i % WIDTH, y = Math.floor(i / WIDTH);
    return 64 + (100 + (x >> 1) / 4) * (y & 1 ? (x & 1 ? blue : 1) : x & 1 ? 1 : red);
  });

/** Read the folder at this place in a TIFF file. */
function folder(file, at) {
  const view = new DataView(file.buffer), tags = {};
  for (let i = 0; i < view.getUint16(at, true); i++) {
    const entry = at + 2 + 12 * i, type = view.getUint16(entry + 2, true), count = view.getUint32(entry + 4, true);
    const size = { 1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 10: 8 }[type] * count;
    const start = size > 4 ? view.getUint32(entry + 8, true) : entry + 8;
    assert.ok(start + size <= file.length);
    tags[view.getUint16(entry, true)] = { count, start, value: type === 3 ? view.getUint16(start, true) : view.getUint32(start, true) };
  }
  return tags;
}

test("pixels come out as they went in", () => {
  const sensor = new Uint16Array(WIDTH * HEIGHT).map((_, i) => (i * 7919) & 1023);
  assert.deepEqual(pixels(pack(sensor)), sensor);
  assert.throws(() => pixels(new Uint8Array(1000)), /not a RAW file/);
});

test("hot pixels go, and everything else stays", () => {
  const flat = () => new Uint16Array(WIDTH * HEIGHT).map((_, i) => 100 + ((i * 7919) % 11));
  const at = (x, y) => y * WIDTH + x;
  const sensor = flat();
  const hot = [at(100, 100), at(101, 200), at(300, 301), at(401, 401), at(3, 3), at(WIDTH - 4, HEIGHT - 4)];
  for (const i of hot) sensor[i] = 300;
  sensor[at(500, 500)] = 1023;
  // A star, a thin line and an edge.
  const star = [[0, 0, 400], [1, 0, 250], [-1, 0, 250], [0, 1, 250], [0, -1, 250]];
  for (const [x, y, v] of star) sensor[at(1000 + x, 1000 + y)] = v;
  for (let y = 1200; y < 1300; y++) sensor[at(1200, y)] = 500;
  for (let y = 1400; y < 1500; y++) for (let x = 1400; x < 1500; x++) sensor[at(x, y)] = 600;
  const before = sensor.slice();
  assert.equal(cool(sensor), hot.length + 1);
  for (const i of [...hot, at(500, 500)]) {
    assert.ok(sensor[i] >= 100 && sensor[i] <= 110);
    sensor[i] = before[i];
  }
  assert.deepEqual(sensor, before);
  // Noise with a wide spread is not a hot pixel.
  const noisy = flat().map((v, i) => v + ((i * 2654435761) >>> 0) % 200), same = noisy.slice();
  assert.equal(cool(noisy), 0);
  assert.deepEqual(noisy, same);
});

test("the DNG holds the same pixels, and what the JPEG said", () => {
  const sensor = new Uint16Array(WIDTH * HEIGHT).map((_, i) => (i * 7919) & 1023);
  const file = dng(sensor, "A_0001.RAW", [0.8, 0.4], { exposure: [1, 60], iso: 800, time: "2026:12:25 10:00:00" });
  assert.deepEqual([...file.slice(0, 8)], [0x49, 0x49, 42, 0, 8, 0, 0, 0]);
  const tags = folder(file, 8), more = folder(file, tags[34665].value);
  assert.deepEqual([tags[256].value, tags[257].value, tags[50714].value, tags[50717].value], [WIDTH, HEIGHT, 64, 1023]);
  assert.deepEqual(new Uint16Array(file.buffer, tags[273].value), sensor);
  assert.equal(more[0x8827].value, 800);
  const view = new DataView(file.buffer), at = tags[51009].start;
  assert.equal(view.getUint32(at), 4);
  for (let i = 0, map = at + 4; i < 4; i++, map += 16 + view.getUint32(map + 12)) {
    assert.equal(view.getUint32(map), 9);
    assert.deepEqual([view.getUint32(map + 16), view.getUint32(map + 20)], [i >> 1, i & 1]);
    if (i === 3) assert.equal(map + 16 + view.getUint32(map + 12), at + tags[51009].count);
  }
});

test("white balance, with and without a JPEG", () => {
  const small = shrink(scene(256 / 353, 256 / 631)), gray = new Uint8Array(small.width * small.height * 4);
  for (let i = 0; i < gray.length; i++) gray[i] = 60 + ((i >> 2) % small.width) / 2;
  assert.ok(likeness(small, gray) > 0.95);
  assert.ok(likeness(small, gray.slice().reverse()) < 0.5);
  const known = grayOf(small, gray), guessed = grayOf(small);
  assert.deepEqual([known.from, guessed.from], ["jpeg", "guess"]);
  for (const { gray: [red, blue] } of [known, guessed]) {
    // This scene lacks the falloff that shrink corrects, so red comes out about 8% high.
    assert.ok(Math.abs(red / (256 / 353) - 1) < 0.1, `red ${red}`);
    assert.ok(Math.abs(blue / (256 / 631) - 1) < 0.06, `blue ${blue}`);
  }
});

test("a JPEG that says nothing is fine", () => {
  assert.equal(details(Uint8Array.of(0xff, 0xd8, 0xff, 0xe0, 0, 4, 0, 0, 0xff, 0xd9, 0, 0, 0, 0)).time, undefined);
  assert.equal(details(new Uint8Array(3)).time, undefined);
});
