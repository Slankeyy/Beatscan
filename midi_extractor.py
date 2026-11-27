"""
midi_extractor.py — turns audio into MIDI notes using an AI model.

We use Spotify's "basic-pitch": a small neural network trained on lots of
music to answer one question for every tiny slice of time:
"which notes (pitches) are sounding right now?"
It can hear several notes at once (chords), not just a single melody.

The model file itself (nmp.onnx) comes inside the basic-pitch package.
".onnx" is a standard format for trained AI models; "onnxruntime" is the
engine that runs it — no TensorFlow needed.

Two modes:
  extract_full(...)  every note the model hears
  extract_bass(...)  only the bassline, cleaned up to one note at a time,
                     plus a verdict: is the bassline clear, complex, or absent?
"""

import logging
import os
import tempfile

import librosa
import numpy as np
import pretty_midi
import soundfile as sf

# basic-pitch prints warnings about engines we chose not to install
# (TensorFlow, CoreML, TFLite). Hide them — they're not a problem.
logging.getLogger().setLevel(logging.ERROR)

from basic_pitch import ICASSP_2022_MODEL_PATH  # noqa: E402
from basic_pitch.inference import Model, predict  # noqa: E402

# Load the neural network once, when the server starts — not on every
# request. Loading takes a moment; reusing it makes each request faster.
_model = Model(ICASSP_2022_MODEL_PATH)

# Bass range: from ~30 Hz (a low B on a 5-string bass, deep 808s) up to
# ~250 Hz (B3). Middle C (261 Hz) and above is chords/melody, not bass.
BASS_MIN_HZ = 30
BASS_MAX_HZ = 250

# General MIDI instrument numbers (counted from 0): 0 = piano, 33 = bass.
PIANO, ELECTRIC_BASS = 0, 33


def _run_model(audio_path, bpm, min_hz=None, max_hz=None):
    """
    Run the neural network. Returns (pretty_midi object, list of notes).
    Each note is (start_seconds, end_seconds, midi_pitch, confidence, bends).
    """
    _model_output, midi, notes = predict(
        audio_path,
        _model,
        midi_tempo=bpm,
        # How sure the model must be before it counts a note (0..1).
        # Higher = fewer, cleaner notes; lower = catches quiet notes too.
        onset_threshold=0.5,
        frame_threshold=0.3,
        minimum_note_length=100,  # milliseconds; ignore tiny blips
        minimum_frequency=min_hz,
        maximum_frequency=max_hz,
    )
    return midi, notes


def extract_full(audio_path, midi_path, bpm=120.0, **_unused):
    # **_unused accepts (and ignores) extra settings that only the bass
    # extractor needs, so app.py can call both the same way.
    """Every note the model hears -> midi_path. Returns a result dict."""
    midi, notes = _run_model(audio_path, bpm)
    midi.write(midi_path)
    return {
        "status": "ok",
        "note_count": len(notes),
        "message": f"Found {len(notes)} notes.",
    }


# ------------------------------------------------------------- Bass ----


STEP = 0.01  # we look at the notes in 10 ms slices


def _bassline(notes):
    """
    Turn the model's (overlapping) low notes into a one-note-at-a-time
    bassline: in every 10 ms slice, keep the note the model is most sure of.

    Returns (line, conflict):
      line     = [(start, end, pitch, confidence), ...]
      conflict = share of the time (0..1) where a DIFFERENT note (not just
                 the same note in another octave) was almost as likely.
                 High conflict = the bass is ambiguous or complex.
    """
    end = max(n[1] for n in notes)
    slices = int(end / STEP) + 1

    # A grid: one row per MIDI pitch (0-127), one column per 10 ms slice.
    # conf[p, t] = how sure the model is that pitch p sounds at time t.
    # owner[p, t] = which note that was (so repeated notes stay separate).
    conf = np.zeros((128, slices))
    owner = -np.ones((128, slices), dtype=int)
    for i, (start, stop, pitch, c, _bends) in enumerate(notes):
        a, b = int(start / STEP), int(stop / STEP)
        better = conf[pitch, a:b] < c
        conf[pitch, a:b][better] = c
        owner[pitch, a:b][better] = i

    best_pitch = conf.argmax(axis=0)  # most likely pitch in each slice
    best_conf = conf.max(axis=0)
    voiced = best_conf > 0

    # Conflict: strongest competitor whose note NAME differs (C vs E, but
    # not C2 vs C3 — octaves are the same note and often both show up).
    pitch_class = np.arange(128) % 12
    same_name = pitch_class[:, None] == pitch_class[best_pitch][None, :]
    rival = np.where(same_name, 0.0, conf).max(axis=0)
    conflicted = voiced & (rival >= 0.7 * best_conf)
    conflict = conflicted.sum() / max(voiced.sum(), 1)

    return _last_note_priority(notes), float(conflict)


