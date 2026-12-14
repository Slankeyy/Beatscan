"""
app.py — the web server.

Its routes (web addresses it answers):
  GET    /                            the web page
  POST   /analyze                     audio in -> BPM, key, chords; song saved to history
  POST   /convert                     video in -> MP3; both saved to history
  GET    /history                     everything the history lists show (JSON)

  GET    /songs/<id>/audio            play a saved song
  POST   /songs/<id>/extract/<kind>   make a MIDI: kind is "bass" or "full"
  GET    /songs/<id>/midi/<kind>      download that MIDI
  POST   /songs/<id>/bpm              change the BPM (after you pick half/double time)
  POST   /songs/<id>/rename           give it another name
  DELETE /songs/<id>                  remove a song and its files

  GET    /videos/<id>/video           watch a saved video
  GET    /videos/<id>/mp3             play its MP3 (add ?download to save it)
  POST   /videos/<id>/analyze         analyze its MP3
  POST   /videos/<id>/open            open it in your normal video player
  POST   /videos/<id>/rename          give it another name
  DELETE /videos/<id>                 remove a video and its MP3

"GET" = the browser asks for something. "POST" = it sends something.
"DELETE" = it asks to remove something. These are the HTTP "methods".
"""

import io
import os
import tempfile

from flask import Flask, Response, abort, jsonify, render_template, request, send_file
from werkzeug.datastructures import ContentRange

import history
from analyzer import analyze
from converter import AUDIO_ONLY, VIDEO_EXTENSIONS, ConversionError, convert_to_mp3
from midi_extractor import extract_bass, extract_full

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # refuse files over 500 MB (videos are big)

AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg"}
EXTRACTORS = {"bass": extract_bass, "full": extract_full}

# Tells the browser what kind of file it's getting.
MEDIA_TYPES = {
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac", ".ogg": "audio/ogg",
    ".mp4": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm", ".mkv": "video/webm",
    ".avi": "video/x-msvideo",
}  # fmt: skip
MEDIA_CHUNK = 1024 * 1024  # send 1 MB at a time while playing

history.init_db()  # make sure the database exists before the first request


# ----------------------------------------------------------- Helpers ----


class UserError(Exception):
    """A problem the user should see, as a friendly message."""


@app.errorhandler(UserError)
def show_user_error(error):
    """Any route can `raise UserError("...")`; this turns it into the answer."""
    return jsonify(error=str(error)), 400


@app.errorhandler(413)
def file_too_big(_error):
    return jsonify(error="This file is over 500 MB, which is the limit."), 413


def save_upload(allowed):
    """
    Check the uploaded file and save it to a temporary file.
    Returns (temp_path, original_filename). The caller must delete temp_path.
    """
    file = request.files.get("file")
    if file is None or file.filename == "":
        raise UserError("No file was uploaded.")

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in allowed:
        names = ", ".join(sorted(e.lstrip(".").upper() for e in allowed))
        raise UserError(f"Unsupported file type '{ext}'. Use {names}.")

    fd, temp_path = tempfile.mkstemp(suffix=ext)
    os.close(fd)
    try:
        file.save(temp_path)
    except OSError as e:
        remove_if_exists(temp_path)
        raise UserError(f"Could not save the file: {e}") from e
    return temp_path, file.filename


def remove_if_exists(path):
    if os.path.exists(path):
        os.remove(path)


def analyze_and_save(audio_path, filename, title=None):
    """Analyze an audio file, add it to history, and answer with the song."""
    try:
        result = analyze(audio_path)
        song_id = history.save_song(filename, result, audio_path, title)
    except Exception as e:
        return jsonify(error=f"Could not analyze this file: {e}"), 500
    return jsonify(history.get_song(song_id))


def send_media(path):
    """
    Send a saved song or video to the player.

    Players ask for a piece of the file ("Range: bytes=5000-"), which is how
    you can jump to the middle of a video. We answer with at most 1 MB and
    the player asks again when it needs more. That way a file is only open
    for a moment: Windows can't delete files that are open.
    """
    media_type = MEDIA_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
    if request.range is None:
        return send_file(path, mimetype=media_type)

    size = os.path.getsize(path)
    wanted = request.range.range_for_length(size)
    if wanted is None:
        abort(416)  # "range not satisfiable": asked for a piece that isn't there
    start, stop = wanted
    stop = min(stop, start + MEDIA_CHUNK)
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(stop - start)

    response = Response(data, 206, mimetype=media_type)  # 206 = "partial content"
    response.content_range = ContentRange("bytes", start, stop, size)
    response.headers["Accept-Ranges"] = "bytes"
    response.headers["Cache-Control"] = "no-store"
    return response


def new_name():
    """Read and tidy the name sent by the Rename button."""
    name = " ".join(str(request.get_json().get("name", "")).split())
    if not name:
        raise UserError("The name can't be empty.")
    return name[:200]


def video_or_404(video_id):
    return history.get_video(video_id) or abort(404)


# ---------------------------------------------- Page, upload, history ----


@app.route("/")
def home():
    # Looks inside the "templates" folder for index.html
    return render_template("index.html")


@app.route("/analyze", methods=["POST"])
def analyze_upload():
    temp_path, filename = save_upload(AUDIO_EXTENSIONS)
    try:
        return analyze_and_save(temp_path, filename)
    finally:
        os.remove(temp_path)  # "finally" runs even if something went wrong


