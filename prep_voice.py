#!/usr/bin/env python3
"""
Convert and trim any audio/video clip into a clean mono 24kHz WAV reference
for Akari or Shiori voice cloning.

Usage:
  prep_voice.py akari /path/to/clip.mp4 [--start 00:05] [--duration 10]
  prep_voice.py shiori /path/to/clip.mp3 [--start 00:12] [--duration 10]
"""
import argparse
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VOICES_DIR = BASE_DIR / "voices"


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare a voice reference WAV for Hey Akari/Shiori")
    parser.add_argument("character", help="Which character voice to save (e.g. akari, goku)")
    parser.add_argument("input_file", help="Path to source audio/video file (.wav, .mp3, .mp4, .mkv, .webm, etc.)")
    parser.add_argument("--start", default="0", help="Start timestamp (e.g. 00:05 or 5.5)")
    parser.add_argument("--duration", default="10", help="Clip length in seconds (recommended: 6-12)")
    args = parser.parse_args()

    src = Path(args.input_file).expanduser().resolve()
    if not src.exists():
        print(f"Error: file not found: {src}", file=sys.stderr)
        sys.exit(1)

    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    out = VOICES_DIR / f"{args.character}.wav"

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        str(args.start),
        "-i",
        str(src),
        "-t",
        str(args.duration),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "24000",
        "-af",
        "loudnorm",
        str(out),
    ]
    subprocess.run(cmd, check=True)
    print(f"Saved clean voice reference to: {out}")


if __name__ == "__main__":
    main()
