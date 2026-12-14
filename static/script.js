// script.js — runs in the browser. It sends files to the server, shows the
// answers, plays saved songs and videos, and draws the history lists.

// A tiny shortcut: $("bpm") instead of document.getElementById("bpm").
const $ = (id) => document.getElementById(id);

const midiButtons = [$("bass-button"), $("full-button")];
const VIDEO_EXTENSIONS = [".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4a", ".aac"];

let currentSong = null; // the song on screen, as the server describes it
let tempoSaved = Promise.resolve(); // finishes when the last tempo change is stored
let lastVideo = null; // the last converted video: { id, name }

// --------------------------------------------- Talking to the server ---

// Every request goes through here. Returns the server's JSON answer, or
// throws an Error with a message we can show.
async function api(method, url, body) {
  const options = { method };
  if (body instanceof FormData) {
    options.body = body; // a file
  } else if (body) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Could not reach the server. Is it running?");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Something went wrong.");
  return data;
}

// FormData packs a file the same way an HTML <form> would.
function pack(file) {
  const formData = new FormData();
  formData.append("file", file);
  return formData;
}

// ------------------------------------------------------------ Upload ---

// One function sets up both drop zones (analyzer + converter):
// clicking opens the file picker, and you can drag a file onto it.
function setupDropzone(zone, input, onFile) {
  input.addEventListener("change", () => {
    if (input.files.length) onFile(input.files[0]);
    input.value = ""; // allows picking the same file again
  });
  zone.addEventListener("dragover", (e) => {
    e.preventDefault(); // allow dropping
    zone.classList.add("dragging");
  });
  zone.addEventListener("dragleave", () => zone.classList.remove("dragging"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("dragging");
    if (e.dataTransfer.files.length) onFile(e.dataTransfer.files[0]);
  });
}

setupDropzone($("dropzone"), $("file-input"), (file) =>
  // A video dropped on the analyzer: convert it first, then analyze.
  isVideo(file) ? convertVideo(file, true) : analyze(file.name, "/analyze", pack(file))
);
setupDropzone($("convert-zone"), $("convert-input"), (file) =>
  convertVideo(file, $("auto-analyze").checked)
);

function isVideo(file) {
  const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  return VIDEO_EXTENSIONS.includes(ext);
}

// Used for uploaded songs and for the MP3 of a saved video.
async function analyze(name, url, body) {
  $("results").hidden = true;
  window.scrollTo({ top: 0, behavior: "smooth" });
  setText("status", `Analyzing "${name}"… (about 10–30 seconds for a full song)`);
  try {
    const song = await api("POST", url, body);
    showSong(song);
    setText("status", `Done: ${song.name}`);
    showTab("songs");
    loadHistory();
  } catch (err) {
    setText("status", err.message, "error");
  }
}

const analyzeVideo = (video) => analyze(video.name, `/videos/${video.id}/analyze`);

// ----------------------------------------------------------- Results ---

// Show a song in the results area: freshly analyzed, or opened from history.
function showSong(song) {
  currentSong = song;
  showBpm();
  $("key").textContent = song.key;
  $("duration").textContent = formatTime(song.duration_seconds);

  if (song.degrees) {
    $("progression-label").textContent = song.is_loop
      ? "Chord progression (loop)"
      : "First chords (no repeating loop found)";
    $("degrees").textContent = formatDegrees(song.degrees);
    $("chord-names").textContent = song.chords.join(" · ");
  } else {
    $("progression-label").textContent = "Chord progression";
    $("degrees").textContent = "—";
    $("chord-names").textContent = "No clear chords found";
  }

  setText("midi-status", "");
  $("results").hidden = false;
}

// The same groove can be counted at 87 or 174 BPM — that's a musical
// choice. Clicking "half"/"double" switches, and the bass MIDI follows.
function showBpm() {
  $("bpm").textContent = currentSong.bpm;
  $("bpm-half").textContent = `half ${formatBpm(currentSong.bpm_precise / 2)}`;
  $("bpm-double").textContent = `double ${formatBpm(currentSong.bpm_precise * 2)}`;
}

