// script.js — runs in the browser. It sends the chosen file to the server
// and shows the answer on the page. No page reload needed.

const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("file-input");
const statusEl = document.getElementById("status");
const results = document.getElementById("results");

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
  } catch (err) {
    setStatus("Could not reach the server. Is it running?", true);
  }
}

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
