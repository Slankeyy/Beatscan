"""
chords.py — finds the chord progression of a song.

Steps:
  1. Cut the chromagram (note strengths over time) into beat-sized pieces.
  2. For each piece, score all 24 basic chords (12 major + 12 minor):
     which chord's notes match the notes we hear best?
  3. Smooth the guesses so chords don't flicker every beat (chords usually
     last a while) — using the Viterbi algorithm.
  4. Find the repeating loop (most songs repeat a 2–8 chord pattern).
  5. Write it as scale degrees relative to the key: in A minor,
     Am–F–G becomes 1–6–7.

Limits: only major and minor triads (no 7ths, sus, etc.). Songs with very
few notes, or only a bass + vocal, may give rough results.
"""

from collections import Counter

import librosa
import numpy as np

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

# Keys written with flats (F major has Bb, not A#). Roots as 0-11 (C=0).
FLAT_KEYS = {"major": {5, 10, 3, 8, 1, 6}, "minor": {2, 7, 0, 5, 10, 3}}


def note_name(pitch_class, key_root, key_mode):
    """Spell a note the way musicians would in this key: A# in E minor, Bb in F."""
    names = FLAT_NAMES if key_root in FLAT_KEYS[key_mode] else NOTE_NAMES
    return names[pitch_class % 12]


def key_name(key_root, key_mode):
    """(10, 'minor') -> 'Bb minor'"""
    return f"{note_name(key_root, key_root, key_mode)} {key_mode}"

# Semitones above the key's tonic -> scale degree label.
# Non-scale notes get a flat (♭) or sharp (♯), as musicians write them.
MAJOR_DEGREES = ["1", "♭2", "2", "♭3", "3", "4", "♯4", "5", "♭6", "6", "♭7", "7"]
MINOR_DEGREES = ["1", "♭2", "2", "3", "♯3", "4", "♭5", "5", "6", "♯6", "7", "♯7"]


def _chord_templates():
    """
    24 "fingerprints": which of the 12 notes belong to each chord.
    C major = C, E, G = notes 0, 4, 7. A minor = A, C, E = notes 9, 0, 4.
    Returns (names, roots, is_minor, matrix of shape 24 x 12).
    """
    names, roots, minor, rows = [], [], [], []
    for quality, intervals in (("", (0, 4, 7)), ("m", (0, 3, 7))):
        for root in range(12):
            row = np.zeros(12)
            row[[(root + i) % 12 for i in intervals]] = 1.0
            row[root] += 0.5  # the root note matters most
            rows.append(row / np.linalg.norm(row))
            names.append(NOTE_NAMES[root] + quality)
            roots.append(root)
            minor.append(quality == "m")
    return names, roots, minor, np.array(rows)


CHORD_NAMES, CHORD_ROOTS, CHORD_IS_MINOR, TEMPLATES = _chord_templates()


def _chords_per_beat(chroma, beat_frames):
    """Return one chord index per beat (or -1 where there's no harmony)."""
    # Median note strengths inside each beat.
    beat_chroma = librosa.util.sync(chroma, beat_frames, aggregate=np.median)
    energy = beat_chroma.sum(axis=0)

    # Normalize each beat, then compare with every template (cosine similarity).
    normed = beat_chroma / (np.linalg.norm(beat_chroma, axis=0, keepdims=True) + 1e-9)
    similarity = TEMPLATES @ normed  # shape: 24 chords x number of beats

    # Turn similarities into probabilities (softmax). 25 = how "sharp" it is.
    probs = np.exp(25 * (similarity - similarity.max(axis=0)))
    probs /= probs.sum(axis=0)

    # Viterbi: find the most likely chord path when changing chord is
    # "expensive" (0.8 = 80% chance of staying on the same chord each beat).
    transition = librosa.sequence.transition_loop(len(CHORD_NAMES), 0.8)
    # .astype(int): librosa returns small unsigned numbers, which can't be -1.
    path = librosa.sequence.viterbi_discriminative(probs, transition).astype(int)

    # Beats that are nearly silent have no chord.
    path[energy < 0.1 * np.median(energy)] = -1
    return path


def _merge(path, min_beats=2):
    """[C,C,C,C,Am,Am,G,Am,Am] -> [(C,4),(Am,5)]: join repeats, drop blips."""
    segments = []
    for chord in path:
        if segments and segments[-1][0] == chord:
            segments[-1][1] += 1
        else:
            segments.append([chord, 1])
    # Drop chords shorter than min_beats (usually passing notes/mistakes),
    # and silence, then join neighbours that became equal.
    merged = []
    for chord, length in segments:
        if chord < 0 or length < min_beats:
            continue
        if merged and merged[-1][0] == chord:
            merged[-1][1] += length
        else:
            merged.append([chord, length])
    return [(c, n) for c, n in merged]


