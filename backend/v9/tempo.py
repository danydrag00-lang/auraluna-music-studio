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
        af = f"rubberband=tempo={speed:.8f}:pitch=1:transients=smooth:detector=soft:phase=laminar:window=long:smoothing=on:pitchq=quality:channels=together,alimiter=limit=0.89:level=false:latency=true"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0", "-af", af, *CODECS[destination.suffix.lower()], str(temp)], check=True)
        # Exclusive hard link prevents concurrent writers replacing an existing variation.
        destination.hardlink_to(temp)
    return destination

def render_stems(stems, destination, speeds=None, gains=None, keep_duration=False):
    """Render aligned, separately recorded dry stems; no source separation.

    Each stem retains its own pitch. Nature defaults to 1x just like every
    unspecified track. Preserve duration using a crossfaded repeat or fade-out.
    Limited to short editable productions to bound decoded memory.
    """
    import numpy as np
    import soundfile as sf
    stems = {k: Path(v) for k, v in stems.items()}
    destination = Path(destination)
    speeds, gains = speeds or {}, gains or {}
    if not stems or len(stems) > 15 or set(speeds) - stems.keys() or set(gains) - stems.keys():
        raise ValueError("Invalid stem selection")
    if destination.suffix.lower() not in CODECS:
        raise ValueError("Choose WAV, M4A or MP3")
    if destination.exists() or any(p.resolve() == destination.resolve() for p in stems.values()):
        raise FileExistsError(destination)
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0.5 <= v <= 1.5 for v in speeds.values()):
        raise ValueError("Invalid stem speed")
    if any(type(v) not in (int, float) or not math.isfinite(v) or not -60 <= v <= 0 for v in gains.values()):
        raise ValueError("Invalid stem gain")
    infos = [sf.info(p) for p in stems.values()]
    if any(i.channels != 2 or i.samplerate != 48000 or not 0 < i.duration <= 120.05 for i in infos):
        raise ValueError("Expected stereo 48 kHz stems no longer than two minutes")
    original = min(i.frames for i in infos)
    if max(i.frames for i in infos) - original > 2400:
        raise ValueError("Stem durations differ")
    lengths = {k: round(original / speeds.get(k, 1)) for k in stems}
    # The longest instrumental track defines the natural adjusted duration.
    musical = [n for k, n in lengths.items() if not k.startswith("nature_")]
    target = original if keep_duration else max(musical or list(lengths.values()))
    destination.parent.mkdir(parents=True, exist_ok=True)
    mix = np.zeros((target, 2), dtype=np.float32)
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        temp = Path(directory)
        for j, (name, path) in enumerate(stems.items()):
            # -60 dB is the editor mute sentinel, not a quiet residual signal.
            if gains.get(name, 0) == -60:
                continue
            speed = speeds.get(name, 1)
            if speed != 1:
                stretched = temp / f"stem_{j}.wav"
                render(path, stretched, speed)
                path = stretched
            data, rate = sf.read(path, dtype="float32", always_2d=True)
            if rate != 48000 or not len(data) or not np.isfinite(data).all():
                raise ValueError("Invalid stretched audio")
            n = len(data)
            # Extend shortened tracks without gaps; blend adjacent phrase boundaries.
            if n < target:
                fade = min(rate * 2, n // 4)
                if fade < 1:
                    raise ValueError("Stem too short for crossfade")
                expanded = np.zeros((target, 2), dtype=np.float32)
                expanded[:n] = data
                end = n
                ramp = np.linspace(0, 1, fade, dtype=np.float32)[:, None]
                while end < target:
                    start = end - fade
                    expanded[start:end] = expanded[start:end] * (1-ramp) + data[:fade] * ramp
                    count = min(n-fade, target-end)
                    expanded[end:end+count] = data[fade:fade+count]
                    end += count
                data = expanded
            else:
                data = data[:target].copy()
            fade = min(rate, target // 4)
            if fade:
                data[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
            mix += data * (10 ** (gains.get(name, 0) / 20))
        peak = float(np.max(np.abs(mix)))
        if not math.isfinite(peak) or peak < 1e-7:
            raise ValueError("Invalid or silent mix")
        mix *= min(1, 0.85 / peak)
        master = temp / "mix.wav"
        sf.write(master, mix, 48000, subtype="PCM_24")
        encoded = temp / ("export" + destination.suffix.lower())
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(master), *CODECS[destination.suffix.lower()], str(encoded)], check=True)
        destination.hardlink_to(encoded)
    return destination

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()
    render(args.source, args.destination, args.speed)
