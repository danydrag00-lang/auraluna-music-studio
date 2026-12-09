"""Run with existing model and licensed acoustic assets mounted.
No downloads, deployment or artistic approval claims.
"""
import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--weights", required=True)
    p.add_argument("--expansion", required=True)
    p.add_argument("--seconds", type=int, default=15, choices=range(15, 121))
    a = p.parse_args()
    env = dict(os.environ, AURALUNA_ROOT=str(Path(a.root).resolve()),
               AURALUNA_SKYTNT_SOURCE=str(Path(a.source).resolve()),
               AURALUNA_SKYTNT_WEIGHTS=str(Path(a.weights).resolve()),
               AURALUNA_EXPANSION=str(Path(a.expansion).resolve()))
    for key in ("AURALUNA_ROOT", "AURALUNA_SKYTNT_SOURCE", "AURALUNA_SKYTNT_WEIGHTS", "AURALUNA_EXPANSION"):
        if not Path(env[key]).exists():
            raise FileNotFoundError(key + ": " + env[key])
    job = "trainedtest" + uuid.uuid4().hex[:8]
    cmd = [sys.executable, str(Path(__file__).with_name("produce.py")),
           "--engine", "trained", "--preset", "luxury_spa",
           "--instruments", "steinway_b,concert_harp,cello_section",
           "--nature", "none", "--seconds", str(a.seconds),
           "--format", "wav", "--mastering", "spa", "--max-sections", "10", "--job", job]
    subprocess.run(cmd, env=env, check=True)
    folder = Path(a.root) / "jobs" / job
    reports = []
    for path in folder.rglob("*.json"):
        data = json.loads(path.read_text())
        if isinstance(data, dict) and data.get("engine") == "trained" and "quality" in data:
            reports.append((path, data))
    if len(reports) != 1:
        raise RuntimeError("Expected one trained production quality manifest")
    path, data = reports[0]
    quality = data["quality"]
    if quality["release_verification"]["status"] != "verified":
        raise RuntimeError("Release gate failed")
    if any(quality["instrument_coverage"].get(n, 0) < 1 for n in ("steinway_b", "concert_harp", "cello_section")):
        raise RuntimeError("Instrument coverage failed")
    output = path.parent / data["file"]
    if not output.is_file():
        raise FileNotFoundError(output)
    import soundfile as sf
    info = sf.info(output)
    if info.samplerate != 48000 or info.channels != 2 or info.frames != a.seconds * 48000:
        raise RuntimeError("Unexpected export properties")
    print(json.dumps({"status": "technical_acceptance_passed", "file": str(output),
                      "report": str(path), "artistic_approval": False}, indent=2))

if __name__ == "__main__":
    main()
