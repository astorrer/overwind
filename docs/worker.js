// The slow work, away from the page so it stays responsive.
import { find } from "./find.js";
import { patch, recognise, Refused } from "./patcher.js";

const load = async (name) => {
  const answer = await fetch(new URL(name, import.meta.url));
  if (!answer.ok) throw new Error(`${name} did not load`);
  return answer.arrayBuffer();
};
const release = load("v1.2.5.json").then((data) => JSON.parse(new TextDecoder().decode(data)));
const module = load("packer.wasm").then((data) => WebAssembly.compile(data));
release.catch(() => {});
module.catch(() => {});
let official = null;

const tasks = {
  async open(file) {
    official = null;
    const data = new Uint8Array(await file.arrayBuffer());
    if ((await recognise(data, await release)) === "patched") return "patched";
    official = await find(data, await release);
    return official ? "official" : "unknown";
  },
  async patch(options) {
    const image = await patch(official, options, await release, await module);
    return { image, sum: (await release).images[[...options].sort().join("+")] };
  },
};

onmessage = async ({ data: { id, task, value } }) => {
  try {
    postMessage({ id, result: await tasks[task](value) });
  } catch (error) {
    postMessage({ id, error: error instanceof Refused ? error.message : `Something went wrong: ${error.message}` });
  }
};
