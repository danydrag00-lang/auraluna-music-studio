"""Candidate-selection brain for trained music generation.

Score diagnostics are explicit musical proxies, never a claim of human
listening or consciousness. Generation is delegated to a trained provider.
"""
import json
import os
import math
import statistics
import sys
import subprocess
import tempfile
from pathlib import Path

PROFILES = {
    "deep_sleep": {"density": 2.3, "velocity": 48, "gap": 8.0},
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

def consolidate_piano_keys(midi):
    """Merge physically simultaneous identical keys, preserving distinct reattacks."""
    tracks=[t for t in midi.instruments if not t.is_drum and t.program==0]
    ordered=sorted(((n,t) for t in tracks for n in t.notes),key=lambda pair:(pair[0].start,pair[0].pitch))
    last={};removed=set()
    for n,t in ordered:
        p=last.get(n.pitch)
        if p is not None and n.start-p.start<=.005 and n.start<p.end:
            p.end=max(p.end,n.end)
            p.velocity=max(p.velocity,n.velocity)
            removed.add(id(n))
        else:last[n.pitch]=n
    for t in tracks:t.notes=[n for n in t.notes if id(n) not in removed]
    return len(removed)

def shape_sleep(midi, request):
    """Edit performance globally, preserving neural notes and chord membership."""
    if request.get("mood") != "deep_sleep" or request["programs"] != [0]:
        return
    consolidate_piano_keys(midi)
    tracks=[t for t in midi.instruments if not t.is_drum and t.program==0]
    notes=sorted([n for t in tracks for n in t.notes],key=lambda n:(n.start,n.pitch))
    if not notes:return
    seconds=float(request["seconds"])
    first=notes[0].start
    end=max(n.end for n in notes)
    # Uniform time transformation preserves rhythm, relative durations and chords.
    span=max(.01,end-first)
    scale=(seconds-.65)/span
    if not .85<=scale<=(3.2 if request.get("compact_neural_phrase") else 1.8):raise ValueError("Neural phrase length unsuitable for gentle performance")
    pitches=[n.pitch for n in notes]
    shifts=[s for s in (-24,-12,0,12,24) if min(pitches)+s>=28 and max(pitches)+s<=88]
    if not shifts:raise ValueError("Neural piano register too wide")
    shift=min(shifts,key=lambda s:abs(statistics.median(pitches)+s-59)+.15*abs(s))
    center=statistics.median(n.velocity for n in notes)
    gentle=os.environ.get("AURALUNA_SLEEP_TOUCH")=="gentle"
    for n in notes:
        n.start=.12+(n.start-first)*scale
        n.end=.12+(n.end-first)*scale
        n.pitch+=shift
        n.velocity=max(22,min(65,round((36 if gentle else 39)+.90*(n.velocity-center))))
    consolidate_piano_keys(midi)
    notes=sorted([n for t in tracks for n in t.notes],key=lambda n:(n.start,n.pitch))
    # Preserve rolled chords and melodic notes. Only resolve overlapping reattacks
    # on the same key, which cannot be played as separate voices on a piano.
    last={}
    for n in notes:
        previous=last.get(n.pitch)
        if previous is not None and previous.end>n.start:
            if n.start<=previous.start+.005:
                raise ValueError("Duplicate simultaneous neural key")
            previous.end=n.start
        last[n.pitch]=n
    for t in tracks:
        # Preserve model-generated damper gestures on the same time axis as notes.
        controls=[]
        for c in getattr(t,"control_changes",[]):
            if c.number==64 and first<=c.time<=end:
                c.time=.12+(c.time-first)*scale
                controls.append(c)
        t.control_changes=controls

def advisory_mode(request):
    return bool(request.get("continuous_music") and request.get("mood")=="deep_sleep" and request.get("programs")==[0])

def rank_music(report):
    # The diagnostic score is a preference, not a release certificate.
    return report["score"]-9*len(report.get("concerns",[]))

def compact_sleep_phrase(midi, request):
    """Choose a complete onset-group prefix; preserve all its pitches.
    Release notes at the final phrase boundary, never thin individual notes."""
    import copy
    seconds=float(request["seconds"])
    notes=sorted((n for t in midi.instruments for n in t.notes),key=lambda n:(n.start,n.pitch))
    if not notes:return None
    first=notes[0].start
    groups=[]
    for n in notes:
        if not groups or n.start-groups[-1][0].start>.045:groups.append([])
        groups[-1].append(n)
    choices=[]
    count=0
    for i,g in enumerate(groups):
        count+=len(g)
        boundary=groups[i+1][0].start if i+1<len(groups) else max(n.end for n in notes)
        if count>int(3.3*seconds):break
        if count<max(8,int(.65*seconds)) or boundary-first<(seconds-.65)/3.2:continue
        choices.append((abs(count/seconds-2.3),boundary,count))
    reference,previous=continuity_context(request)
    best=None
    for _,boundary,count in sorted(choices)[:24]:
        phrase=copy.deepcopy(midi)
        for t in phrase.instruments:
            t.notes=[n for n in t.notes if n.start<boundary-1e-7]
            for n in t.notes:n.end=min(n.end,boundary)
            t.control_changes=[c for c in getattr(t,"control_changes",[]) if c.time<boundary]
        try:
            shape_sleep(phrase,dict(request,compact_neural_phrase=True))
            repairs=repair_sleep_flow(phrase,request)
            report=evaluate(phrase,request)
            if repairs:report["local_flow_repairs"]=repairs
        except (ValueError,RuntimeError):continue
        if request.get("continuous_music"):
            alignment=align_section_register(phrase,previous)
            if alignment["changed"]:report=evaluate(phrase,request)
            review=continuity_review(phrase,reference,previous)
            report["concerns"].extend(review["concerns"])
            report["eligible"]=not report["concerns"]
        report["phrase_recovery"]={"source_notes":len(notes),"retained_notes":count,"boundary_seconds":boundary,"scope":"Complete onset groups with boundary release and uniform stretching; no invented notes"}
        if reference_wind_down([n for t in phrase.instruments for n in t.notes],seconds)["repeated_hook_lengths"]:continue
        if report["eligible"] and report["score"]>=75:return phrase,report
        if advisory_mode(request) and not (report.get("local_sleep_flow") or {}).get("concerns") and not (report.get("piano_note_review") or {}).get("hard_reject") and not (request.get("continuous_music") and review["concerns"]) and (best is None or rank_music(report)>rank_music(best[1])):best=(phrase,report)
    return best

def recover_sleep_phrase(midi, request):
    """Select a complete shorter phrase at a quiet score boundary, then
    uniformly stretch it. Never delete individual melody or chord notes."""
    import copy
    if request.get("mood")!="deep_sleep" or request["programs"]!=[0]:
        return None
    seconds=float(request["seconds"])
    notes=sorted((n for t in midi.instruments for n in t.notes),key=lambda n:n.start)
    if len(notes)/seconds<=3.5:return None
    # Find actual gaps after all currently sounding notes have ended.
    cursor=0.; boundaries=[]
    for i,n in enumerate(notes):
        if i and n.start-cursor>=.08 and .60*seconds<=cursor<=.94*seconds and 1.7<=i/seconds<=3.3:
            boundaries.append((cursor,n.start-cursor,i))
        cursor=max(cursor,n.end)
    # Prefer a clear phrase break and density close to the sleep target.
    boundaries.sort(key=lambda b:(abs(b[2]/seconds-2.3)-min(b[1],1.)*.25,-b[0]))
    for end,gap,count in boundaries[:8]:
        phrase=copy.deepcopy(midi)
        for t in phrase.instruments:
            t.notes=[n for n in t.notes if n.end<=end+1e-7]
            t.control_changes=[c for c in t.control_changes if c.time<=end]
        try:
            shape_sleep(phrase,request)
            report=evaluate(phrase,request)
        except (ValueError,RuntimeError):continue
        if report["eligible"] and report["score"]>=75:
            report["phrase_recovery"]={"source_notes":len(notes),"retained_notes":count,"boundary_seconds":end,"scope":"Complete prefix at a silent score boundary; uniform timing stretch"}
            return phrase,report
    return None

def piano_note_review(notes):
    """88-key vocabulary and conservative anti-stagnation review, not a learned model.
    Repeated bass notes are allowed when the upper voice develops.
    """
    from collections import Counter
    names=("C","C#","D","D#","E","F","F#","G","G#","A","A#","B")
    def name(p):
        return names[p%12]+str(p//12-1)
    ordered=sorted(notes,key=lambda n:(n.start,n.pitch))
    groups=[]
    for n in ordered:
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    top=[max(n.pitch for n in g) for g in groups]
    shapes=[tuple(sorted({n.pitch for n in g})) for g in groups]
    def run(items):
        best=current=0
        prev=None
        for x in items:
            current=current+1 if x==prev else 1
            best=max(best,current);prev=x
        return best
    count=Counter(n.pitch for n in ordered)
    dominant,number=count.most_common(1)[0] if count else (60,0)
    motion=sum(a!=b for a,b in zip(top,top[1:]))/max(1,len(top)-1)
    reasons=[]
    if any(not 21<=p<=108 for p in count):reasons.append("outside physical 88-key piano range")
    if len(groups)>=8:
        if number/len(ordered)>=.80 and motion<.30:reasons.append("same piano key dominates without melodic development")
        if run(top)>=8 and motion<.35:reasons.append("stagnant repeated upper piano note")
        if run(shapes)>=8 and len(set(shapes))<=3 and motion<.35:reasons.append("stagnant repeated piano voicing")
    return {"key_range":"A0-C8","note_counts":{name(p):v for p,v in sorted(count.items())},
            "dominant_note":name(dominant) if count else None,"dominant_fraction":number/max(1,len(ordered)),
            "upper_voice_motion":motion,"longest_upper_note_run":run(top),
            "longest_identical_voicing_run":run(shapes),"hard_reject":bool(reasons),"concerns":reasons,
            "scope":"symbolic piano-note diagnostics; not learned musical understanding"}

def repair_sleep_flow(midi, request):
    """Bounded pitch-class preserving register and touch edits, then recheck."""
    if request.get("mood")!="deep_sleep" or request["programs"]!=[0]:return []
    notes=[n for t in midi.instruments if not t.is_drum for n in t.notes]
    groups=[]
    for n in sorted(notes,key=lambda n:(n.start,n.pitch)):
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    edits=[]
    for i in range(3,len(groups)-2):
        before=statistics.median(max(n.pitch for n in g) for g in groups[i-3:i])
        after=statistics.median(max(n.pitch for n in g) for g in groups[i:i+3])
        if abs(after-before)>15:
            # Revoice the complete following group cluster, preserving intervals.
            batch=[n for g in groups[i:i+3] for n in g]
            options=[k for k in (-24,-12,12,24) if all(36<=n.pitch+k<=83 for n in batch)
                     and abs(after+k-before)<=12]
            if options:
                k=min(options,key=lambda k:abs(after+k-before))
                for n in batch:n.pitch+=k
                edits.append({"seconds":groups[i][0].start,"octave_shift":k})
        v0=statistics.mean(n.velocity for g in groups[i-3:i] for n in g)
        v1=statistics.mean(n.velocity for g in groups[i:i+3] for n in g)
        if abs(v1-v0)>18:
            delta=max(-12,min(12,round(v0-v1)))
            for g in groups[i:i+3]:
                for n in g:n.velocity=max(22,min(65,n.velocity+delta))
            edits.append({"seconds":groups[i][0].start,"velocity_adjustment":delta})
    if edits:
        consolidate_piano_keys(midi)
        last={}
        for n in sorted((n for t in midi.instruments if not t.is_drum for n in t.notes),key=lambda n:n.start):
            prior=last.get(n.pitch)
            if prior is not None and prior.end>n.start:prior.end=n.start
            last[n.pitch]=n
    return edits

def local_sleep_flow(notes):
    """Detect local stalls and abrupt changes, not just whole-piece averages."""
    groups=[]
    for n in sorted(notes,key=lambda n:(n.start,n.pitch)):
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    top=[max(n.pitch for n in g) for g in groups]
    shapes=[tuple(sorted({n.pitch for n in g})) for g in groups]
    velocity=[statistics.mean(n.velocity for n in g) for g in groups]
    stalls=[];loops=[];jumps=[]
    for i in range(len(groups)):
        # Allow normal motifs and repeated bass; reject consecutive exact
        # upper-note or full-voicing stalls lasting at least two seconds.
        if i+5<len(groups) and groups[i+5][0].start-groups[i][0].start>=2:
            if len(set(top[i:i+6]))==1 or len(set(shapes[i:i+6]))==1:
                stalls.append(round(groups[i][0].start,2))
        for k in (2,3,4):
            if i+3*k<=len(groups) and len(set(shapes[i:i+k]))>1 and shapes[i:i+k]==shapes[i+k:i+2*k]==shapes[i+2*k:i+3*k] and groups[i+3*k-1][0].start-groups[i][0].start>=3:
                loops.append(round(groups[i][0].start,2));break
        if i>=3 and i+3<=len(groups):
            before=statistics.median(top[i-3:i]);after=statistics.median(top[i:i+3])
            dv=abs(statistics.mean(velocity[i-3:i])-statistics.mean(velocity[i:i+3]))
            if abs(after-before)>15 or dv>22:jumps.append(round(groups[i][0].start,2))
    concerns=[]
    if stalls:concerns.append("local stagnant piano phrase")
    if loops:concerns.append("local repeated exact piano pattern")
    if jumps:concerns.append("abrupt local register or touch change")
    return {"stalls":stalls,"loops":loops,"jumps":jumps,"concerns":concerns}

def phrase_intention(seed,previous_identity=None):
    """Choose a tonal intention before inference; not a substitute for neural notes."""
    import random
    rng=random.Random(seed)
    root=previous_identity["root"] if previous_identity else rng.choice([0,2,5,7,9])
    mode=previous_identity["mode"] if previous_identity else "major"
    minor=mode=="minor"
    degrees=(0,3,5,7,10) if minor else (0,2,4,7,9)
    destination=(root+rng.choice((3,10) if minor else (4,9)))%12
    return {"root":root,"mode":mode,"pitch_classes":[(root+d)%12 for d in degrees],
            "destination_pitch_class":destination,"phrase_seconds":[6,10],
            "rest_seconds":[4,8],"contour":"falling","maximum_interval_semitones":5,
            "scope":"Pre-inference selection intention; neural provider is not directly conditioned on these fields"}

def worked_line_review(notes,plan):
    """Rank neural material against the supplied worked-line method."""
    groups=[]
    for n in sorted(notes,key=lambda n:(n.start,n.pitch)):
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    line=[max(g,key=lambda n:n.pitch) for g in groups if max(n.pitch for n in g)>=60]
    phrases=[]
    for n in line:
        if not phrases or n.start-phrases[-1][-1].end>=2:phrases.append([])
        phrases[-1].append(n)
    phrases=[p for p in phrases if len(p)>=3]
    fit=sum(n.pitch%12 in plan["pitch_classes"] for n in line)/max(1,len(line))
    ends=[p[-1].pitch%12 for p in phrases]
    destinations=sum(x==plan["destination_pitch_class"] for x in ends)/max(1,len(ends))
    root_ends=sum(x==plan["root"] for x in ends)/max(1,len(ends))
    breath=[b[0].start-a[-1].end for a,b in zip(phrases,phrases[1:])]
    lower_answers=sum(statistics.mean(n.pitch for n in b)<statistics.mean(n.pitch for n in a) for a,b in zip(phrases,phrases[1:]))
    durations=[p[-1].end-p[0].start for p in phrases]
    # A held upper note crossing a new lower onset approximates a harmonic suspension.
    bass=[n for n in notes if n.pitch<60]
    held=sum(any(n.start+.1<b.start<n.end-.1 for b in bass) for n in line)
    penalty=6*(1-fit)+2*root_ends
    if ends:penalty+=2*(1-destinations)
    if durations:penalty+=2*sum(not 6<=d<=10 for d in durations)/len(durations)
    if breath:penalty+=3*sum(not 4<=d<=8 for d in breath)/len(breath)+2*(1-lower_answers/len(breath))
    return {"scale_fit":fit,"destination_fraction":destinations,"tonic_ending_fraction":root_ends,
            "phrase_seconds":durations,"rest_seconds":breath,"lower_answers":lower_answers,
            "held_over_lower_onset_count":held,"penalty":penalty,
            "scope":"Selection proxies, not verified chord changes or rhythm-first neural conditioning"}

def reference_wind_down(notes,seconds):
    """Reference-based wind-down diagnostics, not a clinical or learned model."""
    groups=[]
    for n in sorted(notes,key=lambda n:(n.start,n.pitch)):
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    tops=[max(g,key=lambda n:n.pitch) for g in groups]
    melody=[n.pitch for n in tops if n.pitch>=48]
    from collections import Counter
    hooks=[]
    for k in range(4,9):
        counts=Counter(tuple(melody[i:i+k]) for i in range(len(melody)-k+1))
        if counts and max(counts.values())>=2:hooks.append(k)
    # d1.docx M1–M8: infer upper-line events; this is a proxy, not voice separation.
    line=[n for n in tops if n.pitch>=60]
    pcs=[n.pitch%12 for n in line]
    pentatonics=[{(root+k)%12 for k in scale} for root in range(12)
                 for scale in ((0,2,4,7,9),(0,3,5,7,10))]
    pentatonic=max((sum(p in scale for p in pcs)/len(pcs) for scale in pentatonics),default=0.) if pcs else 0.
    phrases=[]
    for n in line:
        if not phrases or n.start-phrases[-1][-1].end>=2.0:phrases.append([])
        phrases[-1].append(n)
    intervals=[b.pitch-a.pitch for phrase in phrases for a,b in zip(phrase,phrase[1:])]
    small=sum(0<abs(d)<=4 for d in intervals)/max(1,len(intervals))
    large=sum(abs(d)>5 for d in intervals)
    falling=[];ranges=[];turns=[];lengths=[];rests=[]
    for phrase in phrases:
        if len(phrase)<3:continue
        pitches=[n.pitch for n in phrase]
        directions=[1 if b>a else -1 for a,b in zip(pitches,pitches[1:]) if a!=b]
        falling.append(pitches[-1]<=pitches[0]-3 and pitches.index(max(pitches))<max(1,math.ceil(len(pitches)/3)))
        ranges.append(max(pitches)-min(pitches))
        turns.append(sum(a!=b for a,b in zip(directions,directions[1:])))
        lengths.append(phrase[-1].end-phrase[0].start)
    rests=[b[0].start-a[-1].end for a,b in zip(phrases,phrases[1:])]
    melody_penalty=10*(1-pentatonic)+8*max(0,.8-small)+min(15,3*large)
    if falling:melody_penalty+=4*(1-sum(falling)/len(falling))+min(8,sum(max(0,x-9) for x in ranges))+min(6,sum(max(0,x-1) for x in turns))
    melody_review={"pentatonic_fit":pentatonic,"step_or_third_fraction":small,"leaps_above_fourth":large,
                   "phrase_ranges_semitones":ranges,"phrase_direction_changes":turns,"falling_phrase_fraction":sum(falling)/len(falling) if falling else None,
                   "phrase_seconds":lengths,"melody_rest_seconds":rests,"penalty":melody_penalty,
                   "scope":"Upper-line proxy; phrase segmentation is heuristic"}
    rate=len(groups)/max(seconds,.01)
    mid=sum(60<=p<=72 for p in melody)/max(1,len(melody))
    high=sum(n.pitch>=84 for n in notes)/max(1,len(notes))
    bass=[n for n in notes if n.pitch<48]
    muddy=0
    for i,n in enumerate(bass):
        for m in bass[i+1:]:
            if abs(n.pitch-m.pitch) in (1,2,3,4,5,6) and min(n.end,m.end)-max(n.start,m.start)>.2:muddy+=1
    short=sum(n.end-n.start<.22 for n in notes)/max(1,len(notes))
    penalty=melody_penalty+8*max(0,rate-2)+4*max(0,1-rate)+8*(1-mid)+12*high+min(8,muddy)+8*short+min(12,3*len(hooks))
    return {"onsets_per_second":rate,"middle_melody_fraction":mid,"high_register_fraction":high,"short_note_fraction":short,"low_close_interval_pairs":muddy,"repeated_hook_lengths":hooks,"melody_rules":melody_review,"penalty":penalty,"scope":"Wind-down MIDI proxies from supplied references; not sleep efficacy or earworm detection"}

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
        ordered=sorted(notes,key=lambda n:n.start)
        onsets=[]
        for n in ordered:
            if not onsets or n.start-onsets[-1]>.08:onsets.append(n.start)
        intervals=[b-a for a,b in zip(onsets,onsets[1:])]
        if len(onsets)/seconds>2.25:concerns.append("rapid melodic attacks")
        if intervals and sum(d<.18 for d in intervals)/len(intervals)>.35:concerns.append("hurried phrasing")
        if sum(not 36<=n.pitch<=84 for n in notes)/len(notes)>.20:concerns.append("extreme piano register")
        # Measure persistent close seconds and tritones, not fleeting passing notes.
        overlap=harsh=0.
        for i,n in enumerate(ordered):
            for m in ordered[i+1:]:
                if m.start>=n.end:break
                d=min(n.end,m.end)-m.start
                if d<.15:continue
                overlap+=d
                if abs(n.pitch-m.pitch) in (1,2,6,13,14):harsh+=d
        if overlap and harsh/overlap>.30:concerns.append("persistent dissonant overlap")
        if seconds-max(n.end for n in notes)>1.5:concerns.append("premature ending")
    flow=local_sleep_flow(notes) if request.get("mood")=="deep_sleep" and request["programs"]==[0] else None
    if flow:concerns.extend(flow["concerns"])
    piano_review = piano_note_review(notes) if request["programs"] == [0] else None
    if piano_review: concerns.extend(piano_review["concerns"])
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
            "phrase_repetition":recurrence,"piano_note_review":piano_review,"local_sleep_flow":flow,"concerns":concerns,"eligible":not concerns,"artistic_approval":False}

def musical_identity(midi):
    """Duration-weighted key estimate and upper voice, not artistic approval."""
    notes=sorted((n for t in midi.instruments if not t.is_drum for n in t.notes),key=lambda n:(n.start,n.pitch))
    if not notes:raise ValueError("Empty musical identity")
    weights=[0.]*12
    groups=[]
    for n in notes:
        weights[n.pitch%12]+=max(.01,n.end-n.start)
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    profiles=((6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88),
              (6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17))
    def correlation(profile,root):
        a=[weights[(root+i)%12] for i in range(12)]
        am=statistics.mean(a);bm=statistics.mean(profile)
        den=math.sqrt(sum((v-am)**2 for v in a)*sum((v-bm)**2 for v in profile))
        return sum((v-am)*(w-bm) for v,w in zip(a,profile))/max(den,1e-9)
    confidence,root,mode=max((correlation(p,r),r,m) for m,p in enumerate(profiles) for r in range(12))
    top=[max(n.pitch for n in g) for g in groups]
    shapes=[tuple(sorted(set(n.pitch%12 for n in g))) for g in groups]
    chords=[s for s in shapes if len(s)>=2]
    return {"root":root,"mode":"minor" if mode else "major","confidence":confidence,
            "pitch_weights":weights,"upper_voice":top,"chord_shapes":chords,
            "block_fraction":sum(len(g)>=3 for g in groups)/len(groups),
            "same_chord_fraction":sum(a==b for a,b in zip(chords,chords[1:]))/max(1,len(chords)-1),
            "melodic_motion":sum(a!=b for a,b in zip(top,top[1:]))/max(1,len(top)-1)}

def align_section_register(midi,previous):
    """Prefer uniform octave shifts, then ordered octave revoicing.
    Preserve pitch classes, note times, note count and distinct keys."""
    notes=[n for t in midi.instruments if not t.is_drum for n in t.notes]
    if not notes:return {"octave_shift":0,"changed":False}
    top=musical_identity(midi)["upper_voice"]
    prior=previous["upper_voice"] if previous else top
    target=prior[-1] if previous else top[0]
    before=abs(top[0]-target)
    outside=sum(not 36<=n.pitch<=84 for n in notes)/len(notes)
    if before<=19 and outside<=.20:
        return {"octave_shift":0,"changed":False,"before":before,"after":before}
    shifts=[s for s in (-24,-12,0,12,24) if all(28<=n.pitch+s<=88 for n in notes)
            and sum(not 36<=n.pitch+s<=84 for n in notes)/len(notes)<=.20
            and abs(top[0]+s-target)<=19]
    if shifts:
        shift=min(shifts,key=lambda s:(abs(top[0]+s-target)+.25*abs(statistics.median(top[:5])+s-statistics.median(prior[-5:]))+.08*abs(s),abs(s)))
        for n in notes:n.pitch+=shift
        return {"octave_shift":shift,"changed":bool(shift),"before":before,"after":abs(top[0]+shift-target),"method":"uniform"}
    # Assign each distinct original key to an octave equivalent in ascending
    # order. This prevents collisions and voice crossings across the score.
    # Dynamic programming minimises displacement and interval distortion.
    from collections import Counter
    counts=Counter(n.pitch for n in notes)
    pitches=sorted(counts)
    first=top[0]
    states={None:(0.,[])}
    for p in pitches:
        next_states={}
        for q in range(36,85):
            if (q-p)%12 or (p==first and abs(q-target)>19):continue
            for last,(cost,path) in states.items():
                if last is not None and q<=last:continue
                extra=.10*counts[p]*abs(q-p)
                if p==first:extra+=2*abs(q-target)
                if last is not None:extra+=.35*abs((q-last)-(p-pitches[len(path)-1]))
                candidate=(cost+extra,path+[q])
                if q not in next_states or candidate[0]<next_states[q][0]:next_states[q]=candidate
        states=next_states
        if not states:return align_boundary_phrase(midi,previous,before)
    mapping=dict(zip(pitches,min(states.values(),key=lambda z:z[0])[1]))
    for n in notes:n.pitch=mapping[n.pitch]
    return {"octave_shift":0,"changed":any(p!=q for p,q in mapping.items()),"before":before,"after":abs(mapping[first]-target),"method":"ordered_octave_revoicing","pitch_map":mapping}

def align_boundary_phrase(midi,previous,before):
    """Repair only the opening phrase if a global voicing is impossible.
    Try a uniform octave move at actual silence boundaries; no new notes."""
    unchanged={"octave_shift":0,"changed":False,"before":before,"after":before,"method":"no_safe_voicing"}
    if previous is None:return unchanged
    notes=sorted((n for t in midi.instruments if not t.is_drum for n in t.notes),key=lambda n:(n.start,n.pitch))
    target=previous["upper_voice"][-1]
    original=[n.pitch for n in notes]
    cursor=0.
    options=[]
    for i,n in enumerate(notes):
        if n.start>notes[0].start+8:break
        if i and n.start>=cursor+.015 and n.start>=notes[0].start+1.0:
            top=max(p for k,p in enumerate(original[:i]) if notes[k].start<=notes[0].start+.08)
            for shift in (-36,-24,-12,12,24,36):
                if abs(top+shift-target)>19 or any(not 36<=p+shift<=84 for p in original[:i]):continue
                # Keep the internal seam smooth as well.
                last_start=notes[i-1].start
                last_top=max(original[k] for k in range(i) if notes[k].start>=last_start-.08)
                next_top=max(original[k] for k in range(i,len(notes)) if notes[k].start<=n.start+.08)
                seam=abs(last_top+shift-next_top)
                if seam<=19:
                    options.append((abs(top+shift-target)+seam+.1*abs(shift),i,shift))
        cursor=max(cursor,n.end)
    if not options:return unchanged
    _,i,shift=min(options)
    for n in notes[:i]:n.pitch+=shift
    after=abs(musical_identity(midi)["upper_voice"][0]-target)
    return {"octave_shift":0,"changed":True,"before":before,"after":after,"method":"opening_phrase_octave","opening_shift":shift,"notes_shifted":i}

def continuity_context(request):
    if not request.get("continuous_music"):return None,None
    if not request.get("reference_midi") and not request.get("previous_midi"):return None,None
    import pretty_midi
    return tuple(musical_identity(pretty_midi.PrettyMIDI(request[k])) if request.get(k) else None for k in ("reference_midi","previous_midi"))

def continuity_review(midi,reference=None,previous=None):
    current=musical_identity(midi)
    ref=reference or current
    allowed={(ref["root"]+i)%12 for i in ((0,2,3,5,7,8,10) if ref["mode"]=="minor" else (0,2,4,5,7,9,11))}
    weights=current["pitch_weights"]
    outside=sum(w for i,w in enumerate(weights) if i not in allowed)/max(sum(weights),1e-9)
    jump=abs(current["upper_voice"][0]-previous["upper_voice"][-1]) if previous else None
    concerns=[]
    if current["block_fraction"]>.65 and current["same_chord_fraction"]>.60:concerns.append("repeated block chords without harmonic movement")
    if len(current["upper_voice"])>=12 and current["melodic_motion"]<.30:concerns.append("insufficient upper voice development")
    # Permit passing chromaticism and relative-key movement.
    if ref["confidence"]>=.35 and outside>.30:concerns.append("section drifts from established tonal centre")
    if jump is not None and jump>19:concerns.append("abrupt upper voice register change at section boundary")
    return {"identity":current,"reference_root":ref["root"],"reference_mode":ref["mode"],"outside_key_duration_fraction":outside,"boundary_upper_voice_jump":jump,"concerns":concerns,"scope":"MIDI harmonic and melodic continuity proxies; not listening approval"}

def review_source_repetition(report,original_report,request):
    # The delivered score is the eligibility subject. Retain raw-source
    # diagnostics for audit, but do not reject discarded material.
    report["original_neural_repetition"]=original_report["phrase_repetition"]
    if request["seconds"]>=30 and report["phrase_repetition"]["max_match"]>=.80:
        reason="excessive repeated multi-instrument note pattern"
        if reason not in report["concerns"]:report["concerns"].append(reason)
    report["eligible"]=not report["concerns"]

def produce(request, output, provider, candidates=3, timeout=300):
    import pretty_midi
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    if not 1<=candidates<=5:
        raise ValueError("Choose 1–5 candidates")
    reports = []
    winner = None
    plan=None
    if request.get("mood")=="deep_sleep" and request["programs"]==[0]:
        prior=musical_identity(pretty_midi.PrettyMIDI(request["reference_midi"])) if request.get("reference_midi") else None
        plan=phrase_intention(int(request.get("seed",0)),prior)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        for index in range(candidates):
            path = Path(tmp)/f"candidate_{index}.mid"
            brief = dict(request,seed=(int(request.get("seed",0))+index)%(2**31))
            input_path = path.with_suffix(".json")
            # Vary sampling across candidates and outer production retries.
            profiles = ((.85,.95,32), (1.02,.97,64), (1.15,.98,96))
            if brief.get("mood")=="deep_sleep" and brief["programs"]==[0]:
                profiles=((.94,.95,48),(1.05,.96,64),(.86,.94,40),(1.12,.98,80))
            profile_index = (int(request.get("retry", 0)) + index) % len(profiles)
            temperature, top_p, top_k = profiles[profile_index]
            brief["sampling"] = dict(temperature=temperature, top_p=top_p, top_k=top_k)
            if plan:brief["phrase_intention"]=plan
            input_path.write_text(json.dumps(brief))
            try:
                if provider.name=="skytnt_provider.py" and __import__("os").environ.get("AURALUNA_LOCAL_REUSE")=="1":
                    from skytnt_provider import generate
                    generate(input_path,path)
                else:
                    subprocess.run([sys.executable,str(provider),str(input_path),str(path)],check=True,timeout=timeout)
                midi = pretty_midi.PrettyMIDI(str(path))
                merged_keys=consolidate_piano_keys(midi) if brief.get("mood")=="deep_sleep" and brief["programs"]==[0] else 0
                original_report = evaluate(midi, brief)
                recovered=compact_sleep_phrase(midi,brief) if brief.get("mood")=="deep_sleep" and brief["programs"]==[0] and os.environ.get("AURALUNA_LOCAL_REUSE")=="1" else None
                if recovered is None:recovered=recover_sleep_phrase(midi,brief)
                if recovered is not None:
                    midi,report=recovered
                    print("Recovered complete neural phrase at a quiet boundary",flush=True)
                else:
                    shape_sleep(midi, dict(brief,compact_neural_phrase=os.environ.get("AURALUNA_LOCAL_REUSE")=="1"))
                    repairs=repair_sleep_flow(midi,brief)
                    report = evaluate(midi,brief)
                    if repairs:report["local_flow_repairs"]=repairs
                review_source_repetition(report,original_report,brief)
                if brief.get("continuous_music"):
                    reference=musical_identity(pretty_midi.PrettyMIDI(brief["reference_midi"])) if brief.get("reference_midi") else None
                    previous=musical_identity(pretty_midi.PrettyMIDI(brief["previous_midi"])) if brief.get("previous_midi") else None
                    alignment=align_section_register(midi,previous)
                    if alignment["changed"]:
                        recovered_metadata=report.get("phrase_recovery")
                        report=evaluate(midi,brief)
                        if recovered_metadata:report["phrase_recovery"]=recovered_metadata
                        review_source_repetition(report,original_report,brief)
                    continuity=continuity_review(midi,reference,previous)
                    continuity["register_alignment"]=alignment
                    report["continuity"]=continuity
                    report["concerns"].extend(continuity["concerns"])
                    report["eligible"]=not report["concerns"]
                report["merged_simultaneous_keys"]=merged_keys
                report["original_neural_density"] = original_report["density"]
                report["sleep_performance_edit"] = brief.get("mood") == "deep_sleep" and brief["programs"] == [0]
                midi.write(str(path))
                report.update(candidate=index,seed=brief["seed"],sampling=brief["sampling"])
                reports.append(report)
                selection_score=rank_music(report) if advisory_mode(brief) else report["score"]
                if brief.get("mood")=="deep_sleep" and brief["programs"]==[0]:
                    # Preference inferred from the user's approved quiet, expressive passage.
                    # These are symbolic proxies, not audio similarity or learned preferences.
                    notes=[n for t in midi.instruments if not t.is_drum for n in t.notes]
                    spread=statistics.pstdev(n.velocity for n in notes)
                    preference_penalty=abs(report["mean_velocity"]-34)*.20+max(0,5-spread)*.65+max(0,spread-13)*.40
                    selection_score-=preference_penalty
                    report["quiet_expression_preference"]={"velocity_spread":spread,"penalty":preference_penalty,"scope":"provisional user-guided MIDI preference"}
                if brief.get("mood")=="deep_sleep" and brief["programs"]==[0]:
                    ref=reference_wind_down(notes,float(brief["seconds"]))
                    selection_score-=ref["penalty"]
                    report["reference_wind_down"]=ref
                    if plan:
                        worked=worked_line_review(notes,plan)
                        selection_score-=worked["penalty"]
                        report["worked_line_review"]=worked
                        report["phrase_intention"]=plan
                report["selection_score"]=selection_score
                report["score_is_not_approval"]=True
                if not (report.get("piano_note_review") or {}).get("hard_reject") and not (report.get("local_sleep_flow") or {}).get("concerns") and not (report.get("reference_wind_down") or {}).get("repeated_hook_lengths") and not (brief.get("mood")=="deep_sleep" and brief["programs"]==[0] and report["density"]>3.5) and (report["eligible"] or (advisory_mode(brief) and not report.get("continuity",{}).get("concerns"))) and (winner is None or selection_score>winner[0]):
                    winner = (selection_score,path,index)
                    # Local fast path only accepts a strong candidate after all existing MIDI gates.
                    if __import__("os").environ.get("AURALUNA_LOCAL_REUSE")=="1" and report["eligible"] and report["score"]>=90 and not brief.get("compare_candidates"):
                        break
            except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
                reports.append({"candidate":index,"seed":brief["seed"],"sampling":brief["sampling"],"error":str(exc)})
        if winner is None:
            raise RuntimeError("No trained candidate passed eligibility: " + json.dumps([{"candidate":r.get("candidate"),"score":r.get("score"),"concerns":r.get("concerns"),"error":r.get("error"),"density":r.get("density"),"seed":r.get("seed"),"register_alignment":r.get("continuity",{}).get("register_alignment")} for r in reports]))
        # A minimum proxy score is a configurable engineering gate, not listening approval.
        if not advisory_mode(request) and winner[0]<75:
            raise RuntimeError("No candidate passed the musical diagnostic gate")
        output.write_bytes(winner[1].read_bytes())
        return {"selected":winner[2],"candidates":reports,"artistic_approval":False,
                "method":"heuristic MIDI preferences; no audio listening","musical_review":"advisory" if advisory_mode(request) else "strict"}
