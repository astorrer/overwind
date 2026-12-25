// OFFICIAL=path/to/V1.2.5.bin node --test tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { patch, recognise } from "../docs/patcher.js";

const read = (path) => new Uint8Array(readFileSync(path));
const docs = new URL("../docs/", import.meta.url);
const releases = JSON.parse(readFileSync(new URL("releases.json", docs)));
const [release] = releases;
const module = new WebAssembly.Module(read(new URL("packer.wasm", docs)));
const path = process.env.OFFICIAL;

test("other files are refused", async () => {
  for (const file of [new Uint8Array(0), new Uint8Array(5000), read(new URL("packer.wasm", docs))]) {
    assert.equal(await recognise(file, releases), null);
    await assert.rejects(patch(file, release, module), /not the official/);
  }
});

test("the page lists what was tested", () => {
  const page = readFileSync(new URL("index.html", docs), "utf8");
  const rows = releases.flatMap((i) => i.cameras.map((j) => `<tr><td>${i.version}</td><td>${j}</td></tr>`));
  assert.ok(page.includes(`<tbody>${rows.join("")}</tbody>`));
});

test("the official file", { skip: !path && "Set OFFICIAL to its path" }, async () => {
  const official = read(path), before = official.slice();
  assert.deepEqual(await recognise(official, releases), { release, patched: false });
  const image = await patch(official, release, module);
  assert.deepEqual(await recognise(image, releases), { release, patched: true });
  await assert.rejects(patch(image, release, module), /not the official/);
  const damaged = official.slice();
  damaged[1000000] ^= 1;
  await assert.rejects(patch(damaged, release, module), /not the official/);
  const wrong = { ...release, changes: { ...release.changes, "0x1000": "ff" } };
  await assert.rejects(patch(official, wrong, module), /not the firmware that was tested/);
  assert.deepEqual(official, before);
});
