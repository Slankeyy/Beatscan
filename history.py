"""
history.py — remembers your songs, MIDIs and converted videos.

The facts live in SQLite, a database that is a single file (data/beatscan.db)
and comes built into Python. Think of it as a few spreadsheets ("tables"):

  songs    one row per analyzed song:   name, bpm, key, progression...
  midis    one row per extracted MIDI:  which song, bass or full
  videos   one row per converted video: name, and where its files are

The files themselves are saved next to it, named after the row's id:

  data/audio/12.mp3      your copy of song 12
  data/midi/12-bass.mid  its bassline
  data/video/3.mp4       video 3, and data/video/3.mp3 the MP3 made from it

The data/ folder is in .gitignore: it's your personal history, not code.
"""

import json
import os
import shutil
import sqlite3
import time
from datetime import datetime

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
MIDI_DIR = os.path.join(DATA_DIR, "midi")
AUDIO_DIR = os.path.join(DATA_DIR, "audio")
VIDEO_DIR = os.path.join(DATA_DIR, "video")
DB_PATH = os.path.join(DATA_DIR, "beatscan.db")

# Columns added after the first version. init_db() adds them to older databases.
NEW_SONG_COLUMNS = {
    "title": "TEXT",  # the name you gave it (empty = use the filename)
    "audio_file": "TEXT",  # e.g. "12.mp3" in data/audio (empty = no copy saved)
    "bpm_precise": "REAL",  # exact tempo and first beat, for the bass MIDI grid
    "beat_offset": "REAL",
}


# ---------------------------------------------------------- Database ----


def _connect():
    """Open the database. row_factory lets us read columns by name."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # enforce song <-> midi links
    return conn


def init_db():
    """Create the folders and tables if they don't exist yet (safe to repeat)."""
    for folder in (MIDI_DIR, AUDIO_DIR, VIDEO_DIR):
        os.makedirs(folder, exist_ok=True)
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS songs (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                filename     TEXT NOT NULL,
                duration     REAL NOT NULL,
                bpm          REAL,
                key          TEXT,
                degrees      TEXT,     -- e.g. "1-6-4-5"
                chords       TEXT,     -- e.g. '["C","Am","F","G"]' (JSON)
                is_loop      INTEGER,  -- 1 = repeating loop found
                analyzed_at  TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS midis (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                song_id     INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
                kind        TEXT NOT NULL,      -- "bass" or "full"
                status      TEXT NOT NULL,      -- "clear", "complex", "ok"
                note_count  INTEGER NOT NULL,
                path        TEXT NOT NULL,
                created_at  TEXT NOT NULL,
                UNIQUE (song_id, kind)          -- one bass + one full per song
            );
            CREATE TABLE IF NOT EXISTS videos (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                filename      TEXT NOT NULL,
                size          INTEGER NOT NULL,  -- bytes, to recognize the same video
                title         TEXT,              -- the name you gave it
                video_file    TEXT,              -- empty for M4A/AAC (no picture)
                mp3_file      TEXT,
                converted_at  TEXT NOT NULL
            );
            """
        )
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(songs)")}
        for column, kind in NEW_SONG_COLUMNS.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE songs ADD COLUMN {column} {kind}")


# ----------------------------------------------------------- Helpers ----


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _name(row):
    """The name to show: yours if you renamed it, else the filename without .mp3"""
    return row["title"] or os.path.splitext(row["filename"])[0]


def _existing(folder, filename):
    """Full path of a saved file, or None if it was never saved or is gone."""
    path = os.path.join(folder, filename) if filename else None
    return path if path and os.path.exists(path) else None


def _remove(path):
    """Delete a file. Windows refuses while it's being read, so try a few times."""
    for _attempt in range(10):
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.1)


def _size(path):
    return os.path.getsize(path) if path else 0


def storage():
    """Bytes used by saved songs and videos, and bytes free on the disk."""
    used = sum(e.stat().st_size for d in (AUDIO_DIR, VIDEO_DIR) for e in os.scandir(d))
    return {"used": used, "free": shutil.disk_usage(DATA_DIR).free}


# ------------------------------------------------------------- Songs ----


