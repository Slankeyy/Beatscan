"""
midi_extractor.py — turns audio into MIDI notes using an AI model.

We use Spotify's "basic-pitch": a small neural network trained on lots of
music to answer one question for every tiny slice of time:
"which notes (pitches) are sounding right now?"
It can hear several notes at once (chords), not just a single melody.

The model file itself (nmp.onnx) comes inside the basic-pitch package.
".onnx" is a standard format for trained AI models; "onnxruntime" is the
engine that runs it — no TensorFlow needed.
"""

import logging

# basic-pitch prints warnings about engines we chose not to install
# (TensorFlow, CoreML, TFLite). Hide them — they're not a problem.
logging.getLogger().setLevel(logging.ERROR)

from basic_pitch import ICASSP_2022_MODEL_PATH  # noqa: E402
from basic_pitch.inference import Model, predict  # noqa: E402

# Load the neural network once, when the server starts — not on every
# request. Loading takes a moment; reusing it makes each request faster.
_model = Model(ICASSP_2022_MODEL_PATH)


def extract_midi(audio_path, midi_path, bpm=120.0):
    """
    Listen to the audio file, write the notes it hears to midi_path.
    bpm sets the MIDI file's tempo so it lines up with the grid in a DAW.
    Returns how many notes were found.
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
    )
    midi.write(midi_path)
    return len(notes)


# Test without the website:
#   uv run midi_extractor.py song.mp3 song.mid
if __name__ == "__main__":
    import sys

    count = extract_midi(sys.argv[1], sys.argv[2])
    print(f"Wrote {count} notes to {sys.argv[2]}")
