# Beatscan: a guide to every file

This guide walks through the project file by file, in the order the data travels: from the moment you drop a song on the page to the moment you see results. Open each file next to this guide (in VS Code: right-click the file → *Open to the Side*) and read along.

Each section has:
- **What it is**: the file's job in one sentence.
- **Walkthrough**: the code from top to bottom.
- **New ideas**: programming concepts that show up there for the first time.
- **Try it**: a small change you can make to learn by doing.

---

## 0. The big picture

Beatscan has two halves that talk to each other:

```
 YOUR BROWSER  (front end)                    YOUR COMPUTER  (back end, Python)
 ───────────────────────────                  ──────────────────────────────────
 index.html   what's on the page              app.py            the web server: receives requests
 style.css    how it looks                     ├─ analyzer.py   BPM + key
 script.js    what happens when you click      │   └─ chords.py chords + loop + degrees
                                               ├─ midi_extractor.py   AI model → MIDI
                                               ├─ converter.py  video → MP3 (ffmpeg)
        ── sends file ──►                      └─ history.py    database of past songs
        ◄── sends JSON / .mid / .mp3 back ──
```

- The **front end** runs inside the browser. It can't analyze audio; it can only show things and send files.
- The **back end** is the Python program you start with `uv run app.py`. It does all the real work.
- They talk over **HTTP**, the same language every website uses. The browser sends a *request* ("here's a file, analyze it"), and the server sends a *response*, usually **JSON**, a text format for data: `{"bpm": 128.0, "key": "A minor"}`.

Even though both run on your computer, they're separated exactly like a real website. If you put the Python part on a server one day, the page would work the same way.

---

## 1. `pyproject.toml`: the project's ID card

**What it is:** a settings file that tells `uv` the project's name, which Python version it needs, and which libraries to install.

**Walkthrough**

```toml
[project]
name = "beatscan"
requires-python = ">=3.13,<3.14"
dependencies = [
    "basic-pitch>=0.4",   # Spotify's note-detection AI model
    "flask>=3.1.3",       # the web server
    "librosa>=1.0.1",     # audio analysis (tempo, chroma, ...)
    "onnxruntime>=1.32.0",# the engine that runs the AI model
    "pretty-midi>=...",   # reading/writing MIDI files
    "soundfile>=0.14.0",  # reading/writing audio files
    "imageio-ffmpeg>=...",# a ready-made copy of ffmpeg (video -> MP3)
]
```

`>=3.1.3` means "this version or newer". When you run `uv run app.py`, `uv` checks this list and installs anything missing into the `.venv` folder.

```toml
[tool.uv]
override-dependencies = [
    "resampy>=0.4.3",
    "tensorflow; python_version < '3'",
    ...
]
```

This is the fix from the MIDI session. basic-pitch *asks* for an old TensorFlow that doesn't exist for Python 3.13. An override replaces a library's own requirements. `python_version < '3'` is a condition that's never true, so it means "never install this". We don't need TensorFlow because onnxruntime runs the model.

