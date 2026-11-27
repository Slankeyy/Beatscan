// script.js — runs in the browser. It sends files to the server, shows the
// answers, and draws the history list. No page reloads needed.

// A tiny shortcut: $("bpm") instead of document.getElementById("bpm").
const $ = (id) => document.getElementById(id);

const dropzone = $("dropzone");
const fileInput = $("file-input");
const midiButtons = [$("bass-button"), $("full-button")];

// The song currently on screen. The MIDI buttons re-send this same file,
// with its history id so the server knows which song the MIDI belongs to.
let currentFile = null;
let currentSong = null; // { id, bpm }

// ------------------------------------------------------------ Upload ---

fileInput.addEventListener("change", () => {
  if (fileInput.files.length) uploadAndAnalyze(fileInput.files[0]);
  fileInput.value = ""; // allows picking the same file again
});

dropzone.addEventListener("dragover", (e) => {
  e.preventDefault(); // allow dropping
  dropzone.classList.add("dragging");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragging"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragging");
  if (e.dataTransfer.files.length) uploadAndAnalyze(e.dataTransfer.files[0]);
});

async function uploadAndAnalyze(file) {
  $("results").hidden = true;
  setText("status", `Analyzing "${file.name}"… (about 10–30 seconds for a full song)`);

  // FormData packs the file the same way an HTML <form> would.
  const formData = new FormData();
  formData.append("audio", file);

  try {
    const response = await fetch("/analyze", { method: "POST", body: formData });
    const data = await response.json();
    if (!response.ok) {
      setText("status", data.error || "Something went wrong.", "error");
      return;
    }
    currentFile = file;
    currentSong = { id: data.song_id, bpm: data.bpm };
    showResults(data);
    setText("status", `Done: ${data.filename}`);
    loadHistory();
  } catch (err) {
    setText("status", "Could not reach the server. Is it running?", "error");
  }
}

function showResults(data) {
  $("bpm").textContent = data.bpm;
  $("bpm-alt").textContent = `half ${data.bpm_half} · double ${data.bpm_double}`;
  $("key").textContent = data.key;
  $("duration").textContent = formatTime(data.duration_seconds);

  const p = data.progression;
  if (p) {
    $("progression-label").textContent = p.is_loop
      ? "Chord progression (loop)"
      : "First chords (no repeating loop found)";
    $("degrees").textContent = formatDegrees(p.degrees);
    $("chord-names").textContent = p.chords.join(" · ");
  } else {
    $("progression-label").textContent = "Chord progression";
    $("degrees").textContent = "—";
    $("chord-names").textContent = "No clear chords found";
  }

  setText("midi-status", "");
  $("results").hidden = false;
}

// -------------------------------------------------------------- MIDI ---

midiButtons.forEach((button) =>
  button.addEventListener("click", () => extractMidi(button.dataset.kind))
);

async function extractMidi(kind) {
  if (!currentFile || !currentSong) return;

  midiButtons.forEach((b) => (b.disabled = true));
  setText(
    "midi-status",
    kind === "bass"
      ? "Removing drums and listening for the bassline…"
      : "Listening for all notes… (the AI model can take a while on long tracks)"
  );

  const formData = new FormData();
  formData.append("audio", currentFile);
  formData.append("song_id", currentSong.id);
  formData.append("bpm", currentSong.bpm);

  try {
    const response = await fetch(`/extract/${kind}`, { method: "POST", body: formData });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Something went wrong.");

    // status is "clear", "complex", "none" (bass) or "ok" (full) -> color
    setText("midi-status", data.message, `status-${data.status}`);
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

// ----------------------------------------------------------- History ---

async function loadHistory() {
  try {
    const response = await fetch("/history");
    const data = await response.json();
    renderTopProgressions(data.top_progressions);
    renderHistory(data.songs);
  } catch (err) {
    $("history-list").replaceChildren(el("li", "empty", "Could not load history."));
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

function renderHistory(songs) {
  const list = $("history-list");
  list.replaceChildren();
  if (!songs.length) {
    list.append(el("li", "empty", "Nothing yet — analyze a track and it shows up here."));
    return;
  }

  for (const song of songs) {
    const item = el("li", "history-item");

    const top = el("div", "history-top");
    top.append(
      el("span", "history-name", song.filename),
      el("span", "history-date", new Date(song.analyzed_at).toLocaleString())
    );

    let meta = `${song.bpm} BPM · ${song.key} · ${formatTime(song.duration_seconds)}`;
    if (song.degrees) meta += ` · ${formatDegrees(song.degrees)} (${song.chords.join(" ")})`;

    const actions = el("div", "history-actions");
    for (const kind of ["bass", "full"]) {
      const midi = song.midis[kind];
      if (!midi) continue;
      const link = el("a", null, `${kind === "bass" ? "Bassline" : "Full"} MIDI (${midi.note_count} notes)`);
      link.href = `/midi/${song.id}/${kind}`;
      if (midi.status === "complex") link.title = "Bassline was complex — check it in your DAW";
      actions.append(link);
    }
    const del = el("button", "link-button", "Delete");
    del.type = "button";
    del.addEventListener("click", () => deleteSong(song));
    actions.append(del);

    item.append(top, el("div", "history-meta", meta), actions);
    list.append(item);
  }
}

async function deleteSong(song) {
  if (!confirm(`Remove "${song.filename}" and its MIDI files from history?`)) return;
  await fetch(`/history/${song.id}`, { method: "DELETE" });
  if (currentSong && currentSong.id === song.id) currentSong = null;
  loadHistory();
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

function setText(id, text, className = "") {
  $(id).textContent = text;
  $(id).className = className;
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

loadHistory(); // show history as soon as the page opens