function changeTempo(factor) {
  currentSong.bpm_precise *= factor;
  currentSong.bpm = formatBpm(currentSong.bpm_precise);
  showBpm();
  const { id, bpm, bpm_precise } = currentSong;
  // Wait for the previous change first, so they're stored in the right order.
  tempoSaved = tempoSaved
    .then(() => api("POST", `/songs/${id}/bpm`, { bpm, bpm_precise }))
    .then(loadHistory)
    .catch((err) => setText("midi-status", err.message, "error"));
}

$("bpm-half").addEventListener("click", () => changeTempo(0.5));
$("bpm-double").addEventListener("click", () => changeTempo(2));

// -------------------------------------------------------------- MIDI ---

midiButtons.forEach((button) =>
  button.addEventListener("click", () => extractMidi(button.dataset.kind))
);

async function extractMidi(kind) {
  const song = currentSong;
  midiButtons.forEach((b) => (b.disabled = true));
  setText(
    "midi-status",
    kind === "bass"
      ? "Removing drums and listening for the bassline…"
      : "Listening for all notes… (the AI model can take a while on long tracks)"
  );

  // The server uses its saved copy of the song, so there's nothing to upload.
  try {
    await tempoSaved;
    const data = await api("POST", `/songs/${song.id}/extract/${kind}`);
    // status is "clear", "complex", "none" (bass) or "ok" (full) -> color
    const prefix = song.id === currentSong.id ? "" : `${song.name}: `; // you opened another one meanwhile
    setText("midi-status", prefix + data.message, `status-${data.status}`);
    if (data.download_url) download(data.download_url);
    loadHistory();
  } catch (err) {
    setText("midi-status", err.message, "error");
  } finally {
    midiButtons.forEach((b) => (b.disabled = false));
  }
}

// Make the browser download a file by "clicking" an invisible link.
function download(url) {
  const link = document.createElement("a");
  link.href = url;
  link.download = "";
  link.click();
}

// ---------------------------------------------------- Video -> MP3 ---

async function convertVideo(file, analyzeAfter) {
  $("convert-result").hidden = true;
  setText("convert-status", `Converting "${file.name}" to MP3…`);
  if (analyzeAfter) setText("status", `Converting "${file.name}" to MP3 first…`);
  try {
    lastVideo = await api("POST", "/convert", pack(file));
    $("mp3-link").href = `/videos/${lastVideo.id}/mp3?download`;
    $("convert-result").hidden = false;
    setText("convert-status", `Done: ${lastVideo.name}. The video and MP3 are saved under History → Videos.`);
    showTab("videos");
    loadHistory();
    if (analyzeAfter) analyzeVideo(lastVideo);
  } catch (err) {
    setText("convert-status", err.message, "error");
    if (analyzeAfter) setText("status", err.message, "error");
  }
}

$("analyze-mp3").addEventListener("click", () => analyzeVideo(lastVideo));

// ------------------------------------------------- Playing and watching ---

const audio = $("player-audio");
const video = $("video-player");

function playAudio(name, url) {
  $("player-name").textContent = name;
  $("player").hidden = false;
  document.body.classList.add("player-open");
  audio.src = url;
  audio.play().catch(() => {}); // errors are handled by the "error" event below
}

function closePlayer() {
  stop(audio);
  $("player").hidden = true;
  document.body.classList.remove("player-open");
}

function watchVideo(item) {
  audio.pause();
  $("video-name").textContent = item.name;
  setText("video-status", "");
  $("video-open").onclick = () =>
    api("POST", `/videos/${item.id}/open`)
      .then(() => video.pause())
      .catch((err) => setText("video-status", err.message, "error"));
  video.src = `/videos/${item.id}/video`;
  $("video-dialog").showModal();
  video.play().catch(() => {});
}

