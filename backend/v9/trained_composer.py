"""Fail-closed adapter for an externally installed trained MIDI composer.

The provider must accept a JSON request path and output MIDI path. No
rule-based fallback, network download, or model licence claim is made here.
"""
import json
import os
import subprocess
from pathlib import Path

def generate(request, output, provider, timeout=300):
    import pretty_midi
    output = Path(output).resolve()
    provider = Path(provider).resolve()
    if not provider.is_file():
        raise RuntimeError("Trained composer provider is not installed")
    if output.exists():
        raise FileExistsError(output)
    request_path = output.with_suffix(".request.json")
    request_path.write_text(json.dumps(request), encoding="utf-8")
    try:
        subprocess.run([str(provider), str(request_path), str(output)],
                       check=True, timeout=timeout)
        midi = pretty_midi.PrettyMIDI(str(output))
        tracks = [t for t in midi.instruments if not t.is_drum and t.notes]
        if not tracks:
            raise ValueError("Trained composer returned no pitched notes")
        requested = set(request.get("programs", []))
        actual = {t.program for t in tracks}
        if not requested.issubset(actual):
            raise ValueError("Trained composition lacks requested MIDI programs")
        duration = float(request["seconds"])
        if not 0 < duration <= 600:
            raise ValueError("Unsupported composition duration")
        for track in tracks:
            for note in track.notes:
                if not 0 <= note.start < note.end <= duration + .05:
                    raise ValueError("Invalid note timing in trained composition")
        return {"status": "midi_validated", "programs": sorted(actual),
                "notes": sum(len(t.notes) for t in tracks),
                "artistic_approval": False}
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    finally:
        request_path.unlink(missing_ok=True)
