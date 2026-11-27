# Beatscan

Upload an audio file (MP3, WAV, FLAC, OGG) and get its **BPM**, **musical key**, and **length**.

Built with Python, [Flask](https://flask.palletsprojects.com/) (web server) and [librosa](https://librosa.org/) (audio analysis).

---

## How the project is organized

```
beatscan/
├── app.py              ← the web server (Flask): serves the page, receives uploads
├── analyzer.py         ← the "brain": takes an audio file, returns BPM + key
├── templates/
│   └── index.html      ← the web page's structure (what's on the page)
├── static/
│   ├── style.css       ← how the page looks (colors, layout)
│   └── script.js       ← browser code: sends the file, shows the results
├── pyproject.toml      ← project info + list of libraries it needs
├── uv.lock             ← exact library versions (auto-generated, don't edit)
├── .gitignore          ← files git should NOT upload (e.g. .venv, audio)
└── .venv/              ← installed libraries (auto-generated, never uploaded)
```

**What happens when you upload a song:**

```
Browser (index.html + script.js)
   │  1. you drop a file → script.js sends it to /analyze
   ▼
app.py (Flask server)
   │  2. checks the file type, saves it temporarily
   ▼
analyzer.py
   │  3. librosa loads the audio → finds beats (BPM) and note usage (key)
   ▼
app.py → sends back JSON: {"bpm": 120.0, "key": "A minor", ...}
   ▼
script.js shows the numbers on the page
```

### How the analysis works

- **BPM:** librosa finds the moments where sound suddenly gets louder ("onsets", e.g. kicks and snares) and works out the regular pulse. We then fit a line through all the beat times to get a precise number.
- **Key:** librosa builds a *chromagram*, which measures how strongly each of the 12 notes (C, C#, D…) sounds. We average it over the whole song and compare it with the known "fingerprint" of every major and minor key (Krumhansl-Schmuckler profiles). The closest match wins.

---

## Running it (every time you open VS Code)

1. Open the folder in VS Code: **File → Open Folder… → `C:\Users\37062\ProjectsPython\beatscan`**
2. Open a terminal: **Terminal → New Terminal** (or <kbd>Ctrl</kbd>+<kbd>`</kbd>)
3. Type:
   ```
   uv run app.py
   ```
4. Wait for `Running on http://127.0.0.1:5000`, then **Ctrl+click** that link (or open it in your browser).
5. To stop the server, click in the terminal and press <kbd>Ctrl</kbd>+<kbd>C</kbd>.

While it's running, saving a `.py` file restarts the server automatically. After editing HTML, CSS or JS, just refresh the browser (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd> if it looks unchanged).

**Test the brain without the website:**
```
uv run analyzer.py "C:\path\to\song.mp3"
```

**On a new computer** (after cloning from GitHub): install [uv](https://docs.astral.sh/uv/), then `uv run app.py`. uv installs everything it needs automatically.

---

## GitHub

### First upload (once)

1. Go to <https://github.com/new>, name the repo `beatscan`, keep it **empty** (no README, no .gitignore), and click **Create repository**.
2. In the VS Code terminal, inside the project folder:
   ```
   git init
   git add .
   git commit -m "First version: BPM and key detection"
   git branch -M main
   git remote add origin https://github.com/YOUR-USERNAME/beatscan.git
   git push -u origin main
   ```
   The first push opens a browser window so you can log in to GitHub.

### Every time you change something

```
git add .
git commit -m "Short description of what you changed"
git push
```

`git status` shows what changed since your last commit. Use it often.

**What these words mean:**
- **commit**: a saved snapshot of your project with a message. You can always go back to it.
- **push**: send your commits to GitHub.
- **add**: choose which changes go into the next commit (`.` means "all of them").

---

## Roadmap

- [x] BPM + key detection
- [ ] MIDI extraction
- [ ] MP4 → MP3 conversion
- [ ] Instant analysis on drop / multiple files