def _is_repetition(pattern):
    """(A,B,A,B) is just (A,B) twice — not a new pattern."""
    n = len(pattern)
    return any(n % p == 0 and pattern == pattern[:p] * (n // p) for p in range(1, n))


def _find_loop(seq):
    """
    Find the repeating chord loop (2-8 chords long).
    Returns the loop as a tuple of chord indexes, or None if nothing repeats.

    Idea: if a song loops every n chords, then each chord equals the chord
    n positions earlier. So for each n we count how often that's true.
      Am F G C Am F G C ...  -> n=4: almost 100% match, n=2 or 3: ~0%
    """
    best_n, best_match = None, 0.0
    for n in range(2, 9):
        if len(seq) < 2 * n:
            break
        match = np.mean([seq[i] == seq[i - n] for i in range(n, len(seq))])
        # n=8 also matches a 4-chord loop perfectly, so a longer loop must
        # be clearly better to win — that way the shortest true loop wins.
        if match > best_match + 0.05:
            best_n, best_match = n, match
    if best_n is None or best_match < 0.5:
        return None

    # The most common n-chord window is the loop...
    windows = Counter(
        tuple(seq[i : i + best_n])
        for i in range(len(seq) - best_n + 1)
        if not _is_repetition(tuple(seq[i : i + best_n]))
    )
    if not windows:
        return None
    loop = windows.most_common(1)[0][0]

    # ...but the same loop can be read from any chord (C-Am-F-G or
    # Am-F-G-C). Start it where it first appears in the song.
    rotations = {loop[i:] + loop[:i] for i in range(best_n)}
    for i in range(len(seq) - best_n + 1):
        if tuple(seq[i : i + best_n]) in rotations:
            return tuple(seq[i : i + best_n])
    return loop


def _degree(chord, key_root, key_mode):
    """Scale degree of a chord's root, relative to the key. Am in C major -> '6'."""
    interval = (CHORD_ROOTS[chord] - key_root) % 12
    table = MAJOR_DEGREES if key_mode == "major" else MINOR_DEGREES
    return table[interval]


# Chords that naturally belong to a key, as (semitones above tonic, is_minor).
# Major key: I ii iii IV V vi.  Minor key: i III iv v VI VII, plus a major V
# (very common in minor, from the "harmonic minor" scale).
DIATONIC = {
    "major": {(0, False), (2, True), (4, True), (5, False), (7, False), (9, True)},
    "minor": {(0, True), (3, False), (5, True), (7, True), (7, False), (8, False), (10, False)},
}


def diatonic_fit(segments, key_root, key_mode):
    """Share of the song's beats whose chord belongs to this key (0..1)."""
    total = sum(length for _c, length in segments) or 1
    fits = sum(
        length
        for c, length in segments
        if ((CHORD_ROOTS[c] - key_root) % 12, CHORD_IS_MINOR[c]) in DIATONIC[key_mode]
    )
    return fits / total


def tonic_chord(key_root, key_mode):
    """The 'home' chord of a key: C major -> C, A minor -> Am (as an index)."""
    return key_root + (12 if key_mode == "minor" else 0)


def detect_chords(chroma, beat_frames):
    """
    Find the chords. Returns (segments, loop):
      segments = [(chord, length_in_beats), ...] for the whole song
      loop     = tuple of chords that repeats, or None
    Returns ([], None) if there isn't enough music to tell.
    """
    if len(beat_frames) < 8:
        return [], None
    segments = _merge(_chords_per_beat(chroma, beat_frames))
    seq = [chord for chord, _length in segments]
    loop = _find_loop(seq) if len(seq) >= 4 else None
    return segments, loop


def tonic_evidence(segments, loop, key_root, key_mode):
    """
    How much do the chords "feel at home" in this key? Songs spend a lot of
    time on their home chord and loops usually start on it.
    Returns a number: share of beats on the home chord (+0.25 if the loop
    starts on it).
    """
    home = tonic_chord(key_root, key_mode)
    total = sum(length for _c, length in segments) or 1
    share = sum(length for c, length in segments if c == home) / total
    return share + (0.25 if loop and loop[0] == home else 0.0)


def describe_progression(segments, loop, key_root, key_mode):
    """
    Turn chords into what we show on the page:
      {"degrees": "1-6-4-5", "chords": ["C","Am","F","G"], "is_loop": True}
    or None if no chords were found.
    """
    if len(segments) < 2:
        return None
    # No repeating loop: show the first few chords of the song instead.
    chords = list(loop) if loop else [c for c, _n in segments[:8]]
    return {
        "degrees": "-".join(_degree(c, key_root, key_mode) for c in chords),
        "chords": [
            note_name(CHORD_ROOTS[c], key_root, key_mode) + ("m" if CHORD_IS_MINOR[c] else "")
            for c in chords
        ],
        "is_loop": loop is not None,
    }
