// Adds options to an official PS135 firmware file. Everything happens in memory, here.
// The same steps as Plenka's engine/firmware_patch.py, and the same bytes come out.

export const OPTIONS = ["raw", "font", "screen", "manual"];
export const LARGEST = 0x1000000; // Releases are about 3.3 MB

const ENTRY = 164; // The application's row in the image's table: offset, size, kind
const PARTITION = 0x2c0000;
const IMAGE_SUM = 0x24, IMAGE_SIZE = 0x1c, APP_SIZE = 0x268, APP_SUM = 0x26e, BLOCK_SUM = 4;
const DICTIONARY = 0x100000;

/** Something the person can act on. Anything else thrown is a fault of ours. */
export class Refused extends Error {}

function check(fine, what) {
  if (!fine) throw new Error(what);
}

const view = (data) => new DataView(data.buffer, data.byteOffset, data.byteLength);
const get = (data, at) => view(data).getUint32(at, true);
const set = (data, at, value) => view(data).setUint32(at, value, true);

export async function sha256(data) {
  const digest = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest), (i) => i.toString(16).padStart(2, "0")).join("");
}

/** The camera's checksum: each halfword plus its index. Valid data adds up to zero. */
function total(data) {
  let sum = 0;
  for (let i = 0; i < data.length >> 1; i++)
    sum = (sum + (data[2 * i] | (data[2 * i + 1] << 8)) + i) & 0xffff;
  return sum;
}

function seal(data, at) {
  view(data).setUint16(at, 0, true);
  view(data).setUint16(at, -total(data) & 0xffff, true);
  check(total(data) === 0, "A checksum did not settle");
}

/** Run one of the two functions in packer.wasm, in an instance of its own. */
function lzma(module, name, data, limit) {
  const { memory, room, _initialize, [name]: run } = new WebAssembly.Instance(module).exports;
  _initialize();
  const from = room(data.length), to = room(limit);
  check(from && to, "Not enough memory");
  new Uint8Array(memory.buffer).set(data, from);
  const size = run(from, data.length, to, limit);
  check(size, `Could not ${name} the application`);
  return new Uint8Array(memory.buffer).slice(to, to + size);
}

/** The application inside an image, after checking every checksum around it. */
function split(module, image) {
  const offset = get(image, ENTRY), size = get(image, ENTRY + 4);
  const block = image.subarray(offset, offset + size);
  const length = view(block).getUint32(8), packed = view(block).getUint32(12);
  check(get(image, ENTRY + 8) === 6 && view(block).getUint32(0) === 0x42434c31, "Unexpected container");
  check(length < 0x4000000 && packed + 16 === size, "Unexpected application size");
  check(get(image, IMAGE_SIZE) === image.length, "Unexpected image size");
  const app = lzma(module, "unpack", block.subarray(16), length);
  check(app.length === length && get(app, APP_SIZE) === length, "Unexpected application size");
  check(!total(image) && !total(block) && !total(app), "Checksum mismatch");
  return app;
}

/** Put an application of the same size into the official image. */
function join(module, official, app) {
  const offset = get(official, ENTRY);
  seal(app, APP_SUM);
  const code = lzma(module, "pack", app, app.length);
  const packed = Math.ceil((13 + code.length) / 8) * 8;
  const block = new Uint8Array(16 + packed);
  block.set(official.subarray(offset, offset + 8));
  view(block).setUint32(8, app.length);
  view(block).setUint32(12, packed);
  block[16] = 0x5d;
  set(block, 17, DICTIONARY);
  set(block, 21, app.length);
  block.set(code, 29);
  seal(block, BLOCK_SUM);
  check(block.length <= PARTITION, "The application does not fit the camera");
  const image = new Uint8Array(Math.ceil((offset + block.length) / 16) * 16);
  image.set(official.subarray(0, offset));
  image.set(block, offset);
  set(image, ENTRY + 4, block.length);
  set(image, IMAGE_SIZE, image.length);
  seal(image, IMAGE_SUM);
  return image;
}

/** Write groups of changes. No two may touch the same byte. */
function put(app, ...groups) {
  const taken = new Set();
  for (const changes of groups)
    for (const [where, hex] of Object.entries(changes)) {
      const at = parseInt(where, 16);
      check(at + hex.length / 2 <= app.length, "A change is outside the application");
      for (let i = 0; i < hex.length / 2; i++) {
        check(!taken.has(at + i), "Two changes touch the same byte");
        taken.add(at + i);
        app[at + i] = parseInt(hex.slice(2 * i, 2 * i + 2), 16);
      }
    }
}

/** Whether this is a file we know: "official", "patched" or null. */
export async function recognise(file, release) {
  const sum = await sha256(file);
  if (sum === release.official) return "official";
  return Object.values(release.images).includes(sum) ? "patched" : null;
}

/** The patched image, always one that was tested, byte for byte. */
export async function patch(official, options, release, module) {
  const name = [...new Set(options)].sort().join("+");
  if (!(name in release.images)) throw new Refused("Choose at least one option. Manual needs the screen option.");
  if ((await recognise(official, release)) !== "official")
    throw new Refused(`This is not the official ${release.version} file.`);
  const app = split(module, official), { changes } = release;
  put(app, ...["raw", "font", "screen"].filter((i) => options.includes(i)).map((i) => changes[i]));
  // The top of the screen is shared, and manual replaces parts of screen.
  if (options.includes("raw") && options.includes("screen")) put(app, changes["raw+screen"]);
  if (options.includes("manual")) put(app, changes.manual);
  const image = join(module, official, app);
  check((await sha256(image)) === release.images[name], "The result is not the firmware that was tested");
  return image;
}