@app.route("/convert", methods=["POST"])
def convert():
    temp_path, filename = save_upload(VIDEO_EXTENSIONS)
    mp3_path = temp_path + ".mp3"
    try:
        size = os.path.getsize(temp_path)
        video_id = history.find_video(filename, size)  # converted before? reuse it
        if video_id is None:
            convert_to_mp3(temp_path, mp3_path)
            has_picture = os.path.splitext(temp_path)[1] not in AUDIO_ONLY
            video_id = history.save_video(
                filename, size, temp_path if has_picture else None, mp3_path
            )
    except ConversionError as e:
        raise UserError(str(e)) from e
    except OSError as e:
        raise UserError(f"Could not save the video: {e}") from e
    finally:
        remove_if_exists(temp_path)  # already gone if it was moved into history
        remove_if_exists(mp3_path)
    return jsonify(id=video_id, name=history.get_video(video_id)["name"])


@app.route("/history")
def get_history():
    return jsonify(
        songs=history.list_songs(),
        videos=history.list_videos(),
        top_progressions=history.top_progressions(),
        storage=history.storage(),
    )


# ------------------------------------------------------------- Songs ----


@app.route("/songs/<int:song_id>/audio")
def play_song(song_id):
    song = history.get_audio(song_id) or abort(404)
    return send_media(song["path"])


@app.route("/songs/<int:song_id>/extract/<kind>", methods=["POST"])
def extract(song_id, kind):
    if kind not in EXTRACTORS:
        abort(404)
    song = history.get_audio(song_id)
    if song is None:
        raise UserError("There's no saved copy of this song. Analyze the file again.")

    try:
        result = EXTRACTORS[kind](
            song["path"],
            history.midi_path_for(song_id, kind),
            bpm=song["bpm"],
            # Exact tempo + where the beats are, so bass notes land on the grid.
            bpm_precise=song["bpm_precise"],
            beat_offset=song["beat_offset"],
        )
    except Exception as e:
        return jsonify(error=f"Could not extract MIDI: {e}"), 500

    if result["status"] != "none":  # "none" = no bassline, nothing was saved
        history.save_midi(song_id, kind, result["status"], result["note_count"])
        result["download_url"] = f"/songs/{song_id}/midi/{kind}"
    return jsonify(result)


@app.route("/songs/<int:song_id>/midi/<kind>")
def download_midi(song_id, kind):
    path, download_name = history.get_midi(song_id, kind) or abort(404)
    # MIDI files are tiny, so read the whole file into memory. Sending the
    # file directly would keep it open, and Windows can't delete open files.
    with open(path, "rb") as f:
        data = io.BytesIO(f.read())
    return send_file(data, mimetype="audio/midi", as_attachment=True, download_name=download_name)


@app.route("/songs/<int:song_id>/bpm", methods=["POST"])
def change_bpm(song_id):
    try:
        data = request.get_json()
        bpm, bpm_precise = float(data["bpm"]), float(data["bpm_precise"])
    except (TypeError, KeyError, ValueError) as e:
        raise UserError('Send numbers like {"bpm": 128, "bpm_precise": 127.98}.') from e
    history.set_bpm(song_id, bpm, bpm_precise)
    return jsonify(ok=True)


@app.route("/songs/<int:song_id>/rename", methods=["POST"])
def rename_song(song_id):
    name = new_name()
    history.rename_song(song_id, name)
    return jsonify(name=name)


@app.route("/songs/<int:song_id>", methods=["DELETE"])
def delete_song(song_id):
    history.delete_song(song_id)
    return jsonify(ok=True)


# ------------------------------------------------------------ Videos ----


@app.route("/videos/<int:video_id>/video")
def watch_video(video_id):
    return send_media(video_or_404(video_id)["video_path"] or abort(404))


@app.route("/videos/<int:video_id>/mp3")
def video_mp3(video_id):
    video = video_or_404(video_id)
    path = video["mp3_path"] or abort(404)
    if "download" in request.args:
        return send_file(path, as_attachment=True, download_name=video["name"] + ".mp3")
    return send_media(path)


@app.route("/videos/<int:video_id>/analyze", methods=["POST"])
def analyze_video(video_id):
    video = video_or_404(video_id)
    path = video["mp3_path"] or abort(404)
    filename = os.path.splitext(video["filename"])[0] + ".mp3"
    return analyze_and_save(path, filename, title=video["title"])


@app.route("/videos/<int:video_id>/open", methods=["POST"])
def open_video(video_id):
    """For formats the browser can't show (AVI, some MKV/MOV)."""
    path = video_or_404(video_id)["video_path"] or abort(404)
    if not hasattr(os, "startfile"):
        raise UserError("This only works on Windows.")
    os.startfile(path)  # same as double-clicking the file
    return jsonify(ok=True)


@app.route("/videos/<int:video_id>/rename", methods=["POST"])
def rename_video(video_id):
    name = new_name()
    history.rename_video(video_id, name)
    return jsonify(name=name)


@app.route("/videos/<int:video_id>", methods=["DELETE"])
def delete_video(video_id):
    history.delete_video(video_id)
    return jsonify(ok=True)


if __name__ == "__main__":
    # debug=True: the server restarts automatically when you edit code,
    # and shows detailed errors. Only for development on your own computer.
    app.run(debug=True)
