"""Generic local provider contract. No model, data, or network access included."""
import hashlib
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

def digest(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()

def configuration(provider, manifest, style):
    provider=Path(provider).resolve()
    manifest=Path(manifest).resolve()
    data=json.loads(manifest.read_text())
    if data.get("schema")!=1 or data.get("training_source")!="human_performance" or data.get("synthetic_only") is not False or data.get("commercial_use") is not True:
        raise ValueError("Pianist manifest does not declare eligible human training")
    if style not in data.get("validated_styles",[]):
        raise ValueError("Requested pianist style has not been validated")
    checkpoint=(manifest.parent/data["checkpoint"]).resolve()
    if not checkpoint.is_relative_to(manifest.parent) or not checkpoint.is_file():
        raise ValueError("Invalid private checkpoint location")
    if digest(checkpoint)!=data.get("checkpoint_sha256") or digest(provider)!=data.get("provider_sha256"):
        raise ValueError("Pianist file integrity check failed")
    return {"provider":str(provider),"checkpoint":str(checkpoint),"style":style,"manifest_sha256":digest(manifest),"checkpoint_sha256":data["checkpoint_sha256"],"provider_sha256":data["provider_sha256"]}

def validate(source,output,seconds):
    import pretty_midi
    def notes(path):
        midi=pretty_midi.PrettyMIDI(str(path))
        if any(t.is_drum or t.program!=0 for t in midi.instruments):
            raise ValueError("Expected solo piano MIDI")
        ns=[n for t in midi.instruments for n in t.notes]
        if not ns or any(not math.isfinite(n.start+n.end) or not 0<=n.start<n.end<=seconds+.001 or not 1<=n.velocity<=127 for n in ns):
            raise ValueError("Invalid performed piano notes")
        for track in midi.instruments:
            if any(c.number==64 and (not math.isfinite(c.time) or not 0<=c.time<=seconds+.001) for c in track.control_changes):
                raise ValueError("Invalid sustain timing")
        return ns
    before=notes(source); after=notes(output)
    if Counter(n.pitch for n in before)!=Counter(n.pitch for n in after):
        raise ValueError("Performer changed composed pitch inventory")
    # A real piano cannot sustain two independently struck voices on one key.
    for pitch in set(n.pitch for n in after):
        ordered=sorted((n for n in after if n.pitch==pitch),key=lambda n:n.start)
        if any(b.start<a.end-.003 for a,b in zip(ordered,ordered[1:])):
            raise ValueError("Overlapping same-key piano strikes")
    return len(after)
    
def expression_diagnostics(source, output):
    """Compare actual MIDI performances; no artistic or audio quality claims."""
    import pretty_midi
    import statistics
    def load(path):
        notes=[n for t in pretty_midi.PrettyMIDI(str(path)).instruments for n in t.notes]
        by_pitch={}
        for n in sorted(notes,key=lambda n:(n.pitch,n.start,n.end)):
            by_pitch.setdefault(n.pitch,[]).append(n)
        return notes,by_pitch
    before,bp=load(source);after,ap=load(output)
    pairs=[(a,b) for pitch in bp for a,b in zip(bp[pitch],ap[pitch])]
    def stats(values):
        return {"mean":statistics.mean(values),"std":statistics.pstdev(values)}
    return {"onset_change_ms":stats([(b.start-a.start)*1000 for a,b in pairs]),
            "duration_ratio":stats([(b.end-b.start)/(a.end-a.start) for a,b in pairs]),
            "velocity_change":stats([b.velocity-a.velocity for a,b in pairs]),
            "output_velocity":stats([n.velocity for n in after]),
            "unchanged_note_fraction":sum(abs(a.start-b.start)<.003 and abs(a.end-b.end)<.003 and a.velocity==b.velocity for a,b in pairs)/len(pairs),
            "scope":"MIDI proxies; not listening validation","artistic_approval":False}

def perform(config,source,output,seconds,seed):
    source=Path(source).resolve();output=Path(output).resolve()
    if source==output or output.exists():
        raise ValueError("Expected fresh performed MIDI destination")
    request=output.with_suffix(".request.json")
    request.write_text(json.dumps({"source":str(source),"output":str(output),"checkpoint":config["checkpoint"],"style":config["style"],"seconds":seconds,"seed":seed}))
    try:
        subprocess.run([sys.executable,config["provider"],str(request)],check=True,timeout=600)
        count=validate(source,output,seconds)
        return {"status":"performed_midi_validated","notes":count,"style":config["style"],"checkpoint_sha256":config["checkpoint_sha256"],"training_provenance":"manifest_declared_not_independently_verified","artistic_approval":False,"expression_diagnostics":expression_diagnostics(source,output)}
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    finally:
        request.unlink(missing_ok=True)
