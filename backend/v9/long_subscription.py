"""Checkpointed long-form subscription score authoring.

All timestamps are absolute seconds. No audio or MIDI fragments are composed
independently. The existing short composer remains available.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from subscription_composer import codex_command, review_continuity, write_score

DURATIONS = (30, 60, 300, 900, 1800, 3600)
ZONES = ((0, 300, "intimate introduction", 1.7),
         (300, 900, "gentle development", 1.5),
         (900, 1800, "subtle variations", 1.2),
         (1800, 2700, "reduce activity", .8),
         (2700, 3300, "sustained and sparse", .5),
         (3300, 3600, "minimal, open ending", .34))
NOTE = {"type":"object","properties":{"pitch":{"type":"integer"},
    "start":{"type":"number"},"end":{"type":"number"},"velocity":{"type":"integer"}},
    "required":["pitch","start","end","velocity"],"additionalProperties":False}
PLAN = {"type":"object","properties":{k:{"type":"string"} for k in (
    "tonal_centre","harmonic_vocabulary","identity","development","phrasing",
    "rhythm","expression","dynamics","transitions","ending")},
    "required":["tonal_centre","harmonic_vocabulary","identity","development","phrasing",
    "rhythm","expression","dynamics","transitions","ending"],"additionalProperties":False}
PEDAL = {"type":"object","properties":{"time":{"type":"number"},"value":{"type":"integer"}},
    "required":["time","value"],"additionalProperties":False}
PASSAGE = {"type":"object","properties":{"notes":{"type":"array","items":NOTE},
    "pedal":{"type":"array","items":PEDAL},"harmonic_context":{"type":"string"}},"required":["notes","pedal","harmonic_context"],
    "additionalProperties":False}
EDIT = {"type":"object","properties":{"index":{"type":"integer"},"pitch":{"type":"integer"}},
    "required":["index","pitch"],"additionalProperties":False}
PATCH = {"type":"object","properties":{"edits":{"type":"array","items":EDIT}},
    "required":["edits"],"additionalProperties":False}
QUALITY_PATCH = {"type":"object","properties":{"edits":{"type":"array","items":{
    "type":"object","properties":{"index":{"type":"integer"},"field":{"type":"string","enum":["pitch","velocity"]},"value":{"type":"integer"}},
    "required":["index","field","value"],"additionalProperties":False}}},
    "required":["edits"],"additionalProperties":False}
RULES = """Original solo acoustic sleep piano; no quoted reference melody.
60 BPM wind-down, small legato intervals, C4–C5 primary melody (MIDI 60–72),
C2–C3 open bass (36–48), soft supporting inner voices. Diatonic/modal/pentatonic,
one harmony per 2–4 bars, no strong cadence or independent sectional endings.
Velocity 25–48, bass quieter than melody, no abrupt register or touch changes.
Avoid nonoverlapping exact melodic sequences of 4–8 notes. Do not confuse bass
or chord familiarity with melody. Use real breathing spaces and subtle rubato.
Decrease onset density toward sleep entry (one onset per 3–7 seconds).
Write a beautiful singing, unhurried right-hand line rather than disconnected
scale notes. Shape 6–10-second question-and-answer phrases with a single gentle
high point, a slightly relaxed ending, and an answering contour. Use a quiet
left hand with occasional moving inner voice, not a repetitive ostinato or a
chord under every melody attack. Let harmony lead the melodic destination;
use common tones across chord changes, stepwise resolutions of tensions,
and different inversions rather than abrupt bass leaps. Choose expressive
note lengths and organic timing, not grid-aligned pulses or random jitter.
Avoid sustained close semitone collisions and accented bass attacks.
Before submitting a passage, silently review voice leading, phrase arcs,
accompaniment balance, pedal releases and the next passage connection.
Do not equate originality with random pitch changes or avoidance of all themes."""

def atomic_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def compact(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False)

def schedule(seconds):
    if seconds not in DURATIONS:
        raise ValueError("Unsupported subscription duration")
    # The 60-minute plan uses exact requested zones. Shorter works scale the
    # development arc, but retain at least one coherent wind-down phrase.
    if seconds <= 60:
        return [(0, seconds, "intimate wind-down and open ending", 2.0)]
    return [(a*seconds/3600, z*seconds/3600, label, cap)
            for a,z,label,cap in ZONES]

def spans(seconds):
    count = math.ceil(seconds/120)
    return [(round(i*seconds/count, 6), round((i+1)*seconds/count, 6))
            for i in range(count)]

def melody(rows):
    groups = []
    for i,n in sorted(enumerate(rows), key=lambda v:(v[1]["start"],-v[1]["pitch"])):
        if n["pitch"] < 60:
            continue
        if not groups or n["start"]-groups[-1][1]["start"] > .08:
            groups.append((i,n))
    return groups

def duplicates(rows):
    line = melody(rows)
    earliest = {}
    issues = []
    # Any repeated 5–8-note exact phrase necessarily has a repeated 4-note
    # prefix. Scan 4-note signatures once, retaining exact row locations.
    for j in range(len(line)-3):
        key = tuple(n["pitch"] for _,n in line[j:j+4])
        if key not in earliest:
            earliest[key] = j
        elif j-earliest[key] >= 4:
            issues.append({"first":line[earliest[key]][1]["start"],
                "repeat":line[j][1]["start"],"pitches":key,
                "indices":[i for i,_ in line[j:j+4]]})
    return issues

def validate_rows(rows, seconds, start, end, prefix=()):
    if not isinstance(rows,list) or not rows or len(rows) > (end-start)*3.5:
        raise ValueError("Empty passage or excessive note count")
    for n in rows:
        if set(n) != set(NOTE["properties"]):
            raise ValueError("Invalid note fields")
        p,v,t,e = (n[k] for k in ("pitch","velocity","start","end"))
        if type(p) is not int or type(v) is not int or not 36<=p<=72 or not 25<=v<=48:
            raise ValueError("Pitch or velocity outside reference profile")
        if any(type(x) not in (int,float) or not math.isfinite(x) for x in (t,e)):
            raise ValueError("Non-finite timing")
        if not start<=t<end or not t<e<=min(seconds,end+12):
            raise ValueError("Note outside continuation interval or maximum carry")
    if min(n["start"] for n in rows)>start+(1.5 if start==0 else 7):
        raise ValueError("Delayed passage opening")
    if max(n["end"] for n in rows)<end-5:
        raise ValueError("Incomplete passage coverage")
    last={}
    all_rows=list(prefix)+rows
    for n in sorted(all_rows,key=lambda n:(n["start"],n["pitch"])):
        p=n["pitch"]
        if last.get(p,-1)>n["start"]+.001:
            raise ValueError("Overlapping same piano key")
        last[p]=n["end"]
    # Preserve the original maximum onset-rate gate on each continuation.
    groups=[]
    for n in sorted(rows,key=lambda n:n["start"]):
        if not groups or n["start"]-groups[-1]>.08:
            groups.append(n["start"])
    if len(groups)/(end-start)>2:
        raise ValueError("Wind-down onset rate exceeds 2/s")
    for lo,hi,label,cap in schedule(seconds):
        a,b=max(start,lo),min(end,hi)
        if b-a>=20 and sum(a<=t<b for t in groups)/(b-a)>cap:
            raise ValueError("Onset density exceeds planned zone: "+label)
    return all_rows

def validate_pedal(events, prior, start, end, seconds):
    """Explicit CC64 history is carried across continuation boundaries."""
    if not isinstance(events,list) or len(events)>2*(end-start):
        raise ValueError("Invalid pedal event count")
    previous_time=prior[-1]["time"] if prior else -1.
    previous_value=prior[-1]["value"] if prior else 0
    for event in events:
        if set(event)!={"time","value"}:raise ValueError("Invalid pedal event")
        t,v=event["time"],event["value"]
        if type(t) not in (int,float) or not math.isfinite(t) or not start<=t<end or t<=previous_time:
            raise ValueError("Pedal timestamp outside continuation or out of order")
        if type(v) is not int or not 0<=v<=127 or v==previous_value:
            raise ValueError("Invalid or redundant pedal change")
        previous_time,previous_value=t,v
    if end==seconds and previous_value>=64:
        raise ValueError("Final damper pedal must be released before end")
    return list(prior)+events

def patch(rows, edits, issues):
    allowed={i for issue in issues for i in issue["indices"]}
    if not isinstance(edits,list) or not 1<=len(edits)<=8:
        raise ValueError("Expected 1–8 targeted edits")
    result=[dict(n) for n in rows]
    seen=set()
    for edit in edits:
        i,p=edit["index"],edit["pitch"]
        if type(i) is not int or i not in allowed or i in seen or type(p) is not int:
            raise ValueError("Correction outside flagged melody")
        old=result[i]["pitch"]
        if not 60<=p<=72 or not 0<abs(p-old)<=4:
            raise ValueError("Invalid targeted pitch change")
        result[i]["pitch"]=p
        seen.add(i)
    return result

def query_codex(prompt, schema, seconds, bpm):
    with tempfile.TemporaryDirectory(prefix="auraluna-long-") as tmp:
        work=Path(tmp)
        # Reuse the existing dedicated ChatGPT-login check, provider and model.
        cmd,env=codex_command("Solo piano",seconds,bpm,work)
        # Only the structured data schema and music brief differ.
        (work/"schema.json").write_text(compact(schema))
        # Pass brief via stdin to avoid OS command-length limits for long memory.
        cmd[-1]="-"
        print("Subscription authenticated; requesting structured score data",flush=True)
        r=subprocess.run(cmd,input=prompt+"\nReturn only schema JSON; no tools or commands.",
            text=True,cwd=work,env=env,timeout=300)
        if r.returncode or not (work/"score.json").is_file():
            raise RuntimeError("Codex failed or subscription unavailable; no paid API fallback")
        return json.loads((work/"score.json").read_text())

def compose(folder, seconds, bpm, prompt, query=query_codex):
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    checkpoint=folder/"long_composition.json"
    spec={"revision":3,"seconds":seconds,"bpm":bpm,"prompt":prompt}
    identity=hashlib.sha256(compact(spec).encode()).hexdigest()
    zones=schedule(seconds)
    intervals=spans(seconds)
    if checkpoint.exists():
        state=json.loads(checkpoint.read_text())
        if state["identity"]!=identity:
            raise ValueError("Checkpoint belongs to a different musical request")
    else:
        print("Master composition planning",flush=True)
        plan=query(RULES+"\nPlan one complete continuous piece for "+compact(spec)+
            "\nDevelopment zones (seconds, character, target max onsets/sec): "+compact(zones)+
            "\nDefine tonal centre, harmonic vocabulary and a single long-term trajectory; do not emit notes.",
            PLAN,seconds,bpm)
        if set(plan)!=set(PLAN["required"]) or any(not isinstance(v,str) or not v.strip() for v in plan.values()):
            raise ValueError("Invalid master musical plan")
        state={"identity":identity,"spec":spec,"plan":plan,"accepted":0,
               "notes":[],"pedal":[],"harmonic_context":"","corrections":[]}
        atomic_json(checkpoint,state)
    if not 0<=state["accepted"]<=len(intervals):
        raise ValueError("Invalid checkpoint position")
    for k in range(state["accepted"],len(intervals)):
        start,end=intervals[k]
        prefix=state["notes"]
        # All previous notes are persisted. Send recent context, carry notes,
        # and prior upper-voice pitch stream compactly, not all note objects.
        recent=[n for n in prefix if n["end"]>=start-24]
        prior_pedal=state.get("pedal",[])
        pedal_value=prior_pedal[-1]["value"] if prior_pedal else 0
        past=" ".join(str(n["pitch"]) for _,n in melody(prefix))
        brief=RULES+"\nMaster plan: "+compact(state["plan"])+\
            "\nDevelopment zones: "+compact(zones)+\
            "\nContinuation interval (absolute seconds): "+compact([start,end])+\
            "\nPrior harmonic context: "+state["harmonic_context"]+\
            "\nDamper pedal current value: "+str(pedal_value)+"; recent CC64 events: "+compact([e for e in prior_pedal if e["time"]>=start-24])+\
            "\nRecent notes including any sustained notes: "+compact(recent)+\
            "\nAll accepted upper melody pitches in chronological order: "+past+\
            "\nContinue the existing performance. Do not restart or end except at total duration. "+\
            "New attacks must be in interval; sustained notes may cross its end. "+\
            "Return notes, sparse explicit MIDI damper pedal changes (absolute time and value 0–127), and concise harmonic context. Do not reset the pedal at an internal boundary; release it before the final end."
        print(f"Composing continuation {k+1}/{len(intervals)}",flush=True)
        pending=folder/"long_pending.json"
        saved=json.loads(pending.read_text()) if pending.exists() else {}
        if saved.get("continuation")==k and "harmonic_context" in saved:
            result=saved
        else:
            result=query(brief,PASSAGE,seconds,bpm)
        rows=result["notes"]
        context=result["harmonic_context"]
        pedal=result["pedal"]
        all_pedal=validate_pedal(pedal,prior_pedal,start,end,seconds)
        if not isinstance(context,str) or not context.strip():
            raise ValueError("Missing harmonic continuation context")
        # Persist the candidate separately, without overwriting accepted notes.
        atomic_json(pending,{"continuation":k,"notes":rows,"harmonic_context":context,"pedal":pedal})
        from musical_quality import inspect as inspect_quality, apply_edits
        for attempt in range(4):
            try:
                all_rows=validate_rows(rows,seconds,start,end,prefix)
            except (ValueError, TypeError, KeyError):
                os.replace(pending,folder/"long_invalid_candidate.json")
                raise
            issues=duplicates(all_rows)
            quality=inspect_quality(all_rows,editable_from=len(prefix))
            if not issues and not quality["issues"]:
                break
            targets=[]
            for issue in issues:
                ids=[i-len(prefix) for i in issue["indices"] if i>=len(prefix)]
                if ids:targets.append(dict(issue,indices=ids,kind="repeated_hook",fields=["pitch"]))
            if issues and not targets:
                raise ValueError("Repeated melody in previously accepted score")
            targets.extend(dict(issue,indices=[i-len(prefix) for i in issue["indices"]])
                           for issue in quality["issues"])
            atomic_json(pending,{"continuation":k,"notes":rows,"issues":targets,"harmonic_context":context,"pedal":pedal})
            if attempt==3:
                raise ValueError("Targeted musical correction exhausted: "+compact(targets[:4]))
            print(f"Correcting continuation {k+1}: {len(targets)} local musical faults",flush=True)
            repair=query(RULES+"\nPlan: "+compact(state["plan"])+
                "\nPrevious harmonic context: "+state["harmonic_context"]+
                "\nPrior notes: "+compact(recent)+"\nIndexed candidate (zero-based): "+compact(rows)+
                "\nFlagged faults and allowed editable fields: "+compact(targets[:8])+
                "\nRepair only flagged notes. Upper pitch changes limited to 4 semitones; "+
                "bass velocity may only decrease by at most 12 and never below 25. "+
                "Preserve all other notes, timing, pedal, and the intended harmony. "+
                "Choose musical repairs that also avoid new repeated hooks.",QUALITY_PATCH,seconds,bpm)
            rows=apply_edits(rows,repair["edits"],targets[:8])
            state["corrections"].append({"continuation":k,"edits":repair["edits"]})
            atomic_json(pending,{"continuation":k,"notes":rows,"harmonic_context":context,"pedal":pedal})
        # Reuse existing reference continuity gates on the full accumulated
        # composition, including phrase boundaries, before accepting.
        import pretty_midi as pm
        notes=[pm.Note(n["velocity"],n["pitch"],n["start"],n["end"]) for n in all_rows]
        concerns=review_continuity(notes)
        if concerns:
            atomic_json(folder/"long_invalid_candidate.json",{"continuation":k,"notes":rows,"concerns":concerns,"harmonic_context":context,"pedal":pedal})
            pending.unlink(missing_ok=True)
            raise ValueError("Master continuity: "+"; ".join(concerns))
        state.update(notes=all_rows,pedal=all_pedal,harmonic_context=context,accepted=k+1)
        atomic_json(checkpoint,state)
        pending.unlink(missing_ok=True)
        print(f"Master score: continuation {k+1}/{len(intervals)} saved",flush=True)
    target=folder/"chatgpt_score.mid"
    write_score({"notes":state["notes"],"pedal":state.get("pedal",[])},target,seconds,bpm)
    atomic_json(folder/"composition_report.json",{
        "plan":state["plan"],"seconds":seconds,"continuations":len(intervals),
        "note_count":len(state["notes"]),"pedal_event_count":len(state.get("pedal",[])),"targeted_corrections":state["corrections"],
        "score_sha256":hashlib.sha256(target.read_bytes()).hexdigest(),
        "musical_quality":__import__("musical_quality").inspect(state["notes"]),
        "artistic_approval":False,"reference_audio_comparison":"not performed"})
    return target

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--seconds",type=int,required=True)
    p.add_argument("--bpm",type=int,required=True)
    p.add_argument("--prompt",required=True)
    args=p.parse_args()
    compose(args.folder,args.seconds,args.bpm,args.prompt)