def _last_note_priority(notes):
    """
    Build a one-note-at-a-time line the way a mono synth plays:
    a NEW note cuts off the one that's still ringing ("last-note priority").
    The model's note START times are accurate; the moment it stops being
    sure about the old note is late (low notes take time to measure).

    Two safety rules:
      - notes starting together (within 50 ms) -> keep the most confident
        (the other is usually an overtone)
      - a new note much weaker than the ringing one (< 80% confidence) is
        ignored — usually a ghost the model heard, not a real attack
    """
    line = []
    for start, stop, pitch, conf, _bends in sorted(notes, key=lambda n: (n[0], -n[3])):
        current = line[-1] if line else None
        if current and start < current[1]:  # overlaps the ringing note
            if start - current[0] < 0.05:
                if conf > current[3]:
                    current[1:4] = [max(stop, current[1]), int(pitch), float(conf)]
                continue
            if conf < 0.8 * current[3]:
                continue
            current[1] = start  # the new note cuts the old one
        line.append([start, stop, int(pitch), float(conf)])
    return [tuple(n) for n in line if n[1] - n[0] >= 0.06]  # skip blips < 60 ms


def _without_drums(audio_path):
    """
    Save a copy of the audio with the drums removed (harmonic part only).
    Kick drums are low and "boomy" — the model would hear them as bass notes.
    Returns the path of the new temporary .wav file (caller deletes it).
    """
    y, sr = librosa.load(audio_path, sr=22050, mono=True)
    harmonic = librosa.effects.harmonic(y, margin=2)  # margin=2: remove more drums
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    sf.write(path, harmonic, sr)
    return path, len(y) / sr


# ------------------------------------------------ Bass: clean on a grid ----
#
# The model's notes are in seconds and a bit messy: slightly early/late,
# and a long note is sometimes chopped into pieces (D3 D3 D3 instead of one
# D3). Here we turn them into clean MIDI a producer would write by hand.
# Positions are counted in "steps" of a 1/16 note: 4 steps = 1 beat,
# 16 steps = 1 bar (4/4 time).

BASS_BARS = 18  # length of the bass MIDI file
STEPS_PER_BEAT = 4
STEPS_PER_BAR = 16


def _snap_to_grid(line, bpm, beat_offset):
    """Move every note's start and end to the nearest 1/16 line."""
    step_seconds = 60.0 / bpm / STEPS_PER_BEAT
    notes = []
    for start, stop, pitch, conf in line:
        s = round((start - beat_offset) / step_seconds)
        e = round((stop - beat_offset) / step_seconds)
        if e <= s:  # shorter than one step after snapping
            if stop - start < step_seconds / 2:
                continue  # a blip — drop it
            e = s + 1
        notes.append([s, e, pitch, conf])

    # Two notes on the same step: keep the longer (then the surer) one.
    # A note running into the next one: cut it where the next starts.
    notes.sort()
    clean = []
    for note in notes:
        if clean and note[0] == clean[-1][0]:
            if (note[1] - note[0], note[3]) > (clean[-1][1] - clean[-1][0], clean[-1][3]):
                clean[-1] = note
            continue
        if clean and clean[-1][1] > note[0]:
            clean[-1][1] = note[0]
        clean.append(note)
    return clean


def _drop_high_ghosts(notes):
    """
    Remove notes more than an octave above where the bassline usually sits.
    Those are almost always overtones the model heard, not bass notes.
    """
    pitches = np.array([n[2] for n in notes])
    lengths = np.array([n[1] - n[0] for n in notes])
    usual = np.median(np.repeat(pitches, lengths))  # median weighted by length
    return [n for n in notes if n[2] <= usual + 12]


def _take_bars(notes, bars):
    """
    Keep `bars` bars, starting at the beat where the bass comes in.
    Returns (notes shifted so that bar 1 starts at step 0, start step).
    """
    first = notes[0][0]
    start = int(np.floor(first / STEPS_PER_BEAT + 0.5)) * STEPS_PER_BEAT  # nearest beat
    end = start + bars * STEPS_PER_BAR
    kept = []
    for s, e, pitch, conf in notes:
        s, e = max(s, start), min(e, end)
        if e > s:
            kept.append([s - start, e - start, pitch, conf])
    return kept, start


