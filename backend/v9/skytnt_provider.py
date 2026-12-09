"""Headless SkyTNT inference provider for trained_composer.generate.
Requires a local checkout of upstream revision f504d5cb58f769ab0f2909c679238f6621034573
and a compatible safetensors checkpoint with config.json beside it.
No model download or rule-based fallback is performed.
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

_MODEL = None
_MPS_FAILED = False

def select_device(torch):
    if torch.cuda.is_available():return "cuda"
    if not _MPS_FAILED and os.environ.get("AURALUNA_DEVICE","auto")!="cpu" and getattr(torch.backends,"mps",None) is not None and torch.backends.mps.is_available():return "mps"
    return "cpu"

def generate(request_path, output_path):
    global _MODEL, _MPS_FAILED
    import torch
    device=select_device(torch)
    try:
        return _generate(request_path,output_path,device)
    except (RuntimeError,NotImplementedError,TypeError,AssertionError) as exc:
        if device!="mps":raise
        print(f"MPS unavailable for this model: {exc}; retrying on CPU",flush=True)
        _MPS_FAILED=True
        _MODEL=None
        import gc
        gc.collect()
        torch.mps.empty_cache()
    return _generate(request_path,output_path,"cpu")

def _generate(request_path, output_path,device):
    global _MODEL
    request_path, output_path = Path(request_path), Path(output_path)
    request = json.loads(request_path.read_text())
    checkout = Path(os.environ["AURALUNA_SKYTNT_SOURCE"]).resolve()
    weights = Path(os.environ["AURALUNA_SKYTNT_WEIGHTS"]).resolve()
    if not (checkout / "app.py").is_file() or weights.suffix != ".safetensors" or not weights.is_file():
        raise RuntimeError("Missing SkyTNT checkout or safetensors model")
    if str(checkout) not in sys.path:sys.path.insert(0, str(checkout))
    import torch
    import numpy as np
    import pretty_midi
    import app as upstream
    import MIDI
    programs = request["programs"]
    seconds = float(request["seconds"])
    bpm = int(request.get("bpm", 60))
    if not 1 <= len(programs) <= 15 or len(set(programs)) != len(programs) or any(type(p) is not int or not 0 <= p <= 127 for p in programs):
        raise ValueError("Specify 1–15 unique General MIDI programs")
    if not 15 <= seconds <= 120 or not 30 <= bpm <= 140:
        raise ValueError("Supported duration 15–120 seconds and tempo 30–140 BPM")
    print(f"Neural compute device: {device.upper()}",flush=True)
    key=(str(checkout),str(weights),device)
    if _MODEL!=key:
        import time
        started=time.monotonic()
        upstream.opt = SimpleNamespace(device=device)
        if upstream.load_model(str(weights), "auto", None) != "success":
            raise RuntimeError("SkyTNT checkpoint configuration unavailable")
        _MODEL=key
        print(f"PERF neural model load: {time.monotonic()-started:.1f}s",flush=True)
    else:print("PERF reusing loaded neural model",flush=True)
    tok = upstream.tokenizer
    channels = [c for c in range(16) if c != 9][:len(programs)]
    prompt = [[tok.bos_id] + [tok.pad_id] * (tok.max_token_seq - 1)]
    prompt.append(tok.event2tokens(["set_tempo", 0, 0, 0, bpm]))
    for i, (channel, program) in enumerate(zip(channels, programs)):
        prompt.append(tok.event2tokens(["patch_change", 0, 0, i+1, channel, program]))
    rows = list(prompt)
    seed = int(request.get("seed", 0)) % (2**31)
    torch.manual_seed(seed)
    np.random.seed(seed)
    # The pinned upstream API was verified in Kaggle without a generator kwarg.
    event_budget = int(request.get("event_budget", max(128, int(seconds*12))))
    if not 32 <= event_budget <= 4000:
        raise ValueError("Invalid event budget")
    sampling = request.get("sampling", {})
    temperature = float(sampling.get("temperature", .85))
    top_p = float(sampling.get("top_p", .95))
    top_k = int(sampling.get("top_k", 32))
    if not .5 <= temperature <= 1.4 or not .8 <= top_p <= 1 or not 8 <= top_k <= 128:
        raise ValueError("Invalid sampling settings")
    print(f"Neural sampling: temperature={temperature}, top_p={top_p}, top_k={top_k}", flush=True)
    early_stop=os.environ.get("AURALUNA_LOCAL_REUSE")=="1" and request.get("mood")=="deep_sleep" and programs==[0]
    generated=0
    selected_prefix=None
    local_sleep=early_stop
    # Generate a compact original score; the producer stretches its rhythm uniformly.
    source_seconds=seconds*(.58 if local_sleep else 1.)
    if local_sleep:event_budget=min(event_budget,max(128,int(seconds*5)))
    import time
    inference_started=time.monotonic()
    with torch.inference_mode():
        stream=upstream.generate(np.asarray(prompt, dtype=np.int64),
                batch_size=1, max_len=min(4096, len(prompt)+event_budget),
                temp=temperature, top_p=top_p, top_k=top_k, disable_patch_change=True,
                disable_channels=[c for c in range(16) if c not in channels])
        try:
            for token in stream:
                rows.append(token[0].tolist())
                generated+=1
                # Decode occasional prefixes to measure actual score time, rather than
                # assuming event count equals duration. Stop only beyond the crop point.
                if early_stop and generated>=64 and generated%32==0:
                    import io
                    try:
                        preview=pretty_midi.PrettyMIDI(io.BytesIO(MIDI.score2midi(tok.detokenize(rows))))
                        latest=max((n.start for t in preview.instruments if not t.is_drum for n in t.notes),default=0.)
                    except (ValueError,IndexError,KeyError,EOFError,TypeError):
                        continue
                    # A prefix with too many notes cannot become sparse by adding
                    # further events. Try a complete quiet-boundary phrase first.
                    # Keep its original notes and defer the performance edit.
                    note_count=sum(n.start<seconds for t in preview.instruments if not t.is_drum for n in t.notes)
                    if note_count>int(3.5*seconds):
                        from producer_brain import recover_sleep_phrase
                        recovered=recover_sleep_phrase(preview,request)
                        if recovered is not None:
                            boundary=recovered[1]["phrase_recovery"]["boundary_seconds"]
                            for track in preview.instruments:
                                track.notes=[n for n in track.notes if n.end<=boundary+1e-7]
                                track.control_changes=[c for c in track.control_changes if c.time<=boundary]
                            selected_prefix=preview
                            print(f"PERF recovered sparse neural prefix after {generated} events",flush=True)
                            break
                        print(f"PERF early density rejection: {note_count} notes after {generated} events",flush=True)
                        raise ValueError("Neural candidate exceeded sleep note budget before a recoverable phrase boundary")
                    if latest>=source_seconds+1.0:
                        print(f"PERF duration reached: {generated}/{event_budget} events",flush=True)
                        break
        finally:
            if hasattr(stream,"close"):stream.close()
    print(f"PERF neural inference: {time.monotonic()-inference_started:.1f}s; {generated} events; device={device}",flush=True)
    raw = output_path.with_suffix(".raw.mid")
    try:
        if selected_prefix is not None:
            midi=selected_prefix
        else:
            raw.write_bytes(MIDI.score2midi(tok.detokenize(rows)))
            midi = pretty_midi.PrettyMIDI(str(raw))
        for track in midi.instruments:
            cutoff=seconds if selected_prefix is not None else source_seconds
            track.notes = [n for n in track.notes if n.start < cutoff and (not local_sleep or n.end<=cutoff)]
            for note in track.notes:
                note.end = min(note.end, cutoff)
        midi.instruments = [t for t in midi.instruments if t.notes and not t.is_drum]
        if max((n.end for t in midi.instruments for n in t.notes),default=0.) < seconds*(.56 if local_sleep else .8):
            raise RuntimeError("Model ended too early; reject rather than loop")
        if {t.program for t in midi.instruments} != set(programs):
            raise RuntimeError(f"Model instrument mismatch: requested={sorted(programs)}, actual={sorted({t.program for t in midi.instruments})}")
        midi.write(str(output_path))
    finally:
        raw.unlink(missing_ok=True)

if __name__ == "__main__":
    generate(*sys.argv[1:3])
