// The slow work, away from the page so it stays responsive.
import { find } from "./find.js";
import { patch, recognise } from "./patcher.js";

const load = async (name) => {
  const answer = await fetch(new URL(name, import.meta.url));
  if (!answer.ok) throw new Error(`${name} did not load`);
  return answer.arrayBuffer();
};
const releases = load("releases.json").then((data) => JSON.parse(new TextDecoder().decode(data)));
const module = load("packer.wasm").then((data) => WebAssembly.compile(data));
releases.catch(() => {});
module.catch(() => {});
let found = null;

const tasks = {
  async open(file) {
    found = null;
    const data = new Uint8Array(await file.arrayBuffer());
    if ((await recognise(data, await releases))?.patched) return { patched: true };
    found = await find(data, await releases);
    return found && { version: found.release.version };
  },
  async official() {
    return found.image;
  },
  async patch() {
    return { image: await patch(found.image, found.release, await module), sum: found.release.patched };
  },
};

onmessage = async ({ data: { id, task, value } }) => {
  try {
    postMessage({ id, result: await tasks[task](value) });
  } catch (error) {
    postMessage({ id, error: `Something went wrong: ${error.message}` });
  }
};