def _to_roll(notes, total):
    """
    Notes -> two arrays with one slot per 1/16 step (like a piano roll):
      pitch[i] = which note sounds at step i (-1 = silence)
      start[i] = True if a note begins at step i
    """
    pitch = -np.ones(total, dtype=int)
    start = np.zeros(total, dtype=bool)
    for s, e, p, _conf in notes:
        pitch[s:e] = p
        start[s] = True
    return pitch, start


def _from_roll(pitch, start):
    """The opposite of _to_roll: piano-roll arrays -> [(start, end, pitch)]."""
    notes, i = [], 0
    while i < len(pitch):
        if pitch[i] < 0:
            i += 1
            continue
        j = i + 1
        while j < len(pitch) and pitch[j] == pitch[i] and not start[j]:
            j += 1
        notes.append((i, j, int(pitch[i])))
        i = j
    return notes


def _loop_length(pitch):
    """
    How many steps until the bassline repeats (1, 2, 4 or 8 bars)?
    Same idea as the chord loop: compare the line with itself shifted.
    Returns the length in steps, or None if it doesn't really repeat.
    """
    best, best_match = None, 0.0
    for bars in (1, 2, 4, 8):
        length = bars * STEPS_PER_BAR
        if len(pitch) < 2 * length:
            break
        match = np.mean(pitch[length:] == pitch[:-length])
        if match > best_match + 0.05:  # longer loops must be clearly better
            best, best_match = length, match
    return best if best_match >= 0.6 else None


def _repetitions(i, loop, total):
    """The same spot as step i in every OTHER repetition of the loop."""
    return [j for j in range(i % loop, total, loop) if j != i]


def _vote_note_edges(pitch, loop):
    """
    Fix note edges that are one step off, by majority vote.

    If at step i most other repetitions of the loop play note X, and X is
    the note right next to step i, then this repetition's note simply
    started/ended one 1/16 too early or late — move the edge.
    It only ever moves an edge by one step, so real fills (a different note
    in the middle of a bar) are kept.
    """
    fixed = pitch.copy()
    for i in range(len(pitch)):
        others = pitch[_repetitions(i, loop, len(pitch))]
        if len(others) < 2:
            continue
        values, counts = np.unique(others, return_counts=True)
        if counts.max() * 2 <= len(others):
            continue  # no clear majority
        majority = values[counts.argmax()]
        neighbours = pitch[max(i - 1, 0) : i + 2]
        if pitch[i] != majority and majority in neighbours:
            fixed[i] = majority
    return fixed


def _vote_note_starts(pitch, start, loop):
    """
    Decide "one long note or two repeated notes?" by majority vote.

    Wherever the same pitch continues from one step to the next, we look
    at the same spot in every other repetition of the loop. If most of them
    start a new note there, it's a real repeated note; if most of them just
    hold the note, it was the model chopping a long note — so we join it.
    """
    voted = start.copy()
    for i in range(1, len(pitch)):
        if pitch[i] < 0 or pitch[i - 1] != pitch[i]:
            continue  # silence, or the pitch changes: always a new note
        others = [
            j
            for j in _repetitions(i, loop, len(pitch))
            if j > 0 and pitch[j] == pitch[i] and pitch[j - 1] == pitch[i]
        ]
        if len(others) < 2:
            continue  # not enough evidence — leave it as the model heard it
        votes = sum(bool(start[j]) for j in others)
        if votes * 2 > len(others):
            voted[i] = True
        elif votes * 2 < len(others):
            voted[i] = False
    return voted


def _join_fragments(pitch, start):
    """
    Fallback when there's no loop to vote with: a 1/16 sliver glued to a
    note of the same pitch is almost always a chopped note — join it.
    """
    joined = start.copy()
    notes = _from_roll(pitch, start)
    for (s1, e1, p1), (s2, e2, p2) in zip(notes, notes[1:]):
        if p1 == p2 and e1 == s2 and min(e1 - s1, e2 - s2) <= 1:
            joined[s2] = False
    return joined


def _clean_bassline(line, bpm, beat_offset, bars=BASS_BARS):
    """
    All the clean-up steps in order. Returns (notes in steps, info dict).
    """
    notes = _snap_to_grid(line, bpm, beat_offset)
    notes = _drop_high_ghosts(notes) if notes else notes
    if not notes:
        return [], {}
    notes, start_step = _take_bars(notes, bars)

    pitch, start = _to_roll(notes, bars * STEPS_PER_BAR)
    loop = _loop_length(pitch)
    if loop:
        pitch = _vote_note_edges(pitch, loop)
        # Wherever the pitch now changes, a new note must start there.
        changes = np.flatnonzero((pitch >= 0) & (np.diff(pitch, prepend=-1) != 0))
        start[changes] = True
        start = _vote_note_starts(pitch, start, loop)
    else:
        start = _join_fragments(pitch, start)

    info = {
        "start_seconds": beat_offset + start_step * 60.0 / bpm / STEPS_PER_BEAT,
        "loop_bars": loop // STEPS_PER_BAR if loop else None,
    }
    return _from_roll(pitch, start), info


