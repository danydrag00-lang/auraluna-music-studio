"""Local subscription composer. Codex returns data, never executable music code."""
import os, json, shutil, subprocess, tempfile, math
from pathlib import Path

def codex_command(prompt,seconds,bpm,work,feedback=""):
    exe=shutil.which("codex") or next((str(p) for p in [Path("/opt/homebrew/bin/codex"),Path("/usr/local/bin/codex")] if p.is_file()),None)
    if not exe:raise RuntimeError("Install Codex CLI and run codex login with ChatGPT first")
    env={k:v for k,v in os.environ.items() if k not in ("OPENAI_API_KEY","CODEX_API_KEY","OPENAI_BASE_URL")}
    home=Path.home()/".auraluna"/"codex"
    if not home.is_dir():raise RuntimeError("Set up dedicated Auraluna Codex login first")
    env["CODEX_HOME"]=str(home)
    status=subprocess.run([exe,"login","status"],env=env,capture_output=True,text=True,timeout=30)
    if status.returncode or "chatgpt" not in (status.stdout+status.stderr).lower():raise RuntimeError("Codex must be signed in using ChatGPT, not an API key")
    schema={"type":"object","properties":{"notes":{"type":"array","items":{"type":"object","properties":{"pitch":{"type":"integer"},"start":{"type":"number"},"end":{"type":"number"},"velocity":{"type":"integer"}},"required":["pitch","start","end","velocity"],"additionalProperties":False}}},"required":["notes"],"additionalProperties":False}
    (work/"schema.json").write_text(json.dumps(schema))
    brief=f"""Compose an original solo acoustic sleep piano score as JSON note data only. Duration {seconds} seconds; tempo {bpm} BPM. Use C4-C5 melody, C2-C3 open bass, pentatonic or modal pitch set, open slow harmony one chord per 2-4 bars, soft legato, no literal repeated hooks, no abrupt changes, small melodic intervals, gently falling phrases, breathing space. Plan rhythm and harmony before writing notes. Avoid mechanical repeated chords. Begin within 1 second and end within 5 seconds of requested duration, no strong final cadence. MIDI pitches integers, start/end absolute seconds, velocities 25-48. Keep accompaniment softer than melody. No tools, shell commands, file changes or network calls; return only schema data. User musical preferences: {prompt}"""
    if feedback:brief+="\nPrevious score was rejected: "+feedback+"\nCompose a fresh corrected score. Do not repeat the rejected patterns."
    return [exe,"exec","--skip-git-repo-check","--sandbox","read-only","-c",'model_provider="openai"',"-m","gpt-6.2-sol","--output-schema",str(work/"schema.json"),"--output-last-message",str(work/"score.json"),brief],env

def write_score(data,path,seconds,bpm):
    import pretty_midi as pm
    rows=data["notes"]
    if not isinstance(rows,list) or not 1<=len(rows)<=seconds*3.5:raise ValueError("Invalid composition note count")
    midi=pm.PrettyMIDI(initial_tempo=bpm,resolution=480)
    track=pm.Instrument(0)
    last={}
    for row in sorted(rows,key=lambda r:(r["start"],r["pitch"])):
        p,v,t,e=(row[k] for k in ("pitch","velocity","start","end"))
        if type(p)!=int or type(v)!=int or not 36<=p<=72 or not 22<=v<=55 or not all(math.isfinite(x) for x in (t,e)) or not 0<=t<e<=seconds:raise ValueError("Composition note outside reference limits")
        if p in last and last[p]>t+.001:raise ValueError("Overlapping same piano key in composed score")
        last[p]=e
        track.notes.append(pm.Note(v,p,t,e))
    if min(n.start for n in track.notes)>1.5 or max(n.end for n in track.notes)<seconds-5:raise ValueError("Composition does not cover requested duration")
    from producer_brain import local_sleep_flow,reference_wind_down
    flow=local_sleep_flow(track.notes)
    # Upper voice alone for melodic hooks; bass and inner voices are not melody.
    melody=[n for n in track.notes if n.pitch>=60]
    review=reference_wind_down(melody,seconds)
    concerns=list(flow["concerns"])
    if review["repeated_hook_lengths"]:concerns.append("Repeated upper melody sequences of lengths "+str(review["repeated_hook_lengths"]))
    if concerns:raise ValueError("Melody continuity: "+"; ".join(concerns)+f"; stall times {flow['stalls'][:8]}, repeated voicing times {flow['loops'][:8]}, register or touch change times {flow['jumps'][:8]}. Keep bass sustained and avoid isolated low attacks between upper melody notes; vary exact pitch sequences.")
    midi.instruments.append(track)
    tmp=path.with_suffix(".tmp.mid");midi.write(str(tmp));os.replace(tmp,path)
