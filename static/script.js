// script.js — runs in the browser. It sends the chosen file to the server
// and shows the answer on the page. No page reload needed.

const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("file-input");
const statusEl = document.getElementById("status");
const results = document.getElementById("results");
const midiSection = document.getElementById("midi-section");
const midiButton = document.getElementById("midi-button");
const midiStatus = document.getElementById("midi-status");

// Remember the last analyzed file and its BPM, so the MIDI button
// can send the same file again without asking you to pick it twice.
let currentFile = null;
let currentBpm = 120;

// When a file is picked with the file dialog:
fileInput.addEventListener("change", () => {
  if (fileInput.files.length) uploadAndAnalyze(fileInput.files[0]);
});

// Drag & drop support:
dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();                 // allow dropping
  dropzone.classList.add("dragging");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragging"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragging");
  if (e.dataTransfer.files.length) uploadAndAnalyze(e.dataTransfer.files[0]);
});

async function uploadAndAnalyze(file) {
  results.hidden = true;
  midiSection.hidden = true;
  setStatus(`Analyzing "${file.name}"… (can take a few seconds)`);

  // FormData packs the file the same way an HTML <form> would.
  const formData = new FormData();
  formData.append("audio", file);

  try {
    const response = await fetch("/analyze", { method: "POST", body: formData });
    const data = await response.json();

    if (!response.ok) {
      setStatus(data.error || "Something went wrong.", true);
      return;
    }

    document.getElementById("bpm").textContent = data.bpm;
    document.getElementById("key").textContent = data.key;
    document.getElementById("duration").textContent = formatTime(data.duration_seconds);
    results.hidden = false;
    setStatus(`Done: ${data.filename}`);

    currentFile = file;
    currentBpm = data.bpm;
    midiStatus.textContent = "";
    midiSection.hidden = false;
  } catch (err) {
    setStatus("Could not reach the server. Is it running?", true);
  }
}

midiButton.addEventListener("click", async () => {
  if (!currentFile) return;

  midiButton.disabled = true;
  midiStatus.classList.remove("error");
  midiStatus.textContent = "Listening for notes… (the AI model can take a while on long tracks)";

  const formData = new FormData();
  formData.append("audio", currentFile);
  formData.append("bpm", currentBpm);

  try {
    const response = await fetch("/midi", { method: "POST", body: formData });
    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.error || "Something went wrong.");
    }

    // The answer is a file, not JSON. Turn it into a temporary link and
    // "click" it, which makes the browser download it.
    const blob = await response.blob();
    const midiName = currentFile.name.replace(/\.[^.]+$/, "") + ".mid";
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = midiName;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000); // clean up after download starts

    const notes = response.headers.get("X-Note-Count");
    midiStatus.textContent = `Downloaded ${midiName} (${notes} notes, ${currentBpm} BPM)`;
  } catch (err) {
    midiStatus.classList.add("error");
    midiStatus.textContent = err.message;
  } finally {
    midiButton.disabled = false;
  }
});

function setStatus(text, isError = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle("error", isError);
}

// 245.3 seconds -> "4:05"
function formatTime(seconds) {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60).toString().padStart(2, "0");
  return `${m}:${s}`;
}
