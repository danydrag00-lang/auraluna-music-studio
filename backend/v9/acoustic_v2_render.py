"""Verified exact-pitch Meta acoustic bank renderer. No synthetic fallback."""
import hashlib,json
from pathlib import Path
from functools import lru_cache
import numpy as np
import soundfile as sf
SR=48000
COUNTS={"meta_piano":352,"meta_nylon_guitar":348,"meta_steel_guitar":374}
def bank_directory(root,bank):
    direct=Path(root)/bank
    nested=direct/bank
    candidates=[p for p in (direct,nested) if (p/"manifest.json").is_file()]
    if len(candidates)>1:raise RuntimeError("Ambiguous acoustic bank layout: "+bank)
    if candidates:return candidates[0]
    # Older Meta banks may have only a root sample map.
    if direct.is_dir() and not nested.is_dir():return direct
    raise RuntimeError("Missing acoustic bank manifest: "+bank)

@lru_cache(maxsize=4)
def index(bank,root):
    root=Path(root)
    data=json.loads((root/"instrument_sample_map.json").read_text())[bank]
    if data["license"]!="CC0-1.0" or len(data["samples"])!=COUNTS[bank]:raise RuntimeError("Invalid acoustic bank map")
    result={};seen=set();identities=set()
    for r in data["samples"]:
        if Path(r["file"]).name!=r["file"]:raise RuntimeError("Invalid sample path")
        if r["file"]=="INSGuitarSteel_StringA_Vel03_G3_01.wav":raise RuntimeError("Quarantined sample in map")
        filename=r["file"];digest=r["sha256"]
        if filename in seen:raise RuntimeError("Duplicate acoustic sample: "+filename)
        seen.add(filename)
        if not (bank_directory(root,bank)/filename).is_file():raise RuntimeError("Missing acoustic sample: "+filename)
        if len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):raise RuntimeError("Invalid acoustic checksum")
        pitch=r["midi_note"];layer=r["velocity_layer"];lo,hi=r["velocity_range"]
        if not isinstance(pitch,int) or not isinstance(layer,int) or not 1<=lo<=hi<=127:raise RuntimeError("Invalid acoustic pitch or velocity mapping")
        identity=(pitch,layer,r["string"])
        if identity in identities:raise RuntimeError("Duplicate acoustic articulation mapping: "+filename)
        identities.add(identity)
        result.setdefault(pitch,[]).append(r)
    lo,hi={"meta_piano":(21,108),"meta_nylon_guitar":(40,83),"meta_steel_guitar":(40,84)}[bank]
    if set(result)!=set(range(lo,hi+1)):raise RuntimeError("Incomplete pitch coverage")
    return result
@lru_cache(maxsize=24)
def read(path,digest):
    if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:raise RuntimeError("Acoustic sample checksum mismatch")
    x,sr=sf.read(path,dtype="float32",always_2d=True)
    if sr!=SR or x.shape[1] not in (1,2) or not len(x) or not np.isfinite(x).all() or float(np.max(np.abs(x)))<1e-6:raise RuntimeError("Invalid acoustic recording")
    return np.repeat(x,2,axis=1) if x.shape[1]==1 else x
def render(root,bank,notes,frames,rng,soft=True):
    root=Path(root); mapping=index(bank,str(root))
    output=np.zeros((frames,2),np.float32)
    events=[];last_string=None;last_pitch=None;last_file=None
    occupied={}
    audited=set()
    for n in sorted(notes,key=lambda n:n.start):
        options=mapping.get(n.pitch)
        if not options:raise RuntimeError("No exact acoustic pitch: "+str(n.pitch))
        layer=1 if soft and bank=="meta_nylon_guitar" else next((r["velocity_layer"] for r in options if r["velocity_range"][0]<=n.velocity<=r["velocity_range"][1]),1)
        # Prefer available strings, retain timbral continuity, and alternate
        # equivalent recordings on repeated notes when physically possible.
        def cost(r):
            string=r["string"]
            busy=max(0.,occupied.get(string,0.)-n.start) if string else 0.
            repeated=int(n.pitch==last_pitch and r["file"]==last_file)
            return (abs(r["velocity_layer"]-layer),busy>.05,repeated,busy,string!=last_string,r["file"])
        record=min(options,key=cost)
        last_string=record["string"];last_pitch=n.pitch;last_file=record["file"]
        if last_string:occupied[last_string]=n.end
        events.append((n,record))
    # Precompute next string onset in linear time, even for long scores.
    next_onset={};cutoffs={}
    for i in range(len(events)-1,-1,-1):
        n,r=events[i];string=r["string"]
        if string:
            if string in next_onset:cutoffs[i]=next_onset[string]
            next_onset[string]=n.start
    for i,(n,r) in enumerate(events):
        start=round(n.start*SR)
        if start>=frames:continue
        path=str(bank_directory(root,bank)/r["file"])
        x=read(path,r["sha256"])
        if r["sha256"] not in audited:
            from expansion_render import sample_diagnostics
            audited.add(r["sha256"])
            print("ACOUSTIC_SAMPLE_DIAGNOSTIC "+json.dumps({"sample":r["sha256"],"bank":bank,**sample_diagnostics(path,r["sha256"])}),flush=True)
        release=.8
        end=min(frames,start+len(x),round((n.end+release)*SR)) if bank=="meta_piano" else min(frames,start+len(x))
        if i in cutoffs:end=min(end,round((cutoffs[i]+.045)*SR))
        length=end-start
        if length<=0:continue
        y=x[:length].copy()
        k=min(length//2,round(.008*SR))
        tail=min(length//2,round((.8 if bank=="meta_piano" else .12)*SR))
        if k:y[:k]*=(.5-.5*np.cos(np.linspace(0,np.pi,k)))[:,None]
        if tail:y[-tail:]*=(.5+.5*np.cos(np.linspace(0,np.pi,tail)))[:,None]
        output[start:end]+=y*(n.velocity/80)**.6
    return output