**New ideas**
- **Dependencies**: code other people wrote that your project uses. Nobody writes audio analysis from scratch.
- **Virtual environment (`.venv`)**: a private folder of libraries just for this project, so projects don't fight over versions.
- **`uv.lock`**: written by `uv`, never by hand. It records the *exact* version of every library (including the libraries' own dependencies), so on another computer you get the same setup.

---

## 2. `app.py`: the web server (the "receptionist")

**What it is:** it receives every request from the browser, sends the work to the right file, and sends back the answer. It contains no audio code itself.

**Walkthrough**

```python
import io, os, tempfile
from flask import Flask, abort, jsonify, render_template, request, send_file

import history
from analyzer import analyze
from midi_extractor import extract_bass, extract_full
```

`import` loads code from elsewhere: Python's built-in modules (`os` for files, `tempfile` for temporary files), the Flask library, and our own files (`analyzer.py` becomes `analyzer`).

```python
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
ALLOWED_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg"}
EXTRACTORS = {"bass": extract_bass, "full": extract_full}
history.init_db()
```

- `app` is the web server object.
- The size limit refuses uploads over 50 MB.
- `ALLOWED_EXTENSIONS` is a **set**, a collection where you quickly ask "is X in it?".
- `EXTRACTORS` is a **dictionary** (name → value) whose values are *functions*. In Python you can store functions in variables like any other value, so `EXTRACTORS["bass"]` is the function `extract_bass`.
- `history.init_db()` creates the database on start-up if it doesn't exist.

```python
class UploadError(Exception):
    """A problem with the uploaded file that the user should see."""
```

This is our own kind of error. When `save_upload` finds a bad file it does `raise UploadError("...")`, and the route that called it catches exactly that error type and turns it into a friendly message.

```python
def save_upload():
    file = request.files.get("audio")
    ...
    ext = os.path.splitext(file.filename)[1].lower()   # "Song.MP3" -> ".mp3"
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadError(...)
    fd, temp_path = tempfile.mkstemp(suffix=ext)
    os.close(fd)
    file.save(temp_path)
    return temp_path, file.filename
```

`request.files` holds the files the browser sent. librosa needs a real file on disk, so we save the upload to a temporary file. The function **returns two values at once** (a tuple), and the caller unpacks them: `temp_path, filename = save_upload()`.

```python
@app.route("/")
def home():
    return render_template("index.html")
```

The line starting with `@` is a **decorator**. It tells Flask: "when the browser asks for the address `/`, run this function". `render_template` sends `templates/index.html`.

```python
@app.route("/analyze", methods=["POST"])
def analyze_upload():
    try:
        temp_path, filename = save_upload()
    except UploadError as e:
        return jsonify(error=str(e)), 400
    try:
        result = analyze(temp_path)
    except Exception as e:
        return jsonify(error=f"Could not analyze this file: {e}"), 500
    finally:
        os.remove(temp_path)
    result["filename"] = filename
    result["song_id"] = history.save_song(filename, result)
    return jsonify(result)
```

The most important pattern in the file:
- `try / except` means "try this; if this specific kind of error happens, do that instead". The program doesn't crash, and the user sees a message.
- `finally` runs **no matter what**, success or error, so the temporary file is always deleted.
- `jsonify(...)` turns a Python dictionary into JSON for the browser.
- The number after the comma is the **HTTP status code**: `200` means OK (the default), `400` means "your request was wrong", `404` "not found", and `500` "the server failed". The browser's `response.ok` checks for this.
- `f"...{e}..."` is an **f-string**: it puts the value of `e` inside the text.

```python
@app.route("/extract/<kind>", methods=["POST"])
def extract(kind):
    if kind not in EXTRACTORS:
        abort(404)
    ...
    song_id = int(request.form["song_id"])
    ...
    result = EXTRACTORS[kind](
        temp_path, midi_path, bpm=bpm, bpm_precise=bpm_precise, beat_offset=beat_offset
    )
```

`<kind>` in the address is a **variable part**: `/extract/bass` calls `extract(kind="bass")`. `request.form` holds the text fields the browser sent alongside the file: the song's history id, the BPM shown on the page, and the exact tempo and beat position (`bpm_precise`, `beat_offset`) the bass grid needs. `_optional_float` reads a number that might be missing.

`EXTRACTORS[kind](...)` picks the function by name and calls it, which is why one route serves both buttons. Both functions accept the same arguments; `extract_full` collects the ones it doesn't need in `**_unused`. If the bass verdict isn't `"none"`, the MIDI gets recorded in history and the response includes a `download_url`.

```python
@app.route("/convert", methods=["POST"])
def convert():
    temp_path, filename = save_upload(allowed=VIDEO_EXTENSIONS)
    ...
    convert_to_mp3(temp_path, mp3_path)
    ...
    return send_file(mp3, mimetype="audio/mpeg", as_attachment=True, download_name=...)
```

The same `save_upload` helper, now told to accept video types (`allowed=` is a **keyword argument** with a default, so the other routes still get audio types). The MP3 is sent straight back; the browser decides whether to analyze it.

```python
@app.route("/midi/<int:song_id>/<kind>")
def download_midi(song_id, kind):
    ...
    with open(path, "rb") as f:
        data = io.BytesIO(f.read())
    return send_file(data, mimetype="audio/midi", as_attachment=True, download_name=...)
```

`<int:song_id>` only matches numbers and converts them to `int`. `with open(...) as f:` opens a file and **closes it automatically** at the end of the block. We read the whole small MIDI into memory (`BytesIO`) because sending the file directly would keep it open, and Windows refuses to delete open files. That was a real bug we hit. `as_attachment=True` makes the browser download it instead of trying to show it.

The history routes, `GET /history`, `POST /history/<id>/bpm` and `DELETE /history/<id>`, just call functions in `history.py`. The BPM one reads JSON (`request.get_json()`) instead of a form, because it sends a single number, not a file.

```python
if __name__ == "__main__":
    app.run(debug=True)
```

This block runs only when you start the file directly (`uv run app.py`), not when another file imports it. `debug=True` restarts the server when you save a `.py` file and shows detailed errors.

**Try it:** change the `500` in `MAX_CONTENT_LENGTH` to `1`, restart, and upload a file bigger than 1 MB. You'll see the "413 Request Entity Too Large" error the limit produces. Then put it back.

---

## 3. `analyzer.py`: BPM and key (the "brain")

**What it is:** it takes a path to an audio file and returns a dictionary of facts. It knows nothing about websites, so you can run it alone: `uv run analyzer.py song.mp3`.

**Walkthrough: imports and constants**

```python
import librosa
import numpy as np
from chords import describe_progression, detect_chords, diatonic_fit, key_name, tonic_evidence

MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, ...])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, ...])
```

**NumPy** is the most important library in all of AI and data science. An `np.array` is a list of numbers that you can do maths on all at once: `array * 2` doubles every element, with no loop needed. Audio is just a huge array of numbers (22,050 per second here). The two profiles are the "fingerprints" of major and minor keys: how important each of the 12 notes is in each.

**BPM: `_grid_fit` and `detect_bpm`**

A leading underscore (`_grid_fit`) is a Python convention meaning "helper, only used inside this file".

`detect_bpm` returns two things, the tempo and the `beat_offset` (where the first beat falls), in six steps:

1. **Onset strength.** `librosa.onset.onset_strength` gives, for each ~6 ms step, how much the sound suddenly got louder. Peaks are drum hits and note attacks.
2. **Rough guess.** `librosa.feature.tempo` gets within about ±1–2 BPM.
3. **Coarse search.** Try every 0.1 BPM within ±3% of the guess.
4. **Fine search.** Try every 0.005 BPM around the coarse winner.
5. **Parabolic interpolation.** Fit a curve through the best score and its two neighbours and take its peak. That's more precise than the step size.
6. **Beat position.** Add the arrows up once more at the winning tempo (see below). The *length* of the total arrow was the score; its *direction* (`np.angle`, the "phase") says where inside a beat the hits land. Converted to seconds, that's `beat_offset`, so every beat is at `beat_offset + n × 60 / bpm`. The bass MIDI uses it to snap notes to the right grid. On test tracks it was within 5–27 ms.

`_grid_fit` scores one candidate tempo. Imagine an arrow spinning once per beat. At every moment there's a hit, note which way the arrow points, and add all those directions up. If the hits follow this tempo's grid, they all point the same way and add up to a long arrow, which is a high score. If not, they point everywhere and cancel out.

In code, the arrow is `np.exp(-2j * np.pi * k * beats_per_sec * times)`. That's a complex number (`j` is the imaginary unit) used as a direction. `arrows @ onset` (`@` means matrix multiplication) adds up every hit, weighted by its loudness, for 32 candidates at once. `k = 1, 2, 4` also checks the 8th- and 16th-note grids. Mathematically this is a **Fourier transform** at one frequency, the same idea that is behind MP3 compression, equalizers and spectrograms.

Why is it better than before? The old method found individual beats and fitted a line through them. In breakdowns without drums, the beat finder loses its place, and one half-beat jump tilted the whole line by about 1 BPM. The grid fit uses every hit in the song at once, so a breakdown simply adds nothing.

`format_bpm` shows `128` instead of `128.0` when the result is within 0.05 of a whole number, because most produced music uses whole BPMs. `analyze` returns both the friendly `bpm` and the exact `bpm_precise`, plus `beat_offset`, for the MIDI grid.

**Key: `key_scores` and `choose_key`**

`key_scores` averages the chromagram over the song (12 numbers: how much each note is used). It compares that with the profile rotated to each of 12 roots × 2 modes, using **correlation** (1.0 = identical shape), and returns all 24 scores sorted.

`choose_key` thinks like a musician. C major and A minor use the same notes, so the note scores alone can't tell them apart. It ranks keys by three things in order:
1. `diatonic_fit`: how much of the song's chords belong to the key.
2. `tonic_evidence`: how much the song sits on the key's home chord (and starts the loop on it).
3. The note score.

`max(scores, key=rank)` means "the item for which `rank(item)` is largest". Python compares the returned tuples element by element, which gives exactly that priority order.

**`analyze`: putting it together**

```python
y, sr = librosa.load(path, sr=22050, mono=True)
bpm, beat_offset = detect_bpm(y, sr)
y_harmonic = librosa.effects.harmonic(y)
chroma_full = librosa.feature.chroma_cqt(y=y_harmonic, ...)
chroma_high = librosa.feature.chroma_cqt(y=y_harmonic, ..., fmin=librosa.note_to_hz("C3"), n_octaves=5)
_tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop, bpm=bpm)
segments, loop = detect_chords(chroma_high, beat_frames)
key_root, key_mode, key_confidence = choose_key(key_scores(chroma_full), segments, loop)
progression = describe_progression(segments, loop, key_root, key_mode)
return {...}
```

- `y` is the audio as numbers and `sr` is the *sample rate* (numbers per second).
- `effects.harmonic` removes the drums (HPSS: harmonic/percussive source separation).
- A **chromagram** is a grid of 12 rows (C … B) by time: how strong each note is at each moment, with all octaves folded together.
- We make two chromagrams. The **full** one includes the bass, which is useful for the key. The **high** one starts at C3, because bass overtones make minor chords look major. We found that out from a failing test.
- `beat_track(..., bpm=bpm)` places beats using the tempo we already know, so chords can be judged one beat at a time.
- `_tempo` with an underscore means "I receive this value but don't use it".

**Try it:** run `uv run analyzer.py "path\to\a\song.mp3"` on a track whose BPM and key you know.

---

## 4. `chords.py`: chords, loops and degrees

**What it is:** it turns the chromagram into a chord progression like `1 – 6 – 4 – 5`.

**Walkthrough**

**Spelling notes.** `NOTE_NAMES` and `FLAT_NAMES` are the two ways to spell notes. `note_name` picks flats in flat keys (F minor uses B♭, not A#), and `key_name` turns `(10, "minor")` into `"Bb minor"`. `MAJOR_DEGREES` and `MINOR_DEGREES` map "semitones above the tonic" to a degree label, with ♭/♯ for notes outside the scale.

**`_chord_templates()`.** It builds 24 fingerprints, each a list of 12 numbers. C major = C, E, G → positions 0, 4, 7 set to 1; the root gets +0.5 because it matters most. They're normalized to length 1 so they compare fairly. It runs once when the file loads, and the results are stored in `CHORD_NAMES`, `CHORD_ROOTS`, `CHORD_IS_MINOR` and `TEMPLATES`.

**`_chords_per_beat(chroma, beat_frames)`**
1. `librosa.util.sync` takes the median note strengths inside each beat, giving one column per beat.
2. `TEMPLATES @ normed` compares every chord with every beat in one matrix multiplication (**cosine similarity**: 1.0 = identical shape).
3. **Softmax** (`np.exp(25 * ...)` then divide by the sum) turns the scores into probabilities that add up to 1.
4. **Viterbi** (`viterbi_discriminative`) finds the most likely chord *path* through the song when changing chord "costs" something (`transition_loop(..., 0.8)`: 80% chance of staying each beat). That stops chords flickering on every beat. Viterbi is a classic algorithm also used in speech recognition and phone networks.
5. Nearly silent beats become `-1`, meaning no chord.

**`_merge`** turns `C C C C Am Am G Am Am` into `[(C,4), (Am,5)]`. It joins repeats, drops chords shorter than 2 beats (usually passing notes or mistakes), then re-joins neighbours that became equal.

**`_find_loop(seq)`** finds the repeating loop. If a song loops every *n* chords, each chord equals the chord *n* positions earlier, so for n = 2 … 8 it measures how often that's true. A longer loop must be clearly better to win, because an 8-chord window also "matches" a 4-chord loop. Then it takes the most common window of that length and rotates it to start where it first appears in the song. (C-Am-F-G and Am-F-G-C are the same loop read from different starting chords.)

This replaced an earlier version that compared "how much of the song each pattern covers". That one was fragile: a 4-chord loop lost to a 3-chord one by a hair. Rewriting code after a test fails is normal.

**`DIATONIC`, `diatonic_fit`, `tonic_chord`, `tonic_evidence`** are the musician-style key evidence used by `analyzer.choose_key`. `DIATONIC` lists, as `(semitones, is_minor)` pairs, which chords naturally belong to major and minor keys.

**`detect_chords` and `describe_progression`** are the two public functions: find chords (no key needed), then describe them as degrees (key needed). They're split in two so the key choice can look at the chords in between.

**New ideas**
- **Matrix multiplication (`@`)** compares everything with everything in one step. It's also the core operation inside every neural network.
- **`Counter`** counts things: `Counter(["a","b","a"])` → `{"a": 2, "b": 1}`.
- **Tuples** (`(1, 2)`) are like lists that can't change. They can be used as dictionary keys and set members, which is why loops are stored as tuples.
- **List comprehensions:** `[c for c, _n in segments[:8]]` builds a list in one line.

**Try it:** change `transition_loop(len(CHORD_NAMES), 0.8)` to `0.5` and analyze a song. Chords will change more often. Try `0.95` too, then put it back.

---

## 5. `midi_extractor.py`: the AI model

**What it is:** it runs Spotify's basic-pitch neural network to turn audio into MIDI, either all notes or just the bassline.

**Walkthrough**

```python
logging.getLogger().setLevel(logging.ERROR)
from basic_pitch import ICASSP_2022_MODEL_PATH  # noqa: E402
from basic_pitch.inference import Model, predict
_model = Model(ICASSP_2022_MODEL_PATH)
```

- The logging line hides warnings about engines we skipped on purpose.
- `# noqa: E402` tells the code checker "yes, I know this import isn't at the top; it's deliberate".
- `Model(...)` loads the trained network (`nmp.onnx`) **once**, when the server starts. Loading is slow, and reusing it makes every request faster.

**What the model does.** basic-pitch was *trained*: Spotify showed it many hours of audio together with the correct notes, and it adjusted millions of internal numbers ("weights") until its guesses matched. Now, for every ~11 ms of new audio, it outputs a probability for each of 88 piano pitches. That's what "inference" means: using a trained model. Training needs huge data and big computers; inference runs on your laptop in seconds. At your practice you'll mostly do inference and *fine-tuning* (continuing training on your own data).

**`_run_model`** calls `predict` with our settings:
- `onset_threshold` and `frame_threshold` set how sure the model must be before a note counts.
- `minimum_note_length` ignores blips.
- `minimum_frequency` and `maximum_frequency` limit the range.

It returns the MIDI plus a list of notes: `(start, end, pitch, confidence, pitch_bends)`.

**`extract_full`** runs the model on everything and writes the MIDI.

**`extract_bass`** is the interesting one:
1. `_without_drums` removes drums with HPSS (`margin=2` removes more aggressively) and saves a temporary WAV. Without this, kick drums showed up as bass notes, which we saw in testing.
2. It runs the model limited to 30–250 Hz (`BASS_MIN_HZ`, `BASS_MAX_HZ`). 250 Hz is just below middle C, so chords and melodies stay out.
3. `_bassline` measures **conflict**. It builds a grid `conf[pitch, time]` (128 pitches × 10 ms slices) of how sure the model is, and counts the share of time where a note with a *different name* (not just another octave) was at least 70% as likely as the strongest one. A clear bassline has little conflict; a mess has lots.
4. `_last_note_priority` makes the line one note at a time, like a mono synth: a **new note cuts off the ringing one**.
   - The first version picked the *most confident* note every 10 ms instead. Low notes take the model a moment to recognize, so the old note kept "winning" and every new note started about a 1/16 late. Switching to the model's note *start* times fixed an 8th-note test from 97/144 to 144/144 correct notes.
   - Two safety rules: notes starting within 50 ms of each other keep the stronger one (the other is usually an overtone), and a new note under 80% of the ringing note's confidence is ignored as a ghost.
5. The verdict:
   - **none:** fewer than 4 notes, under 10% coverage, or faint and sparse. Nothing is saved.
   - **complex:** conflict over 60%, or average confidence under 0.3. Saved with a warning.
   - **clear:** everything else.

   These numbers were tuned on test tracks (clean basslines scored 0.2–0.4 conflict, the mess scored 0.98). If real songs disagree, these lines are where to adjust.
6. `_clean_bassline` turns the model's notes into a clean 18-bar part. Positions are now counted in **steps** of a 1/16 note (4 per beat, 16 per bar):
   1. `_snap_to_grid`: each start and end moves to the nearest 1/16 line, using `bpm_precise` and `beat_offset` from the analysis. Two notes on the same step keep the longer one, and a note running into the next is cut.
   2. `_drop_high_ghosts`: removes notes more than 12 semitones above the bassline's usual pitch (the median, weighted by note length). Those are overtones, like the D#4 in a FL Studio piano roll that sat over a D3 bassline.
   3. `_take_bars`: keeps `BASS_BARS` (18) bars, starting on the beat where the bass comes in.
   4. `_to_roll`: converts the notes to a **piano roll**, two arrays with one slot per step: `pitch[i]` (which note, or -1 for silence) and `start[i]` (does a note begin here?). Most of the clean-up is easier on this form.
   5. `_loop_length`: finds how often the bassline repeats (1, 2, 4 or 8 bars), the same "compare with itself shifted" idea as the chord loop.
   6. `_vote_note_edges`: at each step, looks at the same spot in every *other* repetition (`_repetitions`). If most of them play a note that's right next to this step, this edge was one step off, so it moves.
   7. `_vote_note_starts`: wherever the same pitch continues, should a new note start here? It asks the other repetitions. "Mostly no" means the model chopped a long note, so the pieces are joined (D3 D3 D3 → one D3). "Mostly yes" means a real repeated note, which is kept. The trick works because the model's mistakes are usually random (a split in loop 2, not in loops 1, 3 and 4), while the real part is the same every time.
   8. `_join_fragments`: the fallback when nothing repeats, which joins 1/16 slivers glued to a same-pitch note.
   9. `_from_roll`: turns the piano roll back into notes.
7. `_write_bass_midi` writes the file with `pretty_midi`: 480 ticks per beat (the DAW standard), a 4/4 time signature, instrument 33 (electric bass), and velocity 100 for every note. A text marker at the very end makes the file exactly 18 bars long even if the last note ends earlier.
8. The message says where the 18 bars came from (`_mmss` turns 75.3 into `"1:15"`) and how often the bass repeats.

**Test results:**

| Test bassline | Exactly right |
|---|---|
| Pop (held notes, repeats) | 36/36 notes |
| Messy pop | 36/36 |
| 8th notes | 144/144 |
| Pumping 8ths on F1 (43 Hz) | 122/144 |

The last one fails in *every* repetition at the same spots, because the model makes the same mistake on identical audio, so voting can't help. That's an honest limit of the approach.

**New ideas**
- **Boolean masks:** `conf[pitch, a:b][better] = c` only changes the positions where `better` is `True`. That's NumPy's way of saying "where this is true, do that" without a loop.
- **Slicing:** `array[a:b]` takes positions a up to (not including) b.
- **Thresholds and heuristics:** many real-world AI products are a model *plus* hand-tuned rules around it, exactly like this.

- **Majority vote / ensembling:** combining several imperfect guesses to get a better one is a core machine-learning idea. Here the "guesses" are the repetitions of the loop.
- **Piano roll as arrays:** the same music in a different shape (notes ↔ step arrays) makes some problems much easier. Choosing a good representation is half of most AI work.

**Try it:** change `BASS_BARS = 18` to `8` and extract a bassline: you get an 8-bar file. Then in `_run_model`, change `onset_threshold=0.5` to `0.3`, extract a full MIDI, and compare the note count with what you got before. Put both back afterwards.

---

## 5b. `converter.py`: video → MP3

**What it is:** it pulls the audio out of a video and saves it as an MP3, using **ffmpeg**.

**Walkthrough**

ffmpeg is a separate *program* (not a Python library) that nearly every media app uses under the hood. The `imageio-ffmpeg` package downloads a ready-made copy, and `imageio_ffmpeg.get_ffmpeg_exe()` tells us where it is.

```python
command = [ffmpeg, "-y", "-i", input_path, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", output_path]
result = subprocess.run(command, capture_output=True, text=True)
```

**`subprocess.run`** starts another program, exactly as if you had typed the command in a terminal. Each word is a separate list item, which is safer than one long string, because spaces in filenames can't break it.

- `-i`: the input file.
- `-vn`: "no video".
- `-c:a libmp3lame`: the MP3 encoder.
- `-b:a 320k`: the bitrate (the highest standard MP3 quality).
- `capture_output=True` collects what ffmpeg prints, so we can read its error messages.

A program's **return code** is 0 for success and anything else for failure. On failure we look in ffmpeg's messages: `"does not contain any stream"` means the video has no sound, which becomes a clear `ConversionError("This file has no audio track.")`.

`# fmt: skip` tells the code formatter to leave the list as it is, one option per line with a comment, rather than squashing it into one line.

**Try it:** `uv run converter.py "some video.mp4" test.mp3`, then change `"320k"` to `"128k"` and compare the file sizes.

---

## 6. `history.py`: the database

**What it is:** it remembers every song and MIDI in an SQLite database file, `data/beatscan.db`.

**Walkthrough**

```python
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
```

`__file__` is this file's own path, so `data/` always lands next to the code, no matter which folder you start the server from. `os.path.join` glues path parts with the right slash for your system.

**`_connect()`** opens the database:
- `row_factory = sqlite3.Row` lets us write `row["bpm"]` instead of `row[3]`.
- `PRAGMA foreign_keys = ON` makes SQLite enforce links between tables.

**`init_db()`** creates the tables with **SQL**, the language databases understand:

```sql
CREATE TABLE IF NOT EXISTS songs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,   -- unique number per song, given automatically
    filename TEXT NOT NULL,                 -- NOT NULL = must have a value
    ...
);
CREATE TABLE IF NOT EXISTS midis (
    song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    ...
    UNIQUE (song_id, kind)
);
```

- `REFERENCES songs(id)` is a **foreign key**: each MIDI belongs to a song.
- `ON DELETE CASCADE` means that deleting a song automatically deletes its MIDI rows.
- `UNIQUE (song_id, kind)` allows only one bass MIDI and one full MIDI per song.

`with _connect() as conn:` saves the changes automatically if everything in the block succeeds, and undoes them if something fails. That's called a **transaction**.

**`save_song`** first checks whether this file (same name and length) is already in history. If so it runs `UPDATE`; if not, `INSERT`. Note the `?` placeholders:

```python
conn.execute("SELECT id FROM songs WHERE filename = ? AND duration = ?", (filename, duration))
```

Never build SQL by pasting values into the text, like `f"... WHERE filename = '{filename}'"`. A filename containing `'` would break it, and a crafted one could run its own SQL commands. That's called **SQL injection**, one of the most common security bugs in the world. The `?` placeholders make sqlite3 insert values safely.

**`save_midi`** uses `INSERT ... ON CONFLICT ... DO UPDATE` (an "upsert"): add the row, or update it if this song already has that kind of MIDI.

**`get_midi`** uses a **`JOIN`**, which combines rows from two tables: the MIDI row plus its song's filename, to build a download name like `Track (bass).mid`.

**`list_history`** reads all songs and all MIDIs, groups the MIDIs by song in a dictionary, and returns plain dictionaries that `jsonify` can send.

**`top_progressions`** uses SQL to count:

```sql
SELECT degrees, COUNT(*) AS count FROM songs
WHERE degrees IS NOT NULL AND is_loop = 1
GROUP BY degrees ORDER BY count DESC LIMIT ?
```

"Group the songs by progression, count each group, and show the biggest groups first". Databases are very good at this kind of question.

**`delete_song`** removes the database row first, so history is correct even if a file can't be removed, then deletes the MIDI files and ignores "file not found" and "file in use".

**Try it:** install the VS Code extension "SQLite Viewer", then open `data/beatscan.db` to see your tables as spreadsheets.

---

## 7. `templates/index.html`: the page's structure

**What it is:** the page's skeleton: what's on it, but not how it looks or behaves.

**Walkthrough**

HTML is made of **tags**: `<p>` paragraph, `<h1>` heading, `<button>`, `<section>`, `<ul>`/`<li>` list. Things to notice:
- `id="bpm"` gives an element a unique name, so `script.js` can find it and fill it in.
- `class="card"` gives a style name, which many elements can share. `style.css` decides what "card" looks like.
- `hidden` hides an element until the script removes it (the results start hidden).
- `<label for="file-input">` around the drop zone means clicking anywhere on it opens the hidden file picker.
- `data-kind="bass"` is custom data on a button. The script reads it as `button.dataset.kind`.
- `<input type="checkbox" checked>` is the "Analyze right after converting" box. `checked` means ticked by default.
- `accept=".mp4,.mov,..."` on a file input limits what the file picker shows. It's only a convenience; the server checks the type again, because a browser can be told anything.
- `{{ url_for('static', filename='style.css') }}` isn't HTML. It's **Jinja**, Flask's template language. Flask replaces it with the real address (`/static/style.css`) before sending the page.
- The `<script>` tag is at the end, so the page's elements exist before the script looks for them.

---

## 8. `static/style.css`: how it looks

**What it is:** the colors, sizes and layout.

**Walkthrough**

```css
:root { --bg: #0f1115; --accent: #7c5cff; ... }
body  { background: var(--bg); }
```

`--bg` is a **CSS variable**. All colors are defined once at the top, and the rest of the file uses `var(--bg)`, so you can retheme the page by changing a few lines.

The **selectors** decide which elements a rule applies to:
- `#results` matches the element with `id="results"`.
- `.card` and `.dropzone` match every element with that class. Both drop zones share the `.dropzone` style; the converter's adds `.compact` for less padding.
- `.dropzone:hover` applies only while the mouse is over it.
- `#results[hidden]` applies only while it has the `hidden` attribute.

There are two layout tools:
- **Flexbox** (`display: flex`) lines things up in a row or column (the history rows).
- **Grid** (`display: grid; grid-template-columns: repeat(3, 1fr)`) makes columns. `1fr` means "one share of the free space", so 3 equal columns.

`@media (max-width: 480px) { ... }` contains rules that apply only on narrow screens (phones): the 3 metric cards stack into 1 column.

`.status-clear`, `.status-complex` and `.status-none` color the bass verdict green, amber and red. The script adds those class names based on the server's answer.

**Try it:** change `--accent: #7c5cff;` to `--accent: #ff5c8a;` and refresh the page (Ctrl+Shift+R).

---

## 9. `static/script.js`: what happens when you click

**What it is:** JavaScript that runs in the browser. It sends files to the server, shows the answers and draws the history.

**Walkthrough**

```js
const $ = (id) => document.getElementById(id);
let currentFile = null;
let currentSong = null;
```

- `(id) => ...` is an **arrow function**, a short way to write a function. `$` is now a nickname for "find element by id".
- `const` is a name that won't be reassigned; `let` is one that will.
- **The DOM** (Document Object Model) is the browser's live version of the HTML. Changing it with JavaScript changes the page instantly.

**Events.** `element.addEventListener("click", function)` means "when this happens, run that". We listen for:
- `change`: a file was picked.
- `dragover`, `dragleave`, `drop`: drag-and-drop. `e.preventDefault()` stops the browser's default of opening the dropped file.
- `click`: on the MIDI, half/double, convert and Delete buttons.

**`setupDropzone(zone, input, onFile)`** wires up one drop zone, and it's used twice. It takes a **function as an argument** (`onFile`) that says what to do with the file:
- **Top box:** `isVideo(file) ? convertVideo(file, true) : uploadAndAnalyze(file)`. A video is converted first, then analyzed.
- **Converter box:** `convertVideo(file, $("auto-analyze").checked)`. It analyzes afterwards only if the checkbox is ticked.

Passing behaviour into a function like this avoids writing the same drag-and-drop code twice.

**`uploadAndAnalyze(file)`**

```js
async function uploadAndAnalyze(file) {
  const formData = new FormData();
  formData.append("audio", file);
  const response = await fetch("/analyze", { method: "POST", body: formData });
  const data = await response.json();
  if (!response.ok) { ...show error...; return; }
  currentSong = { id: data.song_id, bpm: data.bpm, bpmPrecise: data.bpm_precise, beatOffset: data.beat_offset };
  showResults(data);
  loadHistory();
}
```

- `fetch` sends a request to our server; this is the browser half of `@app.route("/analyze")`.
- Analysis takes seconds, so `fetch` doesn't block. `await` means "pause *this function* until the answer arrives, while the page stays responsive". A function using `await` must be marked `async`.
- `FormData` packs the file like an HTML form would. The name `"audio"` is what `request.files.get("audio")` reads on the Python side.
- `{ id: ..., bpm: ... }` is a JavaScript **object**, the cousin of a Python dictionary.

**`showResults(data)`** puts the values into the page with `$("bpm").textContent = data.bpm`. A **ternary**, `p.is_loop ? "A" : "B"`, means "if is_loop then A, else B".

**`showBpm`, `changeTempo(factor)`, `formatBpm`** handle half/double time. Clicking *half* calls `changeTempo(0.5)`, which multiplies the tempo, redraws, and tells the server with `fetch(..., { method: "POST", body: JSON.stringify({ bpm }) })`. `JSON.stringify` turns a JavaScript object into JSON text, the opposite of `response.json()`. `.then(loadHistory)` means "when that's done, reload the history", the older way of writing what `await` does.

**`extractMidi(kind)`** disables both buttons (so you can't start two at once), sends the same file plus `song_id`, `bpm`, `bpm_precise` and `beat_offset` to `/extract/bass` or `/extract/full`, then shows the message. `` `status-${data.status}` `` is a **template literal** (JavaScript's f-string), which gives the colored CSS class. If there's a `download_url`, `download()` "clicks" an invisible link to it. `finally` re-enables the buttons whatever happened.

**`convertVideo(file, analyzeAfter)`** sends the video to `/convert`. The answer is the MP3 itself, received as a **Blob** (a chunk of raw file data). Then:
- `new File([blob], name)` wraps it so it behaves exactly like a file you picked, and that's why `uploadAndAnalyze(convertedMp3)` just works on it.
- `URL.createObjectURL(blob)` makes a temporary in-browser address for the **Download MP3** link. `revokeObjectURL` frees the previous one, so memory doesn't pile up.
- `window.scrollTo({ top: 0, behavior: "smooth" })` scrolls up to the results when the analysis starts.

**`loadHistory`, `renderTopProgressions`, `renderHistory`** fetch `/history` and build the list element by element with `el(tag, className, text)`. `replaceChildren()` empties a container before redrawing it.

**Why `textContent` and never `innerHTML`?** Filenames come from users. `innerHTML` treats text as HTML, so a file named `<img src=x onerror=alert(1)>.mp3` would *run code* in your page. That's called **XSS** (cross-site scripting). `textContent` always shows text as text. It's the browser-side cousin of the SQL injection rule.

**`deleteSong`** asks with `confirm()`, sends `fetch(..., { method: "DELETE" })`, and redraws.

**Helpers:**
- `formatDegrees("1-6-4-5")` → `"1 – 6 – 4 – 5"`.
- `formatTime(245.3)` → `"4:05"`. `padStart(2, "0")` turns `5` into `05`.

The last line, `loadHistory();`, runs once when the page opens.

**Try it:** press F12 in the browser and open the **Console** tab. Type `$("bpm").textContent = "999"` and watch the page change. That's the DOM. Then open the **Network** tab and analyze a song to see the `/analyze` request and its JSON response.

---

## 10. The small files

- **`.gitignore`** lists what git must never upload:
  - `.venv/`: huge, and rebuilt by `uv`.
  - `__pycache__/`: Python's speed-up cache.
  - `data/`: your personal history.
  - Audio files: so you don't publish music by accident.
- **`.python-version`** tells `uv` to use Python 3.13.
- **`uv.lock`** holds exact library versions (see section 1). Commit it, never edit it.
- **`README.md`** is the project's front page on GitHub: what it does and how to run it.

---

## 11. How we know it works: testing

None of the numbers in this project are guesses. While building it, we:
1. **Generated test songs with known answers**: drum loops at 123.4 BPM, chord loops like Fm–B♭m–D♭–E♭, basslines with a known note pattern.
2. **Ran the code on them** and compared its output with the truth.
3. **Fixed what failed**: the BPM breakdown problem, the 3-vs-4 chord loop bug, minor chords heard as major, kicks heard as bass, the Windows file lock.

That loop (make a test where you know the answer, measure, fix, measure again) is how real AI engineering works, and it's the most valuable habit to take to your practice. The test scripts lived in a temporary folder. A good next learning step is to add a `tests/` folder with **pytest** so they're part of the project.

---

## Glossary

| Word | Meaning |
|---|---|
| **API / route** | An address the server answers, like `/analyze` |
| **JSON** | A text format for data: `{"bpm": 128}` |
| **HTTP method** | GET (fetch), POST (send), DELETE (remove) |
| **Status code** | 200 OK, 400 bad request, 404 not found, 500 server error |
| **Sample rate** | Audio numbers per second (22,050 here) |
| **Onset** | A moment where sound suddenly starts or gets louder |
| **Chromagram** | Strength of each of the 12 notes over time |
| **HPSS** | Splitting audio into harmonic (notes) and percussive (drums) parts |
| **Neural network / model** | A function with millions of learned numbers, trained on examples |
| **Inference** | Using a trained model on new data |
| **ONNX** | A standard file format for trained models |
| **Threshold** | The cut-off where "maybe" becomes "yes" |
| **Softmax** | Turns scores into probabilities that add up to 1 |
| **Viterbi** | Finds the most likely path through a sequence of guesses |
| **SQL / SQLite** | The database language / a database stored in one file |
| **SQL injection, XSS** | Security bugs from treating user text as code |