def save_song(filename, result, audio_path, title=None):
    """
    Store an analysis result and a copy of the audio. Analyzing the same file
    again (same name and length) updates the old entry instead of adding a
    duplicate. Returns the song's id.
    """
    prog = result.get("progression") or {}
    values = (
        result["bpm"],
        result["bpm_precise"],
        result["beat_offset"],
        result["key"],
        prog.get("degrees"),
        json.dumps(prog.get("chords", [])),
        int(bool(prog.get("is_loop"))),
        _now(),
    )
    # If anything in this block fails (e.g. the disk is full), the database
    # undoes its changes, so there's never a song without its data.
    with _connect() as conn:
        # The "?" placeholders are filled in safely by sqlite3. Never paste
        # values into SQL text yourself — that's how "SQL injection" happens.
        row = conn.execute(
            "SELECT id FROM songs WHERE filename = ? AND duration = ?",
            (filename, result["duration_seconds"]),
        ).fetchone()
        if row:
            song_id = row["id"]
            conn.execute(
                """UPDATE songs SET bpm = ?, bpm_precise = ?, beat_offset = ?, key = ?,
                   degrees = ?, chords = ?, is_loop = ?, analyzed_at = ? WHERE id = ?""",
                (*values, song_id),
            )
        else:
            song_id = conn.execute(
                """INSERT INTO songs (bpm, bpm_precise, beat_offset, key, degrees, chords,
                                      is_loop, analyzed_at, filename, duration, title)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*values, filename, result["duration_seconds"], title),
            ).lastrowid

        audio_file = f"{song_id}{os.path.splitext(audio_path)[1]}"
        shutil.copyfile(audio_path, os.path.join(AUDIO_DIR, audio_file))
        conn.execute("UPDATE songs SET audio_file = ? WHERE id = ?", (audio_file, song_id))
    return song_id


def _song_dict(row, midis):
    """A database row -> what the page needs."""
    return {
        "id": row["id"],
        "name": _name(row),
        "bpm": row["bpm"],
        "bpm_precise": row["bpm_precise"] or row["bpm"],
        "key": row["key"],
        "duration_seconds": row["duration"],
        "degrees": row["degrees"],
        "chords": json.loads(row["chords"] or "[]"),
        "is_loop": bool(row["is_loop"]),
        "analyzed_at": row["analyzed_at"],
        "has_audio": _existing(AUDIO_DIR, row["audio_file"]) is not None,
        "midis": midis,
    }


def list_songs():
    """All songs, newest first, each with its extracted MIDIs."""
    with _connect() as conn:
        songs = conn.execute("SELECT * FROM songs ORDER BY analyzed_at DESC, id DESC").fetchall()
        midis = conn.execute("SELECT song_id, kind, status, note_count FROM midis").fetchall()

    midis_by_song = {}
    for m in midis:
        midis_by_song.setdefault(m["song_id"], {})[m["kind"]] = {
            "status": m["status"],
            "note_count": m["note_count"],
        }
    return [_song_dict(s, midis_by_song.get(s["id"], {})) for s in songs]


def get_song(song_id):
    """One song, as in list_songs(), or None."""
    return next((s for s in list_songs() if s["id"] == song_id), None)


def get_audio(song_id):
    """What's needed to play or process a song again: a dict, or None."""
    with _connect() as conn:
        row = conn.execute("SELECT * FROM songs WHERE id = ?", (song_id,)).fetchone()
    path = _existing(AUDIO_DIR, row["audio_file"]) if row else None
    if path is None:
        return None
    return {
        "path": path,
        "name": _name(row),
        "bpm": row["bpm"],
        "bpm_precise": row["bpm_precise"],
        "beat_offset": row["beat_offset"],
    }


def set_bpm(song_id, bpm, bpm_precise):
    """You picked half/double time on the page -> remember your choice."""
    with _connect() as conn:
        conn.execute(
            "UPDATE songs SET bpm = ?, bpm_precise = ? WHERE id = ?", (bpm, bpm_precise, song_id)
        )


def rename_song(song_id, title):
    with _connect() as conn:
        conn.execute("UPDATE songs SET title = ? WHERE id = ?", (title, song_id))


def delete_song(song_id):
    """Remove a song, its MIDI records (CASCADE) and its files."""
    # Database first: even if a file can't be deleted, history stays correct.
    with _connect() as conn:
        row = conn.execute("SELECT audio_file FROM songs WHERE id = ?", (song_id,)).fetchone()
        conn.execute("DELETE FROM songs WHERE id = ?", (song_id,))
    if row and row["audio_file"]:
        _remove(os.path.join(AUDIO_DIR, row["audio_file"]))
    for kind in ("bass", "full"):
        _remove(midi_path_for(song_id, kind))


def top_progressions(limit=5):
    """Your most common progressions across all analyzed songs."""
    with _connect() as conn:
        rows = conn.execute(
            """SELECT degrees, COUNT(*) AS count FROM songs
               WHERE degrees IS NOT NULL AND is_loop = 1
               GROUP BY degrees ORDER BY count DESC, MAX(analyzed_at) DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    return [{"degrees": r["degrees"], "count": r["count"]} for r in rows]


# ------------------------------------------------------------- MIDIs ----


def midi_path_for(song_id, kind):
    """Where a song's MIDI file lives on disk, e.g. data/midi/12-bass.mid"""
    return os.path.join(MIDI_DIR, f"{song_id}-{kind}.mid")


def save_midi(song_id, kind, status, note_count):
    """Record an extracted MIDI (replacing an older one of the same kind)."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO midis (song_id, kind, status, note_count, path, created_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (song_id, kind) DO UPDATE SET
                 status = excluded.status, note_count = excluded.note_count,
                 created_at = excluded.created_at""",
            (song_id, kind, status, note_count, midi_path_for(song_id, kind), _now()),
        )


def get_midi(song_id, kind):
    """Returns (path, download_name) or None."""
    with _connect() as conn:
        row = conn.execute(
            """SELECT midis.path, songs.filename, songs.title FROM midis
               JOIN songs ON songs.id = midis.song_id
               WHERE midis.song_id = ? AND midis.kind = ?""",
            (song_id, kind),
        ).fetchone()
    if row is None or not os.path.exists(row["path"]):
        return None
    return row["path"], f"{_name(row)} ({kind}).mid"


# ------------------------------------------------------------ Videos ----


def find_video(filename, size):
    """The id of this exact video if it was converted before, else None."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT id FROM videos WHERE filename = ? AND size = ?", (filename, size)
        ).fetchone()
    video = get_video(row["id"]) if row else None
    return video["id"] if video and video["mp3_path"] else None


def save_video(filename, size, video_path, mp3_path):
    """
    Move a converted video and its MP3 into data/video. video_path is None
    for files without a picture (M4A, AAC). Returns the video's id.
    """
    with _connect() as conn:
        video_id = conn.execute(
            "INSERT INTO videos (filename, size, converted_at) VALUES (?, ?, ?)",
            (filename, size, _now()),
        ).lastrowid
        video_file = f"{video_id}{os.path.splitext(video_path)[1]}" if video_path else None
        mp3_file = f"{video_id}.mp3"
        shutil.move(mp3_path, os.path.join(VIDEO_DIR, mp3_file))
        if video_path:
            shutil.move(video_path, os.path.join(VIDEO_DIR, video_file))
        conn.execute(
            "UPDATE videos SET video_file = ?, mp3_file = ? WHERE id = ?",
            (video_file, mp3_file, video_id),
        )
    return video_id


def _video_dict(row):
    """Like a song: facts for the page, plus the paths app.py needs."""
    return {
        "id": row["id"],
        "name": _name(row),
        "title": row["title"],
        "filename": row["filename"],
        "converted_at": row["converted_at"],
        "video_path": _existing(VIDEO_DIR, row["video_file"]),
        "mp3_path": _existing(VIDEO_DIR, row["mp3_file"]),
    }


def get_video(video_id):
    with _connect() as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
    return _video_dict(row) if row else None


def list_videos():
    """All converted videos for the page, newest first."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM videos ORDER BY converted_at DESC, id DESC").fetchall()
    return [
        {
            "id": v["id"],
            "name": v["name"],
            "converted_at": v["converted_at"],
            "format": os.path.splitext(v["filename"])[1].lstrip(".").upper(),
            "video_size": _size(v["video_path"]),  # 0 = no video saved
            "mp3_size": _size(v["mp3_path"]),
        }
        for v in map(_video_dict, rows)
    ]


def rename_video(video_id, title):
    with _connect() as conn:
        conn.execute("UPDATE videos SET title = ? WHERE id = ?", (title, video_id))


def delete_video(video_id):
    """Remove a video and its MP3. A song analyzed from it has its own copy."""
    with _connect() as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))
    for name in (row["video_file"], row["mp3_file"]) if row else ():
        if name:
            _remove(os.path.join(VIDEO_DIR, name))
