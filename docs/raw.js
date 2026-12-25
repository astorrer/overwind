import { start } from "./ask.js";

const $ = (id) => document.getElementById(id);
const ask = start("raw-worker.js", "This browser could not start the converter. Try a current one.");
const FULL = 13340288; // The pixels, and two descriptions of the frame.
const photos = new Map(), jpegs = new Map();
let running = false, saving = false;

const stem = (name) => name.replace(/\.[^.]*$/, "").toUpperCase();
const dngName = (name) => name.replace(/\.RA(\w)$/i, (_, n) => (/\d/.test(n) ? `-${n}.dng` : ".dng"));
const make = (tag, className, text = "") => Object.assign(document.createElement(tag), { className, textContent: text });

function say(text, kind = "") {
  $("found").textContent = text;
  $("found").className = `status ${kind}`;
}

function refresh() {
  const list = [...photos.values()];
  $("all").hidden = list.length < 2;
  $("all").disabled = saving || running;
  for (const i of list) i.button.disabled = saving || !i.seen;
}

function add(file) {
  const row = make("li", ""), canvas = make("canvas", ""), text = make("div", "");
  const status = make("span", "how", "Waiting…"), button = make("button", "quiet", "Save DNG");
  button.type = "button";
  button.setAttribute("aria-label", `Save ${dngName(file.name)}`);
  canvas.width = 200;
  canvas.height = 133;
  text.append(make("strong", "", file.name), status);
  row.append(canvas, text, button);
  $("photos").append(row);
  const photo = { file, canvas, status, button, look: true, seen: null };
  button.addEventListener("click", () => save([photo]));
  photos.set(file.name, photo);
}

function open(files) {
  let added = 0, pictures = 0, other = 0;
  for (const file of files) {
    if (file.name.startsWith(".")) continue;
    if (/\.JPE?G$/i.test(file.name)) {
      const name = stem(file.name);
      jpegs.set(name, file);
      pictures++;
      for (const i of photos.values()) if (stem(i.file.name) === name) i.look = true;
    } else if (/\.RA[W\d]$/i.test(file.name) && file.size === FULL) {
      if (!photos.has(file.name)) add(file), added++;
    } else other++;
  }
  const parts = [];
  if (added) parts.push(`${added} RAW ${added === 1 ? "file" : "files"} added.`);
  if (pictures) parts.push(`${pictures} ${pictures === 1 ? "JPEG" : "JPEGs"} added${photos.size ? "" : ". Now add the RAW files"}.`);
  if (other) parts.push(`${other} ${other === 1 ? "file is" : "files are"} not from a PS135 with Overwind, or not complete.`);
  say(parts.join(" ") || "Nothing new to add.", other && !added && !pictures ? "bad" : "");
  look();
}

const HOW = {
  jpeg: "White balance from the JPEG",
  guess: "White balance is a guess. Add the JPEG to get it right.",
  other: "The JPEG with this name is a different photo, so white balance is a guess.",
  matched: "White balance is a guess. Too little gray in the photo to be sure.",
};

/** One at a time: each takes a lot of memory. */
async function look() {
  if (running) return;
  running = true;
  for (let photo; (photo = [...photos.values()].find((i) => i.look)); ) {
    photo.look = false;
    photo.seen = null;
    photo.status.textContent = "Looking…";
    refresh();
    const jpeg = jpegs.get(stem(photo.file.name));
    try {
      const seen = await ask("look", { file: photo.file, jpeg });
      photo.canvas.getContext("2d").putImageData(new ImageData(seen.data, seen.width, seen.height), 0, 0);
      photo.seen = { gray: seen.gray, info: seen.info };
      photo.status.textContent = HOW[seen.from === "jpeg" ? "jpeg" : seen.matched ? "matched" : jpeg ? "other" : "guess"];
    } catch (error) {
      photo.status.textContent = error.message;
    }
  }
  running = false;
  refresh();
}

async function save(list) {
  saving = true;
  refresh();
  let done = 0;
  for (const { file, seen, status } of list) {
    if (!seen) continue;
    say(`Saving ${dngName(file.name)}…`);
    try {
      const url = URL.createObjectURL(new Blob([await ask("make", { file, ...seen })], { type: "image/x-adobe-dng" }));
      Object.assign(document.createElement("a"), { href: url, download: dngName(file.name) }).click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      done++;
      // A browser drops downloads that start too close together.
      if (list.length > 1) await new Promise((next) => setTimeout(next, 400));
    } catch (error) {
      status.textContent = error.message;
    }
  }
  const missed = list.length - done;
  say(`${done} ${done === 1 ? "DNG" : "DNGs"} sent to your downloads.${missed ? ` ${missed} could not be made.` : ""}`, missed ? "bad" : "good");
  saving = false;
  refresh();
}

/** Everything in a dropped folder. The hidden one holds second copies. */
async function inside(entry) {
  if (entry.isFile) return [await new Promise((resolve, reject) => entry.file(resolve, reject))];
  if (entry.name.startsWith(".")) return [];
  const reader = entry.createReader(), found = [];
  for (let some; (some = await new Promise((resolve, reject) => reader.readEntries(resolve, reject))).length; )
    for (const i of some) found.push(...(await inside(i)));
  return found;
}

for (const id of ["files", "folder"])
  $(id).addEventListener("change", ({ target }) => {
    open([...target.files].filter((i) => !i.webkitRelativePath.includes("/.")));
    target.value = "";
  });
const drop = $("drop");
for (const name of ["dragover", "dragleave", "drop"])
  drop.addEventListener(name, async (event) => {
    event.preventDefault();
    drop.classList.toggle("over", name === "dragover");
    if (name !== "drop") return;
    const entries = [...event.dataTransfer.items].map((i) => i.webkitGetAsEntry()).filter(Boolean);
    try {
      open((await Promise.all(entries.map(inside))).flat());
    } catch {
      say("That could not be read. Try choosing the files instead.", "bad");
    }
  });
$("pick").addEventListener("click", () => $("folder").click());
$("all").addEventListener("click", () => save([...photos.values()]));
