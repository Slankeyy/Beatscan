# Beatscan

Upload an audio file (MP3, WAV, FLAC, OGG) and get its **BPM**, **musical key**, **length** and **chord progression** (as scale degrees, e.g. `1 – 6 – 4 – 5`). Then extract the **bassline** or **all notes** as MIDI files with an AI model. Every analysis and MIDI is kept in a **history** on your computer.

> New to the code? Read **[docs/CODE_GUIDE.md](docs/CODE_GUIDE.md)**, a walk through every file from start to finish.

Built with Python, [Flask](https://flask.palletsprojects.com/) (web server), [librosa](https://librosa.org/) (audio analysis) and Spotify's [basic-pitch](https://github.com/spotify/basic-pitch) (AI note detection).

---

## How the project is organized

```
beatscan/
├── app.py              ← the web server (Flask): serves the page, receives uploads
├── analyzer.py         ← the "brain": takes an audio file, returns BPM, key, chords
├── chords.py           ← finds chords, the repeating loop, and scale degrees
├── midi_extractor.py   ← runs the AI model: audio in, .mid file out (bass or full)
├── history.py          ← the database (SQLite) that remembers songs and MIDIs
├── docs/CODE_GUIDE.md  ← explanation of every file
├── data/               ← your history: beatscan.db + midi/ (auto-created, not on GitHub)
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

- **BPM:** librosa finds the moments where sound suddenly gets louder ("onsets": kicks, snares, note attacks) and makes a rough guess. Then we test every tempo in steps of 0.005 BPM near that guess and measure how well *all* the hits in the whole song line up with each grid. The best fit wins. Unlike measuring the gaps between individual beats, this isn't thrown off by intros or breakdowns. On test tracks with breakdowns it's accurate to about ±0.003 BPM, where the old method was off by about 1 BPM. Half-time and double-time are shown too, because 87 vs 174 is a musical choice, not a measurement.
- **Chords:** we cut the song into beats and compare the notes in each beat with the "fingerprints" of all 24 major/minor chords. The Viterbi algorithm smooths the guesses so chords don't flicker, then we look for the loop that repeats (each chord equals the chord *n* positions earlier). The bass range is ignored for chord *type*, because bass overtones make minor chords look major. Only basic triads for now (no 7ths/sus).
- **Key:** first, which keys "allow" the most of the song's chords (Fm–Bbm–Db–Eb fits F minor and Ab major). Second, which of those has its home chord used most and starts the loop. Third, the note-usage "fingerprint" (Krumhansl-Schmuckler) settles ties, and is used alone when there are no chords.
- **MIDI:** this part uses real machine learning. basic-pitch is a small **neural network** that Spotify *trained* on lots of recorded music paired with the correct notes. For every ~11 ms of audio it outputs a probability for each of 88 piano pitches: "how likely is this note sounding right now?" We keep notes above a confidence threshold (`onset_threshold`, `frame_threshold` in `midi_extractor.py`) and write them to a MIDI file at the detected BPM, so it lines up with the grid in a DAW. It can hear chords, not just single melodies.
  - The trained model is the file `nmp.onnx`. **ONNX** is a standard format for trained models, and **onnxruntime** is the engine that runs it.
  - basic-pitch normally wants an old TensorFlow version that doesn't exist for Python 3.13. `[tool.uv] override-dependencies` in `pyproject.toml` tells uv to skip it, because we use onnxruntime instead.

- **Bassline:** drums are removed first (kicks would sound like bass notes), then the model listens only between 30 and 250 Hz. In every 10 ms slice we keep the note it's most confident about, giving one note at a time like a real bass. The verdict:
  - **clear:** saved.
  - **complex:** saved with a warning. Different low notes competed more than 60% of the time.
  - **none:** too little bass, or only faint notes. Nothing saved.

  These thresholds were tuned on test tracks; adjust them in `midi_extractor.py` if real songs disagree.

**What happens when you click a MIDI button:** the browser still has your file, so `script.js` sends it again to `/extract/bass` or `/extract/full` with the song's history id and BPM → `app.py` → `midi_extractor.py` runs the model → the `.mid` is saved in `data/midi/` and recorded in the database → the browser downloads it from `/midi/<id>/<kind>`.

### History

`history.py` keeps a small **SQLite** database at `data/beatscan.db`: one row per song (BPM, key, progression) and one per extracted MIDI. Analyzing the same file again updates its row. The page shows your most common progressions and lets you re-download or delete past MIDIs. Your audio files are never stored. `data/` is in `.gitignore`, so your history stays on your computer.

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

**Test without the website:**
```
uv run analyzer.py "C:\path\to\song.mp3"
uv run midi_extractor.py bass "C:\path\to\song.mp3" "C:\path\to\bass.mid"
uv run midi_extractor.py full "C:\path\to\song.mp3" "C:\path\to\full.mid"
```

**After pulling changes that add new libraries**, `uv run` installs them automatically. If something seems missing, run `uv sync`.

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
- [x] MIDI extraction (basic-pitch neural network)
- [x] Precise BPM (whole-song grid fit)
- [x] Chord progression as scale degrees
- [x] Separate bassline extraction with clear / complex / none verdict
- [x] History of songs, progressions and MIDIs (SQLite)
- [ ] MP4 → MP3 conversion
- [ ] Instant analysis on drop / multiple files
