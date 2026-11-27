"""
analyzer.py — the "brain" of Beatscan.

This file knows NOTHING about websites. It only takes a path to an audio
file and returns facts about it (BPM, key, chords, duration). Keeping it
separate means we can reuse it anywhere (a website, a desktop app, a script).
"""

import librosa
import numpy as np

from chords import (
    describe_progression,
    detect_chords,
    diatonic_fit,
    key_name,
    tonic_evidence,
)

# Krumhansl-Schmuckler key profiles.
# Musicologists measured how "important" each of the 12 notes feels in a
# major key and in a minor key (index 0 = the tonic / root note).
# We compare the song's note-usage against these "fingerprints".
MAJOR_PROFILE = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
)
MINOR_PROFILE = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
)


# ---------------------------------------------------------------- BPM ----


def _grid_fit(onset, times, bpms):
    """
    For each candidate BPM, measure how well ALL the hits in the song line
    up with a grid at that tempo. Higher score = better fit.

    How: we treat the beat grid as a wave (a spinning arrow that goes round
    once per beat). At every moment the music hits, we add up where the
    arrow is pointing. If the hits follow the grid, they all point the same
    way and add up to a long arrow. If not, they cancel out.
    We also check 2x and 4x (8th and 16th notes), which sharpens the result.
    """
    scores = np.zeros(len(bpms))
    for start in range(0, len(bpms), 32):  # 32 candidates at a time to save memory
        beats_per_sec = bpms[start : start + 32, None] / 60.0
        total = 0
        for k in (1, 2, 4):
            arrows = np.exp(-2j * np.pi * k * beats_per_sec * times[None, :])
            total = total + np.abs(arrows @ onset)
        scores[start : start + 32] = total
    return scores


def detect_bpm(y, sr):
    """
    Estimate tempo precisely, and where the beats fall.
    Returns (bpm, beat_offset): beat_offset = time in seconds of the first
    beat of the grid (between 0 and one beat long). Every beat is then at
    beat_offset + n * 60 / bpm.
    """
    # 1. Onset strength: for each tiny step (~6 ms), how much did the sound
    #    suddenly get louder? Peaks = drum hits, note attacks.
    hop = 128
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, aggregate=np.median)
    times = np.arange(len(onset)) * hop / sr
    centered = onset - onset.mean()

    # 2. A rough first guess from librosa (accurate to about ±1-2 BPM).
    rough = float(librosa.feature.tempo(onset_envelope=onset, sr=sr, hop_length=hop)[0])

    # 3. Coarse search: try every 0.1 BPM within ±3% of the rough guess.
    coarse = np.arange(rough * 0.97, rough * 1.03, 0.1)
    best = coarse[np.argmax(_grid_fit(centered, times, coarse))]

    # 4. Fine search: every 0.005 BPM around the coarse winner.
    step = 0.005
    fine = np.arange(best - 0.15, best + 0.15, step)
    scores = _grid_fit(centered, times, fine)
    i = int(np.argmax(scores))

    # 5. Parabolic interpolation: fit a curve through the best point and its
    #    two neighbours, and take the top of the curve (finer than the step).
    if 0 < i < len(scores) - 1:
        a, b, c = scores[i - 1 : i + 2]
        shift = 0.5 * (a - c) / (a - 2 * b + c)
    else:
        shift = 0.0
    bpm = float(fine[i] + shift * step)

    # 6. Where are the beats? Add up the "arrows" once more at the winning
    #    tempo. The direction the total arrow points to tells us where in the
    #    beat the hits land (its "phase"), which we convert to seconds.
    beats_per_sec = bpm / 60.0
    total = np.exp(-2j * np.pi * beats_per_sec * times) @ centered
    beat_length = 1.0 / beats_per_sec
    beat_offset = (-np.angle(total) / (2 * np.pi * beats_per_sec)) % beat_length
    return bpm, float(beat_offset)


def format_bpm(bpm):
    """128.02 -> 128 ; 97.25 -> 97.3. Most produced music uses whole BPMs."""
    return float(round(bpm)) if abs(bpm - round(bpm)) < 0.05 else round(bpm, 1)


