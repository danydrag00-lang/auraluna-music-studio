"""Candidate-selection brain for trained music generation.

Score diagnostics are explicit musical proxies, never a claim of human
listening or consciousness. Generation is delegated to a trained provider.
"""
import json
import math
import statistics
import sys
import subprocess
import tempfile
from pathlib import Path

PROFILES = {
    "deep_sleep": {"density": 2.0, "velocity": 48, "gap": 8.0},
    "peaceful_piano": {"density": 2.0, "velocity": 48, "gap": 8.0},
    "meditation": {"density": 3.0, "velocity": 55, "gap": 8.0},
    "luxury_spa": {"density": 3.5, "velocity": 58, "gap": 6.0},
    "indian_meditation": {"density": 3.0, "velocity": 60, "gap": 8.0},
    "study_focus": {"density": 4.0, "velocity": 65, "gap": 5.0},
}

def evaluate(midi, request):
    seconds = float(request["seconds"])
    profile = PROFILES.get(request.get("mood"), PROFILES["luxury_spa"])
    tracks = [t for t in midi.instruments if not t.is_drum and t.notes]
    notes = [n for t in tracks for n in t.notes]
    if not notes or {t.program for t in tracks} != set(request["programs"]):
        raise ValueError("Missing musical content or requested instruments")
    if any(not (0 <= n.start < n.end <= seconds+.05) for n in notes):
        raise ValueError("Invalid note timing")
    density = len(notes)/seconds
    velocity = statistics.mean(n.velocity for n in notes)
    spans = sorted((n.start,n.end) for n in notes)
    cursor = covered = gap = 0.0
    for start,end in spans:
        gap = max(gap,start-cursor)
        covered += max(0,end-max(cursor,start))
        cursor = max(cursor,end)
    gap = max(gap,seconds-cursor)
    leaps = []
    repeated = []
    for track in tracks:
        ordered = sorted(track.notes,key=lambda n:(n.start,n.pitch))
        # Compare successive non-overlapping events, not chord voices.
        steps = [abs(b.pitch-a.pitch) for a,b in zip(ordered,ordered[1:]) if b.start >= a.end-.03]
        leaps.extend(steps)
        if len(steps)>=8:
            repeated.append(sum(x==0 for x in steps)/len(steps))
    leap_fraction = sum(x>12 for x in leaps)/max(1,len(leaps))
    repeated_fraction = statistics.mean(repeated) if repeated else 0.0
    counts = {program: sum(len(t.notes) for t in tracks if t.program == program) for program in request["programs"]}
    shares = {program: count / len(notes) for program, count in counts.items()}
    # Note share is not loudness; sustained accompaniment may need few notes.
    dominant = max(shares.values())
    balance_penalty = max(0.0, dominant - .65) if len(counts) > 1 else 0.0
    density_ratio = density / profile["density"]
    concerns = []
    if density_ratio > 2.5 and request.get("mood") in ("deep_sleep", "peaceful_piano"):
        concerns.append("excessive note density for sleep")
    if len(counts) > 1 and dominant > .85:
        concerns.append("one instrument dominates note activity")
    penalties = {
        "instrument_activity": balance_penalty,
        "density": min(1.0,abs(math.log(max(density,.01)/profile["density"]))/2),
        "loud_touch": max(0,velocity-profile["velocity"])/80,
        "silence": min(1.0,max(0,gap-profile["gap"])/seconds),
        "large_leaps": leap_fraction,
        "repeated_pitch": max(0,repeated_fraction-.35),
        "coverage": max(0,.65-covered/seconds),
    }
    score = 100*(1-sum(penalties.values())/len(penalties))
    return {"score":round(score,3),"penalties":penalties,"density":density,
            "mean_velocity":velocity,"coverage":covered/seconds,
            "longest_gap":gap,"instrument_note_counts":counts,"instrument_note_shares":shares,
            "concerns":concerns,"eligible":not concerns,"artistic_approval":False}

def produce(request, output, provider, candidates=3, timeout=300):
    import pretty_midi
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    if not 1<=candidates<=5:
        raise ValueError("Choose 1–5 candidates")
    reports = []
    winner = None
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        for index in range(candidates):
            path = Path(tmp)/f"candidate_{index}.mid"
            brief = dict(request,seed=(int(request.get("seed",0))+index)%(2**31))
            input_path = path.with_suffix(".json")
            input_path.write_text(json.dumps(brief))
            try:
                subprocess.run([sys.executable,str(provider),str(input_path),str(path)],check=True,timeout=timeout)
                report = evaluate(pretty_midi.PrettyMIDI(str(path)),brief)
                report.update(candidate=index,seed=brief["seed"])
                reports.append(report)
                if report["eligible"] and (winner is None or report["score"]>winner[0]):
                    winner = (report["score"],path,index)
            except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
                reports.append({"candidate":index,"error":str(exc)})
        if winner is None:
            raise RuntimeError("No trained candidate passed eligibility: " + json.dumps(reports))
        # A minimum proxy score is a configurable engineering gate, not listening approval.
        if winner[0]<75:
            raise RuntimeError("No candidate passed the musical diagnostic gate")
        output.write_bytes(winner[1].read_bytes())
        return {"selected":winner[2],"candidates":reports,"artistic_approval":False,
                "method":"heuristic MIDI diagnostics; no audio listening"}
