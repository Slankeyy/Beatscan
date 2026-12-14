"""
converter.py — turns a video (MP4, MOV, ...) into an MP3.

We use ffmpeg, the standard tool for audio/video that almost every media
app uses under the hood. The "imageio-ffmpeg" package ships a ready-made
ffmpeg program, so nothing has to be installed by hand.

ffmpeg is a separate program, not Python code. We run it the same way you
would type it in a terminal, using Python's "subprocess" module:

    ffmpeg -y -i video.mp4 -vn -c:a libmp3lame -b:a 320k song.mp3
"""

import subprocess

import imageio_ffmpeg

# Files we can pull audio out of. (.m4a/.aac are audio-only, but librosa
# can't read them directly — converting them to MP3 makes them usable.)
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4a", ".aac"}
AUDIO_ONLY = {".m4a", ".aac"}  # no picture, so there's no video worth keeping


class ConversionError(Exception):
    """Something went wrong that the user should be told about."""


def convert_to_mp3(input_path, output_path, bitrate="320k"):
    """Extract the audio track of input_path and save it as an MP3."""
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),  # path to the bundled ffmpeg program
        "-y",  # overwrite the output file if it exists
        "-i", input_path,  # input file
        "-vn",  # "no video": drop the picture, keep only sound
        "-c:a", "libmp3lame",  # audio codec: the standard MP3 encoder
        "-b:a", bitrate,  # quality: 320k = highest standard MP3 quality
        output_path,
    ]  # fmt: skip
    # CREATE_NO_WINDOW: in the desktop app, ffmpeg would otherwise pop up a black console.
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # only exists on Windows
    result = subprocess.run(
        command, capture_output=True, encoding="utf-8", errors="replace", creationflags=no_window
    )

    if result.returncode != 0:  # 0 means success; anything else is an error
        if "does not contain any stream" in result.stderr:
            raise ConversionError("This file has no audio track.")
        last_line = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else ""
        raise ConversionError(f"ffmpeg could not convert this file. {last_line}")


# Test without the website:
#   uv run converter.py video.mp4 song.mp3
if __name__ == "__main__":
    import sys

    convert_to_mp3(sys.argv[1], sys.argv[2])
    print("Saved", sys.argv[2])