// Let go of the file, so it can be deleted.
function stop(media) {
  media.pause();
  media.removeAttribute("src");
  media.load();
}

$("player-close").addEventListener("click", closePlayer);
$("video-close").addEventListener("click", () => $("video-dialog").close());
$("video-dialog").addEventListener("close", () => stop(video)); // also runs on Esc
audio.addEventListener("error", () => {
  if (audio.hasAttribute("src")) $("player-name").textContent = "Could not play this file.";
});
video.addEventListener("error", () => {
  if (video.hasAttribute("src"))
    setText("video-status", "This window can't show this video format. Use the button below instead.");
});

// ----------------------------------------------------------- History ---

function showTab(name) {
  for (const tab of ["songs", "videos"]) {
    $(`tab-${tab}`).setAttribute("aria-selected", tab === name);
    $(`${tab}-panel`).hidden = tab !== name;
  }
}
for (const tab of ["songs", "videos"]) $(`tab-${tab}`).addEventListener("click", () => showTab(tab));

async function loadHistory() {
  try {
    const data = await api("GET", "/history");
    // Redrawing would remove the text box you're typing in. Renaming reloads when it's done.
    if (document.querySelector(".rename-input")) return;
    $("tab-songs").textContent = `Songs (${data.songs.length})`;
    $("tab-videos").textContent = `Videos (${data.videos.length})`;
    renderTopProgressions(data.top_progressions);
    renderList("songs-list", data.songs, songItem, "Nothing yet — analyze a track and it shows up here.");
    renderList("videos-list", data.videos, videoItem, "Nothing yet — convert a video and it shows up here.");
    $("storage").textContent =
      `Saved songs and videos use ${formatSize(data.storage.used)} · ${formatSize(data.storage.free)} free on this disk`;
  } catch (err) {
    $("storage").textContent = `Could not load history. ${err.message}`;
  }
}

function renderTopProgressions(top) {
  const box = $("top-progressions");
  box.replaceChildren();
  if (!top.length) return;
  box.append(el("span", "hint", "Your most common:"));
  for (const p of top) {
    const chip = el("span", "chip");
    chip.append(el("strong", null, formatDegrees(p.degrees)), ` ×${p.count}`);
    box.append(chip);
  }
}

function renderList(id, items, makeItem, emptyText) {
  $(id).replaceChildren(...(items.length ? items.map(makeItem) : [el("li", "empty", emptyText)]));
}

function songItem(song) {
  let meta = `${song.bpm} BPM · ${song.key} · ${formatTime(song.duration_seconds)}`;
  if (song.degrees) meta += ` · ${formatDegrees(song.degrees)} (${song.chords.join(" ")})`;

  const actions = [];
  if (song.has_audio) {
    actions.push(
      action("▶ Play", () => playAudio(song.name, `/songs/${song.id}/audio`)),
      action("Open", () => openSong(song), "Show the results again, e.g. to extract MIDI")
    );
  } else {
    actions.push(el("span", "hint", "Analyze this file again to make it playable"));
  }
  for (const kind of ["bass", "full"]) {
    const midi = song.midis[kind];
    if (!midi) continue;
    const label = `${kind === "bass" ? "Bassline" : "Full"} MIDI (${midi.note_count} notes)`;
    const link = linkTo(label, `/songs/${song.id}/midi/${kind}`);
    if (midi.status === "complex") link.title = "Bassline was complex — check it in your DAW";
    actions.push(link);
  }
  return historyItem(song, song.analyzed_at, meta, actions, {
    url: `/songs/${song.id}`,
    question: `Remove "${song.name}", its saved copy and its MIDI files?`,
    onDelete() {
      if (currentSong && currentSong.id === song.id) $("results").hidden = true;
    },
  });
}