def _write_bass_midi(notes, tempo, midi_path, bars=BASS_BARS):
    """Write grid notes to a .mid file that is exactly `bars` bars long."""
    step_seconds = 60.0 / tempo / STEPS_PER_BEAT
    # 480 ticks per beat is the standard resolution DAWs use.
    midi = pretty_midi.PrettyMIDI(resolution=480, initial_tempo=tempo)
    midi.time_signature_changes.append(pretty_midi.TimeSignature(4, 4, 0))
    bass = pretty_midi.Instrument(program=ELECTRIC_BASS, name="Bass")
    for s, e, pitch in notes:
        bass.notes.append(pretty_midi.Note(100, pitch, s * step_seconds, e * step_seconds))
    midi.instruments.append(bass)
    # A text marker at the very end makes the file exactly `bars` long,
    # even if the last note ends earlier.
    midi.text_events.append(pretty_midi.Text("end", bars * STEPS_PER_BAR * step_seconds))
    midi.write(midi_path)


def extract_bass(audio_path, midi_path, bpm=120.0, bpm_precise=None, beat_offset=None):
    """
    Bassline -> an 18-bar MIDI file on a 1/16 grid. Returns a result dict
    with "status":
      "clear"   bassline found, should be accurate
      "complex" saved, but messy/uncertain — check it in your DAW
      "none"    no clear bassline — nothing saved

    bpm          the tempo written into the MIDI file (what you set in your DAW)
    bpm_precise  the exact tempo, used to line notes up with the beats
    beat_offset  where the first beat is, in seconds (from analyzer.py)
    """
    if bpm_precise is None or beat_offset is None:
        # Not given (e.g. run from the command line): measure them now.
        from analyzer import detect_bpm

        y, sr = librosa.load(audio_path, sr=22050, mono=True)
        bpm_precise, beat_offset = detect_bpm(y, sr)

    no_drums_path, duration = _without_drums(audio_path)
    try:
        _midi, raw = _run_model(no_drums_path, bpm, BASS_MIN_HZ, BASS_MAX_HZ)
    finally:
        os.remove(no_drums_path)

    line, conflict = _bassline(raw) if raw else ([], 0.0)
    coverage = sum(stop - start for start, stop, *_ in line) / max(duration, 1e-9)
    confidence = float(np.mean([n[3] for n in line])) if line else 0.0

    # Hardly any bass, or only a few faint notes -> no bassline.
    if len(line) < 4 or coverage < 0.1 or (confidence < 0.4 and coverage < 0.25):
        return {
            "status": "none",
            "note_count": 0,
            "message": "No clear bassline found in this track.",
        }

    notes, info = _clean_bassline(line, bpm_precise, beat_offset)
    if not notes:
        return {
            "status": "none",
            "note_count": 0,
            "message": "No clear bassline found in this track.",
        }
    _write_bass_midi(notes, bpm, midi_path)

    # A human-readable summary: where the 18 bars come from, and the loop.
    begin = info["start_seconds"]
    where = f"{BASS_BARS} bars from {_mmss(begin)}"
    if info["loop_bars"]:
        where += f", repeats every {info['loop_bars']} bar{'s' if info['loop_bars'] > 1 else ''}"

    complex_reasons = []
    # Tuned on test tracks: clean basslines scored 0.2-0.4, messy ones ~1.0.
    if conflict > 0.6:
        complex_reasons.append("several different low notes compete at once")
    if confidence < 0.3:
        complex_reasons.append("the model is unsure about many notes")

    if complex_reasons:
        return {
            "status": "complex",
            "note_count": len(notes),
            "message": "The bassline is complex or unclear ("
            + " and ".join(complex_reasons)
            + f"). Saved anyway ({where}) — check it in your DAW.",
        }
    return {
        "status": "clear",
        "note_count": len(notes),
        "message": f"Clear bassline: {len(notes)} notes, {where}.",
    }


def _mmss(seconds):
    """75.3 -> '1:15'"""
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


# Test without the website:
#   uv run midi_extractor.py bass song.mp3 song.mid
#   uv run midi_extractor.py full song.mp3 song.mid
if __name__ == "__main__":
    import sys

    mode, audio, out = sys.argv[1:4]
    extract = extract_bass if mode == "bass" else extract_full
    print(extract(audio, out))
