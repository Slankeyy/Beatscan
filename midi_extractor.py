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


def extract_full(audio_path, midi_path, bpm=120.0):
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

    # Walk through the slices and join runs of the same note into notes.
    line, t = [], 0
    chosen = np.where(voiced, owner[best_pitch, np.arange(slices)], -1)
    while t < slices:
        if chosen[t] < 0:
            t += 1
            continue
        run_end = t
        while run_end < slices and chosen[run_end] == chosen[t]:
            run_end += 1
        if (run_end - t) * STEP >= 0.06:  # skip blips shorter than 60 ms
            pitch = int(best_pitch[t])
            line.append((t * STEP, run_end * STEP, pitch, float(best_conf[t])))
        t = run_end
    return line, float(conflict)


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


def extract_bass(audio_path, midi_path, bpm=120.0):
    """
    Bassline only -> midi_path. Returns a result dict with "status":
      "clear"   bassline found, should be accurate
      "complex" saved, but messy/uncertain — check it in your DAW
      "none"    no clear bassline — nothing saved
    """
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

    # Write our cleaned notes to a new MIDI file, with a bass sound.
    midi = pretty_midi.PrettyMIDI(initial_tempo=bpm)
    bass = pretty_midi.Instrument(program=ELECTRIC_BASS, name="Bass")
    for start, stop, pitch, conf in line:
        velocity = int(np.clip(40 + conf * 87, 1, 127))  # louder when surer
        bass.notes.append(pretty_midi.Note(velocity, pitch, start, stop))
    midi.instruments.append(bass)
    midi.write(midi_path)

    complex_reasons = []
    # Tuned on test tracks: clean basslines scored 0.2-0.4, messy ones ~1.0.
    if conflict > 0.6:
        complex_reasons.append("several different low notes compete at once")
    if confidence < 0.3:
        complex_reasons.append("the model is unsure about many notes")

    if complex_reasons:
        return {
            "status": "complex",
            "note_count": len(line),
            "message": "The bassline is complex or unclear ("
            + " and ".join(complex_reasons)
            + "). Saved anyway — check it in your DAW.",
        }
    return {
        "status": "clear",
        "note_count": len(line),
        "message": f"Clear bassline: {len(line)} notes.",
    }


# Test without the website:
#   uv run midi_extractor.py bass song.mp3 song.mid
#   uv run midi_extractor.py full song.mp3 song.mid
if __name__ == "__main__":
    import sys

    mode, audio, out = sys.argv[1:4]
    extract = extract_bass if mode == "bass" else extract_full
    print(extract(audio, out))