function videoItem(item) {
  let meta = `MP3 ${formatSize(item.mp3_size)}`;
  if (item.video_size) meta = `${item.format} ${formatSize(item.video_size)} · ${meta}`;

  const actions = [];
  if (item.video_size) actions.push(action("▶ Watch video", () => watchVideo(item)));
  if (item.mp3_size) {
    actions.push(
      action("▶ Play MP3", () => playAudio(item.name, `/videos/${item.id}/mp3`)),
      linkTo("Download MP3", `/videos/${item.id}/mp3?download`),
      action("Analyze", () => analyzeVideo(item))
    );
  }
  return historyItem(item, item.converted_at, meta, actions, {
    url: `/videos/${item.id}`,
    question: `Remove the saved video "${item.name}" and its MP3?`,
    onDelete() {
      if (lastVideo && lastVideo.id === item.id) $("convert-result").hidden = true;
    },
  });
}

// The parts songs and videos share: name, date, details, Rename and Delete.
function historyItem(entry, date, meta, actions, { url, question, onDelete }) {
  const name = el("span", "history-name", entry.name);
  const top = el("div", "history-top");
  top.append(name, el("span", "history-date", new Date(date).toLocaleString()));

  const rename = button("link-button rename", "Rename", () => startRename(name, entry, url));
  const remove = button("link-button delete", "Delete", async () => {
    if (!confirm(question)) return;
    if (audio.src.includes(`${url}/`)) closePlayer();
    try {
      await api("DELETE", url);
      onDelete();
    } catch (err) {
      alert(err.message);
    }
    loadHistory();
  });

  const row = el("div", "history-actions");
  row.append(...actions, rename, remove);
  const item = el("li", "history-item");
  item.append(top, el("div", "history-meta", meta), row);
  return item;
}

// Swap the name for a text box. Enter or clicking away saves, Esc cancels.
function startRename(nameElement, entry, url) {
  if (!nameElement.isConnected) return; // already renaming
  const input = el("input", "rename-input");
  input.value = entry.name;
  input.maxLength = 200;
  input.setAttribute("aria-label", "New name");

  let finished = false; // Enter also triggers "blur"; only act once
  const finish = async (save) => {
    if (finished) return;
    finished = true;
    const newName = input.value.trim();
    input.replaceWith(nameElement);
    if (save && newName && newName !== entry.name) {
      try {
        await api("POST", `${url}/rename`, { name: newName });
      } catch (err) {
        alert(err.message);
      }
    }
    loadHistory();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));

  nameElement.replaceWith(input);
  input.focus();
  input.select();
}

function openSong(song) {
  showSong(song);
  setText("status", `Opened from history: ${song.name}`);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// ----------------------------------------------------------- Helpers ---

// Create an element with a class and text. Using textContent (never
// innerHTML) for text means a filename like "<script>" is shown as plain
// text instead of being run as code.
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(className, text, onClick) {
  const node = el("button", className, text);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function action(text, onClick, title = "") {
  const node = button("link-button action", text, onClick);
  node.title = title;
  return node;
}

function linkTo(text, url) {
  const link = el("a", null, text);
  link.href = url;
  return link;
}

function setText(id, text, className = "") {
  $(id).textContent = text;
  $(id).className = className;
}

// 128.02 -> 128, 97.25 -> 97.3 (same rule as format_bpm in analyzer.py)
function formatBpm(bpm) {
  return Math.abs(bpm - Math.round(bpm)) < 0.05 ? Math.round(bpm) : Number(bpm.toFixed(1));
}

// "1-6-4-5" -> "1 – 6 – 4 – 5"
function formatDegrees(degrees) {
  return degrees.split("-").join(" – ");
}

// 245.3 seconds -> "4:05"
function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60).toString().padStart(2, "0");
  return `${m}:${s}`;
}

// 13002342 bytes -> "12.4 MB"
function formatSize(bytes) {
  const mb = bytes / 1024 / 1024;
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb.toFixed(1)} MB`;
}

showTab("songs");
loadHistory(); // show history as soon as the page opens