# ---------------------------------------------------------------- Key ----


def key_scores(chroma):
    """
    How well does the song's note usage match each of the 24 keys?
    Returns a list of (score, root_index 0-11, "major"/"minor"), best first.
    """
    # Average over the whole song -> 12 numbers: "how much each note is used".
    note_strength = chroma.mean(axis=1)

    # Try all 24 keys (12 roots x major/minor). For each, rotate the profile
    # so its tonic lands on that root, and measure how well it matches the
    # song (correlation: 1.0 = perfect match).
    scores = []
    for root in range(12):
        for mode, profile in (("major", MAJOR_PROFILE), ("minor", MINOR_PROFILE)):
            score = np.corrcoef(note_strength, np.roll(profile, root))[0, 1]
            scores.append((float(score), root, mode))
    return sorted(scores, reverse=True)


def choose_key(scores, segments, loop):
    """
    Pick the key, thinking like a musician:
      1. Which keys "allow" the most of the song's chords?
         (Fm-Bbm-Db-Eb all belong to F minor and Ab major.)
      2. Of those, which one's home chord does the song use most and start
         its loop on? (Fm -> F minor.)
      3. Still tied? Use the note-usage score.
    Without chords (e.g. only drums), use the note-usage score alone.
    Returns (root, mode, note_usage_score).
    """
    if not segments:
        score, root, mode = scores[0]
        return root, mode, score

    def rank(s):
        score, root, mode = s
        return (
            round(diatonic_fit(segments, root, mode), 2),
            round(tonic_evidence(segments, loop, root, mode), 2),
            score,
        )

    score, root, mode = max(scores, key=rank)
    return root, mode, score


# ----------------------------------------------------------- Analyze ----


def analyze(path):
    """Load an audio file and return all the facts as a dictionary."""
    # sr=22050 is plenty for analysis; mono=True mixes stereo to one channel.
    y, sr = librosa.load(path, sr=22050, mono=True)

    bpm, beat_offset = detect_bpm(y, sr)

    # Split the sound into "harmonic" (notes, chords) and "percussive"
    # (drums) parts. Key and chords are clearer without the drums.
    y_harmonic = librosa.effects.harmonic(y)

    # Chromagram: for every moment in time, how strong is each of the
    # 12 notes (C, C#, D ...)? Octaves are folded together.
    hop = 512
    chroma_full = librosa.feature.chroma_cqt(y=y_harmonic, sr=sr, hop_length=hop)
    # A second one that ignores everything below C3. Bass notes contain
    # faint overtones (a low F also "contains" an A) which make minor
    # chords look major. Chords are judged from the mid/high range.
    chroma_high = librosa.feature.chroma_cqt(
        y=y_harmonic, sr=sr, hop_length=hop, fmin=librosa.note_to_hz("C3"), n_octaves=5
    )

    # Beat positions (with the tempo we already know) to cut the song into
    # beat-sized pieces for chord detection.
    _tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop, bpm=bpm)
    segments, loop = detect_chords(chroma_high, beat_frames)

    # Key: which chords are used + note usage (here the bass helps).
    key_root, key_mode, key_confidence = choose_key(key_scores(chroma_full), segments, loop)
    progression = describe_progression(segments, loop, key_root, key_mode)

    return {
        "bpm": format_bpm(bpm),
        "bpm_half": format_bpm(bpm / 2),
        "bpm_double": format_bpm(bpm * 2),
        # Exact values for lining MIDI up with the beat grid (not shown).
        "bpm_precise": round(bpm, 4),
        "beat_offset": round(beat_offset, 4),
        "key": key_name(key_root, key_mode),
        "key_confidence": round(key_confidence, 2),
        "duration_seconds": round(librosa.get_duration(y=y, sr=sr), 1),
        "progression": progression,
    }


# This block only runs if you start this file directly:
#   uv run analyzer.py path\to\song.mp3
# Handy for testing the brain without the website.
if __name__ == "__main__":
    import sys
    from pprint import pprint

    pprint(analyze(sys.argv[1]))
