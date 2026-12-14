"""
desktop.py — runs Beatscan as a desktop app, without VS Code or a terminal.

The Beatscan icon on the desktop starts this file. It:
  1. shows a small "Starting…" window (loading the audio libraries takes a while)
  2. starts the same Flask server as app.py, hidden, only reachable from this PC
  3. opens the page in its own window (Edge or Chrome in "app mode": no tabs,
     no address bar)
  4. stops the server when you close that window

There is no console to print to, so messages and errors go to data/desktop.log.

To (re)create the desktop icon:  uv run desktop.py --install
"""

import gc
import os
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
import urllib.request
from tkinter import messagebox

HOST = "127.0.0.1"  # this computer only
PORT = 5151  # not 5000, so it can run next to "uv run app.py"
URL = f"http://{HOST}:{PORT}/"

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(PROJECT_DIR, "data")
PROFILE_DIR = os.path.join(DATA_DIR, "window")  # our own browser profile
ICON_PATH = os.path.join(PROJECT_DIR, "static", "beatscan.ico")

BROWSERS = [
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
]


def open_window():
    """Open Beatscan in its own window."""
    for path in map(os.path.expandvars, BROWSERS):
        if os.path.exists(path):
            subprocess.Popen([
                path,
                f"--app={URL}",
                # A separate browser profile. Without it the window would join
                # your normal browser and we couldn't tell when it's closed.
                f"--user-data-dir={PROFILE_DIR}",
                "--window-size=820,940",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-mode",
            ])  # fmt: skip
            return
    raise RuntimeError("Beatscan needs Microsoft Edge or Google Chrome to show its window.")


def wait_until_closed():
    """
    Wait until the Beatscan window is closed.

    The browser keeps a file called "lockfile" in its profile folder while it's
    open. We watch that instead of the process we started, because Edge
    sometimes restarts itself right away as a new process.
    """
    lockfile = os.path.join(PROFILE_DIR, "lockfile")
    deadline = time.monotonic() + 30  # it may take a moment to appear
    while not os.path.exists(lockfile) and time.monotonic() < deadline:
        time.sleep(0.2)

    last_seen = time.monotonic()
    while time.monotonic() - last_seen < 3:  # gone for 3 seconds = really closed
        if os.path.exists(lockfile):
            last_seen = time.monotonic()
        time.sleep(0.2)


def claim_port():
    """Reserve our port. Returns None if it's taken (Beatscan is already open)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind((HOST, PORT))
    except OSError:
        sock.close()
        return None
    return sock


def beatscan_is_running():
    try:
        with urllib.request.urlopen(URL, timeout=3) as page:
            return b"<title>Beatscan</title>" in page.read()
    except OSError:
        return False


def load_server(sock):
    """Import the app (the slow part) and connect it to our port."""
    from werkzeug.serving import make_server

    from app import app

    sock.listen()
    return make_server(HOST, PORT, app, threaded=True, fd=sock.fileno())


def load_with_splash(sock):
    """Run load_server in the background while a small window is showing."""
    outcome = {}

    def work():
        try:
            outcome["server"] = load_server(sock)
        except Exception as e:
            outcome["error"] = e

    root = tk.Tk()
    root.title("Beatscan")
    root.iconbitmap(ICON_PATH)
    root.configure(bg="#0f1115")
    root.resizable(False, False)
    x, y = (root.winfo_screenwidth() - 320) // 2, (root.winfo_screenheight() - 130) // 2
    root.geometry(f"320x130+{x}+{y}")
    tk.Label(root, text="Beatscan", font=("Segoe UI", 20, "bold"), bg="#0f1115", fg="#e8eaed").pack(pady=(26, 2))
    tk.Label(root, text="Starting…", font=("Segoe UI", 10), bg="#0f1115", fg="#8b93a1").pack()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()

    def check():
        if thread.is_alive():
            root.after(100, check)
        else:
            root.destroy()

    check()
    root.mainloop()

    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("server")  # None if you closed the "Starting…" window


def run():
    sock = claim_port()
    if sock is None:
        if beatscan_is_running():
            open_window()
        # Otherwise another copy is still starting; its window is on the way.
        return

    server = load_with_splash(sock)
    gc.collect()  # free the "Starting…" window now: tkinter must be cleaned up in this thread
    if server is None:
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    open_window()
    wait_until_closed()
    server.shutdown()


def install():
    """Put a Beatscan icon on the desktop."""
    script = """
    $file = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Beatscan.lnk'
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($file)
    $s.TargetPath = $env:BS_PYTHON
    $s.Arguments = '"' + $env:BS_SCRIPT + '"'
    $s.WorkingDirectory = $env:BS_DIR
    $s.IconLocation = $env:BS_ICON
    $s.Description = 'BPM, key, chords and MIDI from a track'
    $s.Save()
    Write-Output "Created $file"
    """
    env = os.environ | {
        # pythonw.exe is Python without a console window
        "BS_PYTHON": os.path.join(PROJECT_DIR, ".venv", "Scripts", "pythonw.exe"),
        "BS_SCRIPT": os.path.abspath(__file__),
        "BS_DIR": PROJECT_DIR,
        "BS_ICON": ICON_PATH,
    }
    subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, check=True)


if __name__ == "__main__":
    if "--install" in sys.argv:
        install()
    else:
        os.makedirs(DATA_DIR, exist_ok=True)
        sys.stdout = sys.stderr = open(
            os.path.join(DATA_DIR, "desktop.log"), "a", encoding="utf-8", buffering=1
        )
        try:
            run()
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror("Beatscan", f"Beatscan could not start.\n\n{e}\n\nDetails: data\\desktop.log")
