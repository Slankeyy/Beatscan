"""
analyzer.py — the "brain" of Beatscan.

This file knows NOTHING about websites. It only takes a path to an audio
file and returns facts about it (BPM, key, duration). Keeping it separate
means later we can reuse it anywhere (a website, a desktop app, a script).
"""

import librosa
import numpy as np

# The 12 note names, in order, starting from C.
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# Krumhansl-Schmuckler key profiles.
# Musicologists measured how "important" each of the 12 notes feels in a
# major key and in a minor key (index 0 = the tonic / root note).
# We compare the song's note-usage against these "fingerprints".
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09,
                          2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53,
                          2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def detect_bpm(y, sr):
    """Estimate tempo (beats per minute) from the audio signal."""
    # librosa looks at audio in small steps ("frames"). The default step is
    # 512 samples (~23 ms), which is too coarse: 120 BPM would come out as
    # 117.5. A step of 128 samples (~6 ms) is 4x more precise.
    hop = 128
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop)
    rough_bpm = float(np.atleast_1d(tempo)[0])  # e.g. [120.2] -> 120.2

    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop)
    if len(beat_times) < 4:
        return rough_bpm  # too few beats to measure; use the rough guess

    # Fit a straight line through "beat number -> time". Its slope is the
    # average seconds per beat, measured over the whole track.
    seconds_per_beat = np.polyfit(np.arange(len(beat_times)), beat_times, 1)[0]
    return float(60.0 / seconds_per_beat)


def detect_key(y, sr):
    """Estimate the musical key, e.g. 'A minor'. Returns (key, confidence)."""
    # 1. Chromagram: for every moment in time, how strong is each of the
    #    12 notes (C, C#, D ...)? Octaves are folded together.
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr)

    # 2. Average over the whole song -> 12 numbers: "how much each note is used".
    note_strength = chroma.mean(axis=1)

    # 3. Try all 24 keys (12 roots x major/minor). For each, rotate the
    #    profile so its tonic lands on that root, and measure how well it
    #    matches the song (correlation: 1.0 = perfect match).
    best_key, best_score = None, -1.0
    for root in range(12):
        for mode, profile in (("major", MAJOR_PROFILE), ("minor", MINOR_PROFILE)):
            rotated = np.roll(profile, root)
            score = np.corrcoef(note_strength, rotated)[0, 1]
            if score > best_score:
                best_key, best_score = f"{NOTE_NAMES[root]} {mode}", score

    return best_key, float(best_score)


def analyze(path):
    """Load an audio file and return all the facts as a dictionary."""
    # sr=22050 is plenty for analysis; mono=True mixes stereo to one channel.
    y, sr = librosa.load(path, sr=22050, mono=True)

    key, confidence = detect_key(y, sr)
    return {
        "bpm": round(detect_bpm(y, sr), 1),
        "key": key,
        "key_confidence": round(confidence, 2),
        "duration_seconds": round(librosa.get_duration(y=y, sr=sr), 1),
    }


# This block only runs if you start this file directly:
#   uv run analyzer.py path\to\song.mp3
# Handy for testing the brain without the website.
if __name__ == "__main__":
    import sys
    print(analyze(sys.argv[1]))
