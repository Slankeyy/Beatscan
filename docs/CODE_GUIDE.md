# Beatscan code guide

How the project works, file by file. Open a file next to this guide (right-click it → *Open to the Side*) and read along.

**Contents**

1. [The big picture](#1-the-big-picture)
2. [app.py: the web server](#2-apppy-the-web-server)
3. [analyzer.py: BPM and key](#3-analyzerpy-bpm-and-key)
4. [chords.py: the chord progression](#4-chordspy-the-chord-progression)
5. [midi_extractor.py: the AI model](#5-midi_extractorpy-the-ai-model)
6. [converter.py: video to MP3](#6-converterpy-video-to-mp3)
7. [history.py: the database and saved files](#7-historypy-the-database-and-saved-files)
8. [The page: HTML, CSS and JavaScript](#8-the-page-html-css-and-javascript)
9. [desktop.py: the desktop app](#9-desktoppy-the-desktop-app)
10. [Project files](#10-project-files)
11. [Testing](#11-testing)
12. [Glossary](#12-glossary)

---

## 1. The big picture

Beatscan has two halves that talk to each other:

```
 THE PAGE (front end)                      PYTHON (back end)
 index.html   what's on it                 app.py               receives requests
 style.css    how it looks      file ──►    ├─ analyzer.py      BPM + key
 script.js    what clicks do                │   └─ chords.py    chords
                                ◄── JSON    ├─ midi_extractor.py   MIDI (AI model)
                                            ├─ converter.py     video → MP3
                                            └─ history.py       database + saved files
```

- The **page** runs in the browser. It shows things and sends files.
- **Python** does the real work.
- They talk over **HTTP**, like every website. The page sends a *request* and gets a *response*, usually as **JSON**, a text format for data: `{"bpm": 128.0, "key": "A minor"}`.

**What happens when you drop in a song:**

1. `script.js` sends the file to `/analyze`.
2. `app.py` saves it as a temporary file and calls `analyze()`.
3. `analyzer.py` and `chords.py` work out the BPM, key and chords.
4. `history.py` stores the facts and keeps a copy of the song.
5. `app.py` answers with JSON, and `script.js` shows it.

---

## 2. app.py: the web server

**Job:** receive requests, pass the work to the right file, send back the answer. There's no audio code here. The comment at the top lists every address.

### Routes

```python
@app.route("/analyze", methods=["POST"])
def analyze_upload():
    temp_path, filename = save_upload(AUDIO_EXTENSIONS)
    try:
        return analyze_and_save(temp_path, filename)
    finally:
        os.remove(temp_path)
```

- The `@` line is a **decorator**. It tells Flask which address runs this function.
- `save_upload` returns **two values at once**, and we unpack them into two names.
- `finally` runs no matter what, even after an error, so the temporary file is always deleted.

In `/songs/<int:song_id>/extract/<kind>`, the parts in `<>` are variables: `/songs/12/extract/bass` calls `extract(12, "bass")`. `EXTRACTORS` is a dictionary whose values are *functions*, so `EXTRACTORS[kind](...)` picks one by name and calls it.

### Errors

```python
raise UserError("No file was uploaded.")
```

`UserError` is our own error type. `@app.errorhandler(UserError)` catches it from any route and sends the message to the page. The number sent with an answer is the **status code**: 200 OK, 400 bad request, 404 not found, 500 the server failed.

### Playing saved files

A player doesn't ask for a whole video. It asks for a piece (a **range**), which is how you can jump to the middle. `send_media` answers with at most 1 MB, and the player asks again when it needs more. The file is only open for a moment each time, which matters because Windows can't delete an open file.

> **Try it:** change the `500` in `MAX_CONTENT_LENGTH` to `1`, restart, and drop in a bigger file. Then put it back.

---

## 3. analyzer.py: BPM and key

**Job:** take the path of an audio file, return a dictionary of facts. It knows nothing about websites, so it also runs alone: `uv run analyzer.py song.mp3`.

Audio is a long list of numbers (22,050 per second here). **NumPy** arrays let you do maths on all of them at once: `array * 2` doubles every number without a loop.

### BPM: `detect_bpm`

1. **Onsets:** measure how much the sound suddenly gets louder every ~6 ms. Peaks are drum hits and note starts.
2. **Rough guess** from librosa, within 1–2 BPM.
3. **Coarse search:** try every 0.1 BPM near the guess.
4. **Fine search:** try every 0.005 BPM near the winner, then fit a curve to land between steps.
5. **Beat position:** work out where the first beat falls (`beat_offset`). The bass MIDI needs it.

`_grid_fit` scores each tempo. Imagine an arrow that spins once per beat. At every hit, note where it points, and add those directions up. At the right tempo they all point the same way and make a long arrow. At a wrong tempo they cancel out. This is a **Fourier transform** at one frequency, the same idea behind equalizers and MP3 compression.

It uses every hit in the song at once, so a breakdown without drums doesn't throw it off.

### Key: `key_scores` and `choose_key`

A **chromagram** shows how strong each of the 12 notes is over time, with all octaves folded together. `key_scores` compares the song's note usage with a "fingerprint" of each of the 24 keys.

C major and A minor use the same notes, so that isn't enough. `choose_key` ranks the keys like a musician would:

1. Which keys contain most of the song's chords?
2. Which key's home chord is used most, and starts the loop?
3. Still tied? Use the fingerprint score.

### Putting it together: `analyze`

It removes the drums first (`effects.harmonic`), then makes two chromagrams. The full one is for the key. The other ignores everything below C3 and is for chords, because bass overtones make minor chords look major.

---

## 4. chords.py: the chord progression

**Job:** turn the chromagram into a progression like `1 – 6 – 4 – 5`.

1. **Templates:** `_chord_templates` builds 24 fingerprints, one per major and minor chord. C major is C, E and G.
2. **Compare:** `TEMPLATES @ normed` compares every chord with every beat in one step. `@` is **matrix multiplication**, also the core operation in every neural network.
3. **Smooth:** the **Viterbi** algorithm finds the most likely path when changing chord has a cost, so chords don't flicker on every beat.
4. **Merge:** `_merge` turns `C C C C Am Am G Am Am` into `[(C, 4), (Am, 5)]`, dropping blips shorter than 2 beats.
5. **Find the loop:** if a song loops every 4 chords, each chord equals the one 4 places earlier. `_find_loop` checks this for 2 to 8 chords.
6. **Name it:** `describe_progression` writes the chords as degrees of the key and spells the notes correctly (B♭ in F minor, not A#).

> **Try it:** change `0.8` in `transition_loop(len(CHORD_NAMES), 0.8)` to `0.5` and analyze a song. The chords change more often. Then put it back.

---

## 5. midi_extractor.py: the AI model

**Job:** turn audio into MIDI, either all notes or a clean bassline.

### The model

basic-pitch is a **neural network** from Spotify. It was *trained* on many recordings paired with the correct notes. Now, for every ~11 ms of audio, it outputs how likely each of 88 piano notes is. Using a trained model like this is called **inference**.

It's loaded once, when the program starts, because loading is slow. `_run_model` sets how sure the model must be before a note counts.

### The bassline: `extract_bass`

| Step | Function | What it does |
|---|---|---|
| 1 | `_without_drums` | Removes drums, so kicks don't become bass notes |
| 2 | `_run_model` | Listens only between 30 and 250 Hz |
| 3 | `_bassline` | Measures how much different low notes compete |
| 4 | `_last_note_priority` | Keeps one note at a time, like a mono synth |
| 5 | `_snap_to_grid` | Moves notes to the nearest 1/16 |
| 6 | `_drop_high_ghosts` | Removes overtones far above the bassline |
| 7 | `_take_bars` | Keeps 18 bars from where the bass comes in |
| 8 | `_vote_note_edges`, `_vote_note_starts` | Fixes mistakes using the repetitions |
| 9 | `_write_bass_midi` | Writes the `.mid` file |

**Step 8 is the clever part.** If the bass repeats every 4 bars, the model hears the same part several times and makes *different* mistakes each time. So the repetitions vote: if one has a note split in two and the others don't, the pieces are joined. Combining imperfect guesses like this is a core machine-learning idea. It can't fix a mistake the model makes in every repetition.

To make voting easy, `_to_roll` turns the notes into a **piano roll**: one slot per 1/16 step. Choosing a good shape for your data often solves half the problem.

### The verdict

- **clear:** saved.
- **complex:** saved, with a warning to check it.
- **none:** too little bass, nothing saved.

The limits were tuned on test tracks. If real songs disagree, adjust them in `extract_bass`.

> **Try it:** change `BASS_BARS = 18` to `8` and extract a bassline. Then put it back.

---

## 6. converter.py: video to MP3

**Job:** pull the sound out of a video with **ffmpeg**, a separate program that most media apps use. The `imageio-ffmpeg` library brings a ready-made copy.

`subprocess.run([...])` starts another program, as if you typed the command in a terminal. Each word is its own list item, so spaces in filenames can't break it.

A program's **return code** is 0 for success. For anything else, we read ffmpeg's message and raise a `ConversionError` the page can show.

> **Try it:** run `uv run converter.py "video.mp4" test.mp3`, change `"320k"` to `"128k"`, and compare the sizes.

---

## 7. history.py: the database and saved files

**Job:** remember everything. Facts go into a database, files go into folders:

```
data/
├── beatscan.db        the database: three tables
├── audio/12.mp3       your copy of song 12
├── midi/12-bass.mid   its bassline
└── video/3.mp4, 3.mp3 video 3 and the MP3 made from it
```

Files are named after the row's **id**, not the song's name. Two songs can share a name, and renaming only changes text in the database (the `title` column), never a file.

### SQL

**SQL** is the language databases understand. A table is like a spreadsheet:

| Table | One row per | Linked to |
|---|---|---|
| `songs` | analyzed song | |
| `midis` | extracted MIDI | a song, by `song_id` |
| `videos` | converted video | |

- `REFERENCES songs(id) ON DELETE CASCADE`: deleting a song also deletes its MIDI rows.
- `with _connect() as conn:` is a **transaction**. If anything inside fails, all changes are undone. If the disk is full while copying a song, no half-saved entry is left.
- `ALTER TABLE ... ADD COLUMN` in `init_db` upgrades older databases. This is called a **migration**.

### Never paste values into SQL

```python
conn.execute("SELECT id FROM songs WHERE filename = ?", (filename,))   # safe
conn.execute(f"SELECT id FROM songs WHERE filename = '{filename}'")    # dangerous
```

In the second line, a specially made filename could run its own SQL. That's **SQL injection**, one of the most common security bugs. The `?` keeps values and commands apart.

### No duplicates

- **Songs:** the same filename and length updates the old entry.
- **Videos:** the same filename and size reuses the saved one, without converting again.

> **Try it:** install the VS Code extension "SQLite Viewer" and open `data/beatscan.db`.

---

## 8. The page: HTML, CSS and JavaScript

### index.html: what's on it

- `id="bpm"` is a unique name, so the script can find the element.
- `class="card"` is a style name that many elements can share.
- `hidden` hides something until the script shows it.
- `<dialog>` is a built-in pop-up, used for watching videos.
- `{{ url_for(...) }}` is **Jinja**. Flask replaces it with a real address before sending the page.

### style.css: how it looks

The colors are **variables** at the top (`--accent: #7c5cff`), so one change recolors everything. `#results` styles the element with that id, and `.card` styles every element with that class. **Flexbox** puts things in a row or column; **grid** makes equal columns.

> **Try it:** change `--accent` to `#ff5c8a` and refresh with <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd>.

### script.js: what clicks do

**Asking the server.** Every request goes through one function:

```js
const song = await api("POST", "/analyze", pack(file));
```

`await` pauses *this function* until the answer arrives, while the page keeps working. A function that uses it is marked `async`. If something goes wrong, `api` throws an error with a message to show.

**Reacting to clicks.** `element.addEventListener("click", f)` means "when this is clicked, run `f`". `(x) => ...` is a short way to write a function.

**The main parts:**

| Function | What it does |
|---|---|
| `analyze` | Sends a song (or a saved video's id) and shows the result |
| `showSong` | Fills in the results, for a new song or one opened from history |
| `changeTempo` | Half or double time, and tells the server |
| `extractMidi` | Asks for a MIDI. The server already has the song, so nothing is uploaded |
| `playAudio`, `watchVideo` | Point the player at a saved file's address |
| `loadHistory` | Fetches everything and redraws both lists |
| `historyItem` | Builds what songs and videos share: name, date, Rename, Delete |
| `startRename` | Swaps the name for a text box |

**Why `textContent` and never `innerHTML`?** `innerHTML` treats text as HTML, so a specially made filename could run code in your page. That's called **XSS**, the browser's version of SQL injection. `textContent` always shows text as text.

> **Try it:** open the page in your browser, press <kbd>F12</kbd>, and type `$("bpm").textContent = "999"` in the Console. Then watch the Network tab while you analyze a song.

---

## 9. desktop.py: the desktop app

**Job:** run Beatscan without VS Code or a terminal.

1. `claim_port` reserves port 5151. If it's taken, Beatscan is already open, so it only opens another window.
2. `load_with_splash` shows "Starting…" while the libraries load in a **thread**, a second line of work running at the same time.
3. `open_window` opens Edge or Chrome in app mode, without tabs or an address bar.
4. `wait_until_closed` waits until you close the window, then the server stops. It watches a lock file the browser keeps while it's open, because Edge sometimes restarts itself as a new process.

There's no terminal, so messages go to `data/desktop.log`. `uv run desktop.py --install` creates the desktop icon.

---

## 10. Project files

- **`pyproject.toml`**: the project's name, Python version and libraries. `uv run` installs whatever is missing. The `override-dependencies` part skips TensorFlow, which basic-pitch asks for but we don't need.
- **`uv.lock`**: the exact version of every library, so another computer gets the same setup. Commit it, never edit it.
- **`.venv/`**: this project's private copy of the libraries.
- **`.gitignore`**: what git must never upload: `.venv/`, `data/` and audio files.
- **`README.md`**: the project's front page on GitHub.

---

## 11. Testing

None of the numbers here are guesses. We made songs where we *knew* the answer (drum loops at 123.4 BPM, known chords and basslines), ran the code, compared, and fixed what failed. That's how we found kicks heard as bass notes and minor chords heard as major.

Make a test with a known answer, measure, fix, measure again: it's the most useful habit to take to your practice. A good next step is a `tests/` folder with **pytest**.

---

## 12. Glossary

| Word | Meaning |
|---|---|
| **Route** | An address the server answers, like `/analyze` |
| **HTTP method** | GET (fetch), POST (send), DELETE (remove) |
| **JSON** | A text format for data: `{"bpm": 128}` |
| **Sample rate** | Audio numbers per second (22,050 here) |
| **Onset** | A moment where a sound starts or gets louder |
| **Chromagram** | Strength of each of the 12 notes over time |
| **Model** | A function with many learned numbers, trained on examples |
| **Inference** | Using a trained model on new data |
| **ONNX** | A standard file format for trained models |
| **Threshold** | The cut-off where "maybe" becomes "yes" |
| **Transaction** | Database changes that all succeed or are all undone |
| **Migration** | Upgrading an existing database to a new layout |
