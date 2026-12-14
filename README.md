# Beatscan

A small web app for producers. Drop in a track and get:

- **BPM**, precise to a fraction of a beat, with half-time/double-time you can switch with one click
- **Key** (e.g. *F minor*)
- **Chord progression** as scale degrees, e.g. `1 – 6 – 4 – 5`, with chord names (`C · Am · F · G`)
- **Bassline MIDI**: 18 bars, every note on a 1/16 grid, ready to drag into your DAW
- **Full MIDI**: every note an AI model hears
- **Video → MP3**: convert an MP4 (MOV, MKV, …) to a 320 kbps MP3 and analyze it straight away
- **History**: every song and converted video, saved so you can play, watch, reopen and rename them, plus your most-used progressions

Everything runs on your own computer. Nothing is uploaded anywhere. Copies of your songs and videos are kept in the `data/` folder.

> New to the code? Read **[docs/CODE_GUIDE.md](docs/CODE_GUIDE.md)**, a walk through every file from start to finish.

Built with Python, [Flask](https://flask.palletsprojects.com/) (web server), [librosa](https://librosa.org/) (audio analysis), Spotify's [basic-pitch](https://github.com/spotify/basic-pitch) (AI note detection) and [ffmpeg](https://ffmpeg.org/) (video conversion, bundled via `imageio-ffmpeg`).

---

## Desktop app (no VS Code needed)

Double-click the **Beatscan** icon on the desktop. It opens in its own window after about 10 seconds. Closing the window stops everything.

- The icon runs the code in this folder, so your changes show up the next time you open it. Don't move or delete the folder. If you do move it, recreate the icon with `uv run desktop.py --install`.
- It shares its history with the VS Code version below.
- The window uses Microsoft Edge or Chrome in "app mode". If something goes wrong, look in `data/desktop.log`.

---

## Running it from VS Code (for working on the code)

1. Open the folder in VS Code: **File → Open Folder… → `C:\Users\37062\ProjectsPython\beatscan`**
2. Open a terminal: **Terminal → New Terminal** (or <kbd>Ctrl</kbd>+<kbd>`</kbd>)
3. Type:
   ```
   uv run app.py
   ```
4. Wait for `Running on http://127.0.0.1:5000`, then **Ctrl+click** that link (or open it in your browser).
5. To stop the server, click in the terminal and press <kbd>Ctrl</kbd>+<kbd>C</kbd>.

While it's running, saving a `.py` file restarts the server automatically. After editing HTML, CSS or JS, refresh the browser (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd> if it looks unchanged).

**On a new computer** (after cloning from GitHub): install [uv](https://docs.astral.sh/uv/), then `uv run app.py`. uv installs everything automatically, including ffmpeg. If something seems missing after pulling new changes, run `uv sync`.

---

## Using it

### Analyze a track
Drag an MP3, WAV, FLAC or OGG onto the top box (or click it). A full song takes about 10–30 seconds. You'll see:

- **BPM.** Underneath are *half* and *double*. If the track feels twice as slow or fast as the number, click one. The bass MIDI then uses your tempo, and history remembers the choice.
- **Key** and **length**.
- **Chord progression.** The repeating loop as degrees of the key (in A minor, Am–F–G is `1 – 6 – 7`). If nothing repeats, it shows the first chords instead.

You can also drop a **video** on the top box: it's converted to MP3 and analyzed in one go.

### Extract MIDI
After analyzing:
- **Extract bassline (18 bars):** a clean, quantized bass part. Bar 1 of the MIDI is where the bass comes in. The message tells you which part of the song was used and how often the bassline repeats, e.g. *"18 bars from 0:07, repeats every 4 bars"*. If there's no clear bassline it says so; if it's very busy, it saves it with a warning to check it.
- **Extract full MIDI:** every note the model hears, unquantized, for the whole song.

### Video → MP3
Drop a video on the **Video → MP3** box. You get a **Download MP3** button and, if *Analyze the MP3 right after converting* is ticked, the analysis starts by itself. The video and its MP3 are both saved under **History → Videos**. Dropping the same video again reuses the saved one.

### History
Two tabs at the bottom of the page:

- **Songs**: every analyzed song. **▶ Play** plays it, **Open** shows its results again (so you can extract MIDI later without finding the file), and the MIDI links download what you've already made.
- **Videos**: every converted video. **▶ Watch video**, **▶ Play MP3**, **Download MP3**, or **Analyze** it. If the window can't show a format (AVI, some MKV/MOV), use **Open in my video player**.

**Rename** changes the name here and on downloads; your original file isn't touched. Press <kbd>Enter</kbd> to save, <kbd>Esc</kbd> to cancel. **Delete** removes the saved copy too, never your original file.

Analyzing the same file again updates its entry instead of adding a duplicate. Songs analyzed before copies were saved can't be played until you analyze them again.

**Disk space:** videos are big. The line under the list shows how much your saved files use and how much space is left. Deleting a video frees its space.

---

## How it works

### BPM
librosa finds the moments where the sound suddenly gets louder ("onsets": kicks, snares, note attacks) and makes a rough guess. Then we test every tempo in steps of 0.005 BPM near that guess and measure how well *all* the hits in the whole song line up with each grid. The best fit wins. Breakdowns and intros don't throw it off. On test tracks it's accurate to about ±0.003 BPM, where the first version was off by about 1 BPM. The same calculation also tells us **where** the beats fall, which is what lets the bass MIDI snap to the right grid.

### Chords and key
- **Chords:** the song is cut into beats, and each beat's notes are compared with the "fingerprints" of all 24 major/minor chords. The Viterbi algorithm smooths the guesses, then we find the loop that repeats. The bass range is ignored when deciding major vs minor, because bass overtones make minor chords look major. Only basic triads (no 7ths/sus yet).
- **Key:** first, which keys contain most of the song's chords. Then, which of those keys' home chord the song uses most and starts its loop on. Finally, a note-usage fingerprint (Krumhansl-Schmuckler) breaks ties.

### MIDI (the AI part)
basic-pitch is a small **neural network** Spotify trained on recorded music paired with the correct notes. For every ~11 ms of audio it outputs, for each of 88 pitches, how likely it is that the note is sounding and how likely it is that a note *starts* there. The trained model is the file `nmp.onnx`, run by **onnxruntime**. basic-pitch normally asks for an old TensorFlow that doesn't exist for Python 3.13, so `[tool.uv] override-dependencies` in `pyproject.toml` skips it.

### Bassline: from model notes to clean MIDI
1. **Drums out.** Drums are removed (kicks would sound like bass notes), and the model listens only between 30 and 250 Hz.
2. **One note at a time.** A new note cuts off the ringing one, like a mono synth ("last-note priority"), unless it's much weaker. Weak late notes are usually ghosts.
3. **Snap to the grid.** Starts and ends move to the nearest 1/16, using the detected tempo and beat positions.
4. **Remove high ghosts.** Notes more than an octave above where the bassline usually sits are dropped.
5. **Cut 18 bars.** Bar 1 is the beat where the bass comes in.
6. **Use the repetition.** The code finds how often the bassline repeats (1, 2, 4 or 8 bars). Then, at every note edge, it checks the same spot in the other repetitions and goes with the majority. This joins long notes the model chopped into pieces (D3 D3 D3 → one D3), keeps notes that really are repeated, and moves edges that were one 1/16 off. Real fills survive, because it only ever moves an edge by one step.
7. **Write the file.** The `.mid` is written at 480 ticks per beat, in 4/4, exactly 18 bars long.

**Verdict:** *clear* (saved), *complex* (saved with a warning; different low notes competed more than 60% of the time), or *none* (too little bass, nothing saved). The settings live at the top of the bass section in `midi_extractor.py`: `BASS_BARS`, the frequency range, and the thresholds.

**Test results** (generated tracks with known basslines):

| Track | Exactly right |
|---|---|
| Pop bassline: held notes, repeats, intro | 36 / 36 notes |
| Same, messy: 93.5 BPM, noise, timing jitter, stray high note | 36 / 36 |
| 8th-note bassline | 144 / 144 |
| Pumping 8ths on very low notes (F1, 43 Hz) | 122 / 144 |

The weak spot is fast repeated notes on the very lowest pitches. Real songs will be messier than test tracks, so check your MIDIs, especially the *complex* ones.

### Video → MP3
`converter.py` runs **ffmpeg**: `ffmpeg -i video.mp4 -vn -c:a libmp3lame -b:a 320k song.mp3`. `-vn` drops the picture; `libmp3lame` is the standard MP3 encoder. The `imageio-ffmpeg` package ships ffmpeg, so there's nothing to install by hand. Accepts MP4, MOV, MKV, WEBM, AVI, M4A and AAC, up to 500 MB.

### History
`history.py` keeps a small **SQLite** database at `data/beatscan.db` (one row per song, one per MIDI), plus the `.mid` files in `data/midi/`. `data/` is in `.gitignore`, so your history stays on your computer.

---

## How the project is organized

```
beatscan/
├── app.py              ← the web server (Flask): receives requests, sends answers
├── desktop.py          ← the desktop app: starts the server and opens a window
├── analyzer.py         ← BPM (+ beat positions), key, puts the analysis together
├── chords.py           ← chords per beat, the repeating loop, scale degrees
├── midi_extractor.py   ← runs the AI model: full MIDI, or clean 18-bar bassline
├── converter.py        ← video → MP3 with ffmpeg
├── history.py          ← the database (SQLite) and the saved songs, videos and MIDIs
├── templates/
│   └── index.html      ← what's on the page
├── static/
│   ├── style.css       ← how it looks
│   └── script.js       ← what happens when you click (runs in the browser)
├── docs/CODE_GUIDE.md  ← explanation of every file
├── data/               ← your history and saved files (auto-created, not on GitHub)
├── pyproject.toml      ← project info + list of libraries
├── uv.lock             ← exact library versions (auto-generated, don't edit)
└── .gitignore          ← files git should NOT upload (.venv, data/, audio)
```

The web addresses the server answers are listed at the top of [app.py](app.py).

**Test single parts without the website:**
```
uv run analyzer.py "C:\path\to\song.mp3"
uv run midi_extractor.py bass "C:\path\to\song.mp3" "C:\path\to\bass.mid"
uv run midi_extractor.py full "C:\path\to\song.mp3" "C:\path\to\full.mid"
uv run converter.py "C:\path\to\video.mp4" "C:\path\to\song.mp3"
```

---

## GitHub

### Every time you change something

```
git add .
git commit -m "Short description of what you changed"
git push
```

`git status` shows what changed since your last commit. Use it often.

- **add**: choose which changes go into the next commit (`.` means "all of them").
- **commit**: a saved snapshot of your project with a message. You can always go back to it.
- **push**: send your commits to GitHub.

### First upload (already done, kept for reference)

1. Go to <https://github.com/new>, create an **empty** repository called `beatscan`.
2. In the project folder:
   ```
   git init
   git add .
   git commit -m "First version"
   git branch -M main
   git remote add origin https://github.com/YOUR-USERNAME/beatscan.git
   git push -u origin main
   ```

---

## Roadmap

- [x] BPM + key detection
- [x] MIDI extraction (basic-pitch neural network)
- [x] Precise BPM (whole-song grid fit) with half/double-time switch
- [x] Chord progression as scale degrees
- [x] Bassline extraction: clear / complex / none verdict
- [x] 18-bar quantized bassline, cleaned using the loop's repetitions
- [x] History of songs, progressions and MIDIs (SQLite)
- [x] Video → MP3 conversion with instant analysis
- [x] Desktop app with its own window
- [x] Saved songs and videos: play, watch, reopen, rename
- [ ] Analyze several files at once
- [ ] 7th / sus chords
- [ ] Automated tests (`pytest`) for the analysis
