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

function say(where, text, kind = "") {
  $(where).textContent = text;
  $(where).className = `status ${kind}`;
}

function refresh() {
  $("make").disabled = busy || !ready || !$("understood").checked;
  $("keep").disabled = busy || !ready;
}

/** What was made belongs to the last file. */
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
    const what = await ask("open", file);
    if (mine !== opened) return;
    ready = Boolean(what?.version);
    say("kept", ready ? "Keep it somewhere safe before you install anything." : "Open the updater in step 1 first.");
    if (ready) say("found", `Official ${what.version} found, and it is intact.`, "good");
    else if (what) say("found", "This firmware is already patched. Start from the official one.", "bad");
    else say("found", "There is no firmware in that file that this patch was made for.", "bad");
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

$("understood").addEventListener("change", refresh);

const warning = $("warning");
$("make").addEventListener("click", () => warning.showModal());
$("cancel").addEventListener("click", () => warning.close());
$("accept").addEventListener("click", async () => {
  warning.close();
  stale();
  busy = true;
  $("file").disabled = true;
  refresh();
  say("made", "Building and checking. This takes a few seconds…");
  try {
    const { image, sum } = await ask("patch");
    link = URL.createObjectURL(new Blob([image], { type: "application/octet-stream" }));
    $("save").href = link;
    $("sum").textContent = sum;
    $("done").hidden = false;
    say("made", "Done. It is exactly the build that was tested.", "good");
  } catch (error) {
    say("made", error.message, "bad");
  }
  busy = false;
  $("file").disabled = false;
  refresh();
});

$("keep").addEventListener("click", async () => {
  try {
    const url = URL.createObjectURL(new Blob([await ask("official")], { type: "application/octet-stream" }));
    // Another name, so the two can't be mixed up in the downloads folder.
    Object.assign(document.createElement("a"), { href: url, download: "official-FW_X94A.bin" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    say("kept", "Saved as official-FW_X94A.bin. To go back, rename it to FW_X94A.bin and install it as in step 3.");
  } catch (error) {
    say("kept", error.message, "bad");
  }
});

refresh();
