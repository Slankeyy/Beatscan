"""
app.py — the web server.

Its routes (web addresses it answers):
  GET    /                       the web page
  POST   /analyze                audio in -> BPM, key, chords (JSON); saved to history
  POST   /extract/bass           audio in -> bassline MIDI (saved, JSON says how it went)
  POST   /extract/full           audio in -> full MIDI
  POST   /convert                video in -> MP3 file out
  GET    /midi/<song>/<kind>     download a saved MIDI file
  GET    /history                all past songs + most common progressions (JSON)
  POST   /history/<song>/bpm     change a song's BPM (after you pick half/double time)
  DELETE /history/<song>         remove a song (and its MIDIs) from history

"GET" = the browser asks for something. "POST" = it sends something.
"DELETE" = it asks to remove something. These are the HTTP "methods".
"""

import io
import os
import tempfile

from flask import Flask, abort, jsonify, render_template, request, send_file

import history
from analyzer import analyze
from converter import VIDEO_EXTENSIONS, ConversionError, convert_to_mp3
from midi_extractor import extract_bass, extract_full

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # refuse files over 500 MB (videos are big)

AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg"}
EXTRACTORS = {"bass": extract_bass, "full": extract_full}

history.init_db()  # make sure the database exists before the first request


class UploadError(Exception):
    """A problem with the uploaded file that the user should see."""


def save_upload(allowed=AUDIO_EXTENSIONS):
    """
    Check the uploaded file and save it to a temporary file.
    Returns (temp_path, original_filename). The caller must delete temp_path.
    Used by every route that receives a file, so the checks live in one place.
    """
    file = request.files.get("audio")
    if file is None or file.filename == "":
        raise UploadError("No file was uploaded.")

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in allowed:
        names = ", ".join(sorted(e.lstrip(".").upper() for e in allowed))
        raise UploadError(f"Unsupported file type '{ext}'. Use {names}.")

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
    except Exception as e:
        return jsonify(error=f"Could not analyze this file: {e}"), 500
    finally:
        os.remove(temp_path)  # "finally" runs even if something went wrong

    result["filename"] = filename
    result["song_id"] = history.save_song(filename, result)
    return jsonify(result)


@app.route("/extract/<kind>", methods=["POST"])
def extract(kind):
    if kind not in EXTRACTORS:
        abort(404)

    # Which history entry this MIDI belongs to (the page got it from /analyze).
    try:
        song_id = int(request.form["song_id"])
        bpm = float(request.form.get("bpm", 120))
        # Exact tempo + where the beats are, so bass notes land on the grid.
        bpm_precise = _optional_float("bpm_precise")
        beat_offset = _optional_float("beat_offset")
    except (KeyError, ValueError):
        return jsonify(error="Analyze the song first."), 400
    if not history.song_exists(song_id):
        return jsonify(error="This song is no longer in your history. Analyze it again."), 400

    try:
        temp_path, _filename = save_upload()
    except UploadError as e:
        return jsonify(error=str(e)), 400

    midi_path = history.midi_path_for(song_id, kind)
    try:
        result = EXTRACTORS[kind](
            temp_path, midi_path, bpm=bpm, bpm_precise=bpm_precise, beat_offset=beat_offset
        )
    except Exception as e:
        return jsonify(error=f"Could not extract MIDI: {e}"), 500
    finally:
        os.remove(temp_path)

    if result["status"] != "none":  # "none" = no bassline, nothing was saved
        history.save_midi(song_id, kind, result["status"], result["note_count"])
        result["download_url"] = f"/midi/{song_id}/{kind}"
    return jsonify(result)


def _optional_float(field):
    """A number from the form, or None if the page didn't send it."""
    value = request.form.get(field)
    return float(value) if value not in (None, "") else None


@app.route("/convert", methods=["POST"])
def convert():
    try:
        temp_path, filename = save_upload(allowed=VIDEO_EXTENSIONS)
    except UploadError as e:
        return jsonify(error=str(e)), 400

    mp3_path = temp_path + ".mp3"
    try:
        convert_to_mp3(temp_path, mp3_path)
        with open(mp3_path, "rb") as f:
            mp3 = io.BytesIO(f.read())
    except ConversionError as e:
        return jsonify(error=str(e)), 400
    finally:
        os.remove(temp_path)
        if os.path.exists(mp3_path):
            os.remove(mp3_path)

    return send_file(
        mp3,
        mimetype="audio/mpeg",
        as_attachment=True,
        download_name=os.path.splitext(filename)[0] + ".mp3",
    )


@app.route("/midi/<int:song_id>/<kind>")
def download_midi(song_id, kind):
    found = history.get_midi(song_id, kind)
    if found is None:
        abort(404)
    path, download_name = found
    # MIDI files are tiny, so read the whole file into memory. Sending the
    # file directly would keep it open, and Windows can't delete open files.
    with open(path, "rb") as f:
        data = io.BytesIO(f.read())
    return send_file(data, mimetype="audio/midi", as_attachment=True, download_name=download_name)


@app.route("/history")
def get_history():
    return jsonify(songs=history.list_history(), top_progressions=history.top_progressions())


@app.route("/history/<int:song_id>/bpm", methods=["POST"])
def change_bpm(song_id):
    try:
        bpm = float(request.get_json()["bpm"])
    except (TypeError, KeyError, ValueError):
        return jsonify(error="Send a number like {\"bpm\": 128}."), 400
    history.set_bpm(song_id, bpm)
    return jsonify(ok=True)


@app.route("/history/<int:song_id>", methods=["DELETE"])
def delete_history(song_id):
    history.delete_song(song_id)
    return jsonify(ok=True)


if __name__ == "__main__":
    # debug=True: the server restarts automatically when you edit code,
    # and shows detailed errors. Only for development on your own computer.
    app.run(debug=True)
