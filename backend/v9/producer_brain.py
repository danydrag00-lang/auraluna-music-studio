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

def phrase_repetition(tracks, seconds):
    """Compare pitch, program and onset patterns at plausible phrase lags.
    Quantise to 125 ms. Ignore silence.
    This is an engineering proxy, not a judgement of artistic originality.
    """
    from collections import Counter
    events = Counter((t.program, n.pitch, round(n.start*8))
                     for t in tracks for n in t.notes)
    best = 0.0
    best_lag = None
    for lag in range(16, min(256, int(seconds*8/3))+1):
        earlier = Counter({(p,k,b):v for (p,k,b),v in events.items()
                           if b < seconds*8-lag})
        later = Counter({(p,k,b-lag):v for (p,k,b),v in events.items()
                         if b >= lag})
        denom = max(sum(earlier.values()), sum(later.values()))
        if denom < 24:
            continue
        matched = sum((earlier & later).values())
        score = matched/denom
        if score > best:
            best, best_lag = score, lag/8
    return {"max_match":best,"lag_seconds":best_lag,
            "method":"quantised program/pitch/onset recurrence"}

def shape_sleep(midi, request):
    """Preserve neural harmony and timing; tame dynamics and same-key stacking."""
    if request.get("mood") != "deep_sleep" or request["programs"] != [0]:
        return
    tracks = [t for t in midi.instruments if not t.is_drum and t.program == 0]
    notes = sorted([n for t in tracks for n in t.notes], key=lambda n:(n.start,n.pitch))
    if not notes:
        return
    # Remove unintended leading model silence without changing relative phrasing.
    offset=max(0.,notes[0].start-.15)
    for n in notes:
        n.start-=offset;n.end-=offset
    center = statistics.median(n.velocity for n in notes)
    groups = []
    for n in notes:
        if not groups or n.start-groups[-1][0].start > .055:
            groups.append([])
        groups[-1].append(n)
    # Keep harmony, bass and melodic top voice. Remove only duplicate attacks.
    kept = []
    for group in groups:
        unique = {}
        for n in group:
            if n.pitch not in unique or n.velocity > unique[n.pitch].velocity:
                unique[n.pitch] = n
        voicing = sorted(unique.values(), key=lambda n:n.pitch)
        if len(voicing)>5:
            voicing = voicing[:1]+sorted(voicing[1:-1],key=lambda n:n.velocity,reverse=True)[:3]+voicing[-1:]
        top = max(n.pitch for n in voicing)
        for n in voicing:
            emphasis = 4 if n.pitch==top else -3
            n.velocity = max(26,min(66,round(43+.65*(n.velocity-center)+emphasis)))
            n.end = min(n.end,n.start+3.5)
            kept.append(n)
    # End a previous key before its next attack; different pitches may overlap.
    last = {}
    for n in sorted(kept,key=lambda n:n.start):
        previous = last.get(n.pitch)
        if previous is not None and previous.end>n.start:
            previous.end = n.start
        last[n.pitch] = n
    tracks[0].notes = [n for n in kept if n.end>n.start+.005]
    for t in tracks[1:]:
        t.notes=[]
    for t in tracks:
        t.control_changes=[c for c in t.control_changes if c.number!=64]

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
    if request.get("mood") == "deep_sleep" and request["programs"] == [0] and density > 3.5:
        concerns.append("excessive solo sleep note density")
    if density_ratio > 2.5 and request.get("mood") in ("deep_sleep", "peaceful_piano"):
        concerns.append("excessive note density for sleep")
    if len(counts) > 1 and dominant > .85:
        concerns.append("one instrument dominates note activity")
    if request.get("mood") == "deep_sleep" and request["programs"] == [0]:
        if min(n.start for n in notes)>1.0: concerns.append("delayed opening")
        if len({n.pitch for n in notes}) < 5: concerns.append("insufficient melodic variety")
        if gap > 6: concerns.append("extended score gap")
    recurrence = phrase_repetition(tracks, seconds)
    if seconds >= 30 and recurrence["max_match"] >= .80:
        concerns.append("excessive repeated multi-instrument note pattern")
    penalties = {
        "phrase_repetition": max(0., (recurrence["max_match"]-.35)/.65),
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
            "phrase_repetition":recurrence,"concerns":concerns,"eligible":not concerns,"artistic_approval":False}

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
            # Vary sampling across candidates and outer production retries.
            profiles = ((.85,.95,32), (1.02,.97,64), (1.15,.98,96))
            profile_index = (int(request.get("retry", 0)) + index) % len(profiles)
            temperature, top_p, top_k = profiles[profile_index]
            brief["sampling"] = dict(temperature=temperature, top_p=top_p, top_k=top_k)
            input_path.write_text(json.dumps(brief))
            try:
                if provider.name=="skytnt_provider.py" and __import__("os").environ.get("AURALUNA_LOCAL_REUSE")=="1":
                    from skytnt_provider import generate
                    generate(input_path,path)
                else:
                    subprocess.run([sys.executable,str(provider),str(input_path),str(path)],check=True,timeout=timeout)
                midi = pretty_midi.PrettyMIDI(str(path))
                original_report = evaluate(midi, brief)
                shape_sleep(midi, brief)
                report = evaluate(midi,brief)
                if original_report["phrase_repetition"]["max_match"] >= .80 and brief["seconds"] >= 30:
                    report["concerns"].append("original neural score excessively repetitive")
                    report["eligible"] = False
                report["original_neural_density"] = original_report["density"]
                report["sleep_performance_edit"] = brief.get("mood") == "deep_sleep" and brief["programs"] == [0]
                midi.write(str(path))
                report.update(candidate=index,seed=brief["seed"],sampling=brief["sampling"])
                reports.append(report)
                if report["eligible"] and (winner is None or report["score"]>winner[0]):
                    winner = (report["score"],path,index)
                    # Local fast path only accepts a strong candidate after all existing MIDI gates.
                    if __import__("os").environ.get("AURALUNA_LOCAL_REUSE")=="1" and report["score"]>=90:
                        break
            except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
                reports.append({"candidate":index,"seed":brief["seed"],"sampling":brief["sampling"],"error":str(exc)})
        if winner is None:
            raise RuntimeError("No trained candidate passed eligibility: " + json.dumps(reports))
        # A minimum proxy score is a configurable engineering gate, not listening approval.
        if winner[0]<75:
            raise RuntimeError("No candidate passed the musical diagnostic gate")
        output.write_bytes(winner[1].read_bytes())
        return {"selected":winner[2],"candidates":reports,"artistic_approval":False,
                "method":"heuristic MIDI diagnostics; no audio listening"}
