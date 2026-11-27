"""
app.py — the web server.

It does three jobs:
  1. "/"        → sends you the web page.
  2. "/analyze" → receives an audio file, returns BPM / key / length as JSON.
  3. "/midi"    → receives an audio file, returns a .mid file to download.
"""

import io
import os
import tempfile

from flask import Flask, jsonify, render_template, request, send_file

from analyzer import analyze
from midi_extractor import extract_midi

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # refuse files over 50 MB

ALLOWED_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg"}


class UploadError(Exception):
    """A problem with the uploaded file that the user should see."""


def save_upload():
    """
    Check the uploaded file and save it to a temporary file.
    Returns (temp_path, original_filename). The caller must delete temp_path.
    Both /analyze and /midi use this, so the checks live in one place.
    """
    file = request.files.get("audio")
    if file is None or file.filename == "":
        raise UploadError("No file was uploaded.")

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadError(f"Unsupported file type '{ext}'. Use MP3, WAV, FLAC or OGG.")

    fd, temp_path = tempfile.mkstemp(suffix=ext)
    os.close(fd)
    file.save(temp_path)
    return temp_path, file.filename


@app.route("/")
def home():
    # Looks inside the "templates" folder for index.html
    return render_template("index.html")


@app.route("/analyze", methods=["POST"])
def analyze_upload():
    try:
        temp_path, filename = save_upload()
    except UploadError as e:
        return jsonify(error=str(e)), 400

    try:
        result = analyze(temp_path)
        result["filename"] = filename
        return jsonify(result)
    except Exception as e:
        return jsonify(error=f"Could not analyze this file: {e}"), 500
    finally:
        os.remove(temp_path)  # "finally" runs even if something went wrong


@app.route("/midi", methods=["POST"])
def midi_upload():
    try:
        temp_path, filename = save_upload()
    except UploadError as e:
        return jsonify(error=str(e)), 400

    # The page sends the BPM it already detected, so we don't recompute it.
    try:
        bpm = float(request.form.get("bpm", 120))
    except ValueError:
        bpm = 120.0

    midi_path = temp_path + ".mid"
    try:
        note_count = extract_midi(temp_path, midi_path, bpm=bpm)
        # Read the MIDI into memory so we can delete the file right away.
        with open(midi_path, "rb") as f:
            midi_bytes = io.BytesIO(f.read())
    except Exception as e:
        return jsonify(error=f"Could not extract MIDI: {e}"), 500
    finally:
        os.remove(temp_path)
        if os.path.exists(midi_path):
            os.remove(midi_path)

    response = send_file(
        midi_bytes,
        mimetype="audio/midi",
        as_attachment=True,
        download_name=os.path.splitext(filename)[0] + ".mid",
    )
    response.headers["X-Note-Count"] = str(note_count)  # extra info for the page
    return response


if __name__ == "__main__":
    # debug=True: the server restarts automatically when you edit code,
    # and shows detailed errors. Only for development on your own computer.
    app.run(debug=True)
