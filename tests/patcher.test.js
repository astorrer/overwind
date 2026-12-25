// OFFICIAL=path/to/V1.2.5.bin node --test tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { once } from "node:events";
import { isMainThread, parentPort, Worker, workerData } from "node:worker_threads";
import { patch, recognise, Refused } from "../docs/patcher.js";

const read = (path) => new Uint8Array(readFileSync(path));
const docs = new URL("../docs/", import.meta.url);
const release = JSON.parse(readFileSync(new URL("v1.2.5.json", docs)));
const module = new WebAssembly.Module(read(new URL("packer.wasm", docs)));
const path = process.env.OFFICIAL;

if (!isMainThread) {
  parentPort.postMessage(await patch(read(path), workerData.split("+"), release, module));
  process.exit();
}

test("other files are refused", async () => {
  for (const file of [new Uint8Array(0), new Uint8Array(5000), read(new URL("packer.wasm", docs))]) {
    assert.equal(await recognise(file, release), null);
    await assert.rejects(patch(file, ["raw"], release, module), Refused);
  }
});

test("the official file", { skip: !path && "Set OFFICIAL to its path", concurrency: true }, async (t) => {
  const official = read(path), before = official.slice();
  assert.equal(await recognise(official, release), "official");
  assert.equal(Object.keys(release.images).length, 11);
  const names = Object.keys(release.images);
  await Promise.all(
    [0, 1, 2, 3].map(async (lane) => {
      for (let i = lane; i < names.length; i += 4)
        await t.test(names[i], async () => {
          const worker = new Worker(new URL(import.meta.url), { workerData: names[i] });
          const [image] = await once(worker, "message");
          assert.equal(await recognise(image, release), "patched");
          await assert.rejects(patch(image, ["raw"], release, module), Refused);
        });
    }),
  );
  for (const options of [[], ["manual"], ["raw", "font", "manual"], ["other"]])
    await assert.rejects(patch(official, options, release, module), Refused);
  const damaged = official.slice();
  damaged[1000000] ^= 1;
  await assert.rejects(patch(damaged, ["raw"], release, module), Refused);
  const wrong = structuredClone(release);
  wrong.changes.raw = { "0x1000": "ff" };
  await assert.rejects(patch(official, ["raw"], wrong, module), /not the firmware that was tested/);
  assert.deepEqual(official, before);
});
