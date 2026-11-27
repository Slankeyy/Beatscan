"""
history.py — remembers every song you analyzed and every MIDI you extracted.

It uses SQLite: a database that lives in a single file (data/beatscan.db)
and comes built into Python. A database is like a set of spreadsheets
("tables") that you talk to in a language called SQL:

  songs   one row per analyzed song:  filename, bpm, key, progression...
  midis   one row per extracted MIDI: which song, bass or full, file path

The .mid files themselves are saved in data/midi/. Your audio is NOT kept.
The data/ folder is in .gitignore: it's your personal history, not code.
"""

import json
import os
import sqlite3
from datetime import datetime

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
MIDI_DIR = os.path.join(DATA_DIR, "midi")
DB_PATH = os.path.join(DATA_DIR, "beatscan.db")


def _connect():
    """Open the database. row_factory lets us read columns by name."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # enforce song <-> midi links
    return conn


def init_db():
    """Create the folders and tables if they don't exist yet (safe to repeat)."""
    os.makedirs(MIDI_DIR, exist_ok=True)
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
            """
        )


def _now():
    return datetime.now().isoformat(timespec="seconds")


def save_song(filename, result):
    """
    Store an analysis result. Analyzing the same file again (same name and
    length) updates the old entry instead of adding a duplicate.
    Returns the song's id.
    """
    prog = result.get("progression") or {}
    values = (
        result["bpm"],
        result["key"],
        prog.get("degrees"),
        json.dumps(prog.get("chords", [])),
        int(bool(prog.get("is_loop"))),
        _now(),
    )
    with _connect() as conn:
        # The "?" placeholders are filled in safely by sqlite3. Never paste
        # values into SQL text yourself — that's how "SQL injection" happens.
        row = conn.execute(
            "SELECT id FROM songs WHERE filename = ? AND duration = ?",
            (filename, result["duration_seconds"]),
        ).fetchone()
        if row:
            conn.execute(
                """UPDATE songs SET bpm = ?, key = ?, degrees = ?, chords = ?,
                   is_loop = ?, analyzed_at = ? WHERE id = ?""",
                (*values, row["id"]),
            )
            return row["id"]
        cursor = conn.execute(
            """INSERT INTO songs (bpm, key, degrees, chords, is_loop, analyzed_at,
                                  filename, duration)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (*values, filename, result["duration_seconds"]),
        )
        return cursor.lastrowid


def set_bpm(song_id, bpm):
    """You picked half/double time on the page -> remember your choice."""
    with _connect() as conn:
        conn.execute("UPDATE songs SET bpm = ? WHERE id = ?", (bpm, song_id))


def song_exists(song_id):
    with _connect() as conn:
        return conn.execute("SELECT 1 FROM songs WHERE id = ?", (song_id,)).fetchone() is not None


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
            """SELECT midis.path, songs.filename FROM midis
               JOIN songs ON songs.id = midis.song_id
               WHERE midis.song_id = ? AND midis.kind = ?""",
            (song_id, kind),
        ).fetchone()
    if row is None or not os.path.exists(row["path"]):
        return None
    name = os.path.splitext(row["filename"])[0] + f" ({kind}).mid"
    return row["path"], name


def list_history():
    """All songs, newest first, each with its extracted MIDIs."""
    with _connect() as conn:
        songs = conn.execute("SELECT * FROM songs ORDER BY analyzed_at DESC").fetchall()
        midis = conn.execute("SELECT song_id, kind, status, note_count FROM midis").fetchall()

    midis_by_song = {}
    for m in midis:
        midis_by_song.setdefault(m["song_id"], {})[m["kind"]] = {
            "status": m["status"],
            "note_count": m["note_count"],
        }
    return [
        {
            "id": s["id"],
            "filename": s["filename"],
            "bpm": s["bpm"],
            "key": s["key"],
            "duration_seconds": s["duration"],
            "degrees": s["degrees"],
            "chords": json.loads(s["chords"] or "[]"),
            "is_loop": bool(s["is_loop"]),
            "analyzed_at": s["analyzed_at"],
            "midis": midis_by_song.get(s["id"], {}),
        }
        for s in songs
    ]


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


def delete_song(song_id):
    """Remove a song, its MIDI records (CASCADE) and its MIDI files."""
    # Database first: even if a file can't be deleted, history stays correct.
    with _connect() as conn:
        conn.execute("DELETE FROM songs WHERE id = ?", (song_id,))
    for kind in ("bass", "full"):
        path = midi_path_for(song_id, kind)
        try:
            os.remove(path)
        except FileNotFoundError:
            pass  # this kind was never extracted
        except PermissionError:
            pass  # file in use (Windows); harmless leftover, gets overwritten later
