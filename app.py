"""
app.py — the web server.

It does two jobs:
  1. When you open http://127.0.0.1:5000 it sends you the web page.
  2. When the page sends an audio file to /analyze, it saves it temporarily,
     asks analyzer.py to analyze it, and sends the results back as JSON.
"""

import os
import tempfile

from flask import Flask, jsonify, render_template, request

from analyzer import analyze

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # refuse files over 50 MB

ALLOWED_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg"}


@app.route("/")
def home():
    # Looks inside the "templates" folder for index.html
    return render_template("index.html")


@app.route("/analyze", methods=["POST"])
def analyze_upload():
    file = request.files.get("audio")
    if file is None or file.filename == "":
        return jsonify(error="No file was uploaded."), 400

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify(error=f"Unsupported file type '{ext}'. Use MP3, WAV, FLAC or OGG."), 400

    # Save to a temporary file, analyze it, then always delete it.
    fd, temp_path = tempfile.mkstemp(suffix=ext)
    os.close(fd)
    try:
        file.save(temp_path)
        result = analyze(temp_path)
        result["filename"] = file.filename
        return jsonify(result)
    except Exception as e:
        return jsonify(error=f"Could not analyze this file: {e}"), 500
    finally:
        os.remove(temp_path)


if __name__ == "__main__":
    # debug=True: the server restarts automatically when you edit code,
    # and shows detailed errors. Only for development on your own computer.
    app.run(debug=True)
