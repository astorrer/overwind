// UPDATER=path/to/the/official/updater.zip node --test tests/find.test.js
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { deflateRawSync } from "node:zlib";
import { find } from "../docs/find.js";
import { sha256 } from "../docs/patcher.js";

const path = process.env.UPDATER;
const releases = JSON.parse(readFileSync(new URL("../docs/releases.json", import.meta.url)));

/** A made-up image, and the same kind of release for it. */
async function sample() {
  const image = new Uint8Array(5000).map((_, i) => i * 7);
  new DataView(image.buffer).setUint32(0x1c, image.length, true);
  const other = { size: 4000, official: "0" };
  return [image, [other, { size: image.length, official: await sha256(image) }]];
}

function zip(name, data, method) {
  const body = method ? deflateRawSync(data) : Buffer.from(data);
  const head = Buffer.alloc(30), row = Buffer.alloc(46), end = Buffer.alloc(22);
  head.writeUInt32LE(0x04034b50, 0);
  head.writeUInt16LE(name.length, 26);
  row.writeUInt32LE(0x02014b50, 0);
  row.writeUInt16LE(method, 10);
  row.writeUInt32LE(body.length, 20);
  row.writeUInt32LE(data.length, 24);
  row.writeUInt16LE(name.length, 28);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(1, 10);
  end.writeUInt32LE(30 + name.length + body.length, 16);
  return new Uint8Array(Buffer.concat([head, Buffer.from(name), body, row, Buffer.from(name), end]));
}

test("alone, inside a program and inside a ZIP", async () => {
  const [image, made] = await sample();
  const program = new Uint8Array(20001);
  program.set(image, 7777);
  for (const file of [image, program, zip("a.exe", program, 8), zip("a.exe", program, 0), zip("a.bin", image, 8)])
    assert.deepEqual(await find(file, made), { release: made[1], image });
});

test("anything else is nothing", async () => {
  const [image, made] = await sample();
  const damaged = image.slice(), whole = zip("a.exe", image, 8);
  damaged[100] ^= 1;
  const files = [new Uint8Array(0), new Uint8Array(3), new Uint8Array(9000), damaged, image.slice(0, -1), zip("a.txt", image, 8)];
  for (let i = 1; i < whole.length; i += 37) files.push(whole.slice(0, i));
  for (const file of files) assert.equal(await find(file, made), null);
});

test("the official updater", { skip: !path && "Set UPDATER to its path" }, async () => {
  const { release, image } = await find(new Uint8Array(readFileSync(path)), releases);
  assert.equal(release.version, "V1.2.5");
  assert.equal(await sha256(image), release.official);
});
