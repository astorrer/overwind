import { LARGEST } from "./find.js";

const $ = (id) => document.getElementById(id);
const worker = new Worker(new URL("worker.js", import.meta.url), { type: "module" });
const waiting = new Map();
let count = 0, opened = 0, link = null, ready = false, busy = false;

worker.onmessage = ({ data: { id, result, error } }) => {
  const { resolve, reject } = waiting.get(id);
  waiting.delete(id);
  error ? reject(new Error(error)) : resolve(result);
};
worker.onerror = () => {
  for (const { reject } of waiting.values()) reject(new Error("This browser could not start the patcher. Try a current one."));
  waiting.clear();
};
const ask = (task, value) =>
  new Promise((resolve, reject) => {
    waiting.set(++count, { resolve, reject });
    worker.postMessage({ id: count, task, value });
  });

const boxes = [...document.querySelectorAll("input[name=option]")];
const chosen = () => boxes.filter((i) => i.checked).map((i) => i.value);

function say(where, text, kind = "") {
  $(where).textContent = text;
  $(where).className = `status ${kind}`;
}

function refresh() {
  $("make").disabled = busy || !ready || !chosen().length || !$("understood").checked;
}

/** What was made no longer matches the choices. */
function stale() {
  if (link) URL.revokeObjectURL(link);
  link = null;
  $("done").hidden = true;
  say("made", "");
  refresh();
}

async function open(file) {
  if (!file || busy) return;
  const mine = ++opened;
  ready = false;
  stale();
  if (file.size > LARGEST) return say("found", "That file is too large to be the updater or the firmware.", "bad");
  say("found", `Looking inside ${file.name}…`);
  try {
    const kind = await ask("open", file);
    if (mine !== opened) return;
    ready = kind === "official";
    if (ready) say("found", "Official V1.2.5 found, and it is intact.", "good");
    else if (kind === "patched") say("found", "This firmware is already patched. Start from the official one.", "bad");
    else say("found", "There is no official V1.2.5 in that file. Other versions do not work here.", "bad");
  } catch (error) {
    if (mine === opened) say("found", error.message, "bad");
  }
  refresh();
}

$("file").addEventListener("change", (event) => open(event.target.files[0]));
const drop = $("drop");
for (const name of ["dragover", "dragleave", "drop"])
  drop.addEventListener(name, (event) => {
    event.preventDefault();
    drop.classList.toggle("over", name === "dragover");
    if (name === "drop") open(event.dataTransfer.files[0]);
  });

for (const box of boxes)
  box.addEventListener("change", () => {
    if (box.value === "manual" && box.checked) $("screen").checked = true;
    if (box.value === "screen" && !box.checked) $("manual").checked = false;
    stale();
  });
$("understood").addEventListener("change", refresh);

$("make").addEventListener("click", async () => {
  stale();
  busy = true;
  for (const box of [...boxes, $("file")]) box.disabled = true;
  refresh();
  say("made", "Building and checking. This takes a few seconds…");
  try {
    const { image, sum } = await ask("patch", chosen());
    link = URL.createObjectURL(new Blob([image], { type: "application/octet-stream" }));
    $("save").href = link;
    $("sum").textContent = sum;
    $("done").hidden = false;
    say("made", "Done. It matches the tested build exactly.", "good");
  } catch (error) {
    say("made", error.message, "bad");
  }
  busy = false;
  for (const box of [...boxes, $("file")]) box.disabled = false;
  refresh();
});

refresh();
