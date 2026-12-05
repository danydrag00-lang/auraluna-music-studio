"""Non-destructive pitch-preserving audio variation renderer."""
import argparse
import math
import subprocess
import tempfile
from pathlib import Path

CODECS = {".wav": ["-c:a", "pcm_s24le"], ".m4a": ["-c:a", "aac", "-b:a", "256k"], ".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"]}

def render(source, destination, speed=1.0):
    source, destination = Path(source), Path(destination)
    if not math.isfinite(speed) or not 0.5 <= speed <= 1.5:
        raise ValueError("Speed must be 0.5–1.5")
    if not source.is_file():
        raise FileNotFoundError(source)
    if destination.suffix.lower() not in CODECS:
        raise ValueError("Choose WAV, M4A or MP3")
    if destination.exists() or source.resolve() == destination.resolve():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    filters = subprocess.check_output(["ffmpeg", "-hide_banner", "-filters"], text=True)
    if "rubberband" not in filters:
        raise RuntimeError("FFmpeg with Rubber Band is required")
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        temp = Path(directory) / destination.name
        af = f"rubberband=tempo={speed:.8f}:pitch=1:pitchq=quality:channels=together,alimiter=limit=0.89:level=false:latency=true"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0", "-af", af, *CODECS[destination.suffix.lower()], str(temp)], check=True)
        # Exclusive hard link prevents concurrent writers replacing an existing variation.
        destination.hardlink_to(temp)
    return destination

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()
    render(args.source, args.destination, args.speed)
