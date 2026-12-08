"""Verified exact-pitch Meta acoustic bank renderer. No synthetic fallback."""
import hashlib,json
from pathlib import Path
from functools import lru_cache
import numpy as np
import soundfile as sf
SR=48000
COUNTS={"meta_piano":352,"meta_nylon_guitar":348,"meta_steel_guitar":374}
@lru_cache(maxsize=4)
def index(bank,root):
    root=Path(root)
    data=json.loads((root/"instrument_sample_map.json").read_text())[bank]
    if data["license"]!="CC0-1.0" or len(data["samples"])!=COUNTS[bank]:raise RuntimeError("Invalid acoustic bank map")
    result={}
    for r in data["samples"]:
        if Path(r["file"]).name!=r["file"]:raise RuntimeError("Invalid sample path")
        if r["file"]=="INSGuitarSteel_StringA_Vel03_G3_01.wav":raise RuntimeError("Quarantined sample in map")
        result.setdefault(r["midi_note"],[]).append(r)
    lo,hi={"meta_piano":(21,108),"meta_nylon_guitar":(40,83),"meta_steel_guitar":(40,84)}[bank]
    if set(result)!=set(range(lo,hi+1)):raise RuntimeError("Incomplete pitch coverage")
    return result
@lru_cache(maxsize=24)
def read(path,digest):
    if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:raise RuntimeError("Acoustic sample checksum mismatch")
    x,sr=sf.read(path,dtype="float32",always_2d=True)
    if sr!=SR or x.shape[1] not in (1,2) or not np.isfinite(x).all():raise RuntimeError("Invalid acoustic recording")
    return np.repeat(x,2,axis=1) if x.shape[1]==1 else x
def render(root,bank,notes,frames,rng,soft=True):
    root=Path(root); mapping=index(bank,str(root))
    output=np.zeros((frames,2),np.float32)
    events=[];last_string=None
    for n in sorted(notes,key=lambda n:n.start):
        options=mapping.get(n.pitch)
        if not options:raise RuntimeError("No exact acoustic pitch: "+str(n.pitch))
        layer=1 if soft and bank=="meta_nylon_guitar" else next((r["velocity_layer"] for r in options if r["velocity_range"][0]<=n.velocity<=r["velocity_range"][1]),1)
        options=sorted(options,key=lambda r:(abs(r["velocity_layer"]-layer),r["string"]!=last_string,r["file"]))
        record=options[0];last_string=record["string"]
        events.append((n,record))
    for i,(n,r) in enumerate(events):
        start=round(n.start*SR)
        if start>=frames:continue
        x=read(str(root/bank/r["file"]),r["sha256"])
        release=.8
        end=min(frames,start+len(x),round((n.end+release)*SR)) if bank=="meta_piano" else min(frames,start+len(x))
        if r["string"]:
            for nxt,rr in events[i+1:]:
                if rr["string"]==r["string"]:
                    end=min(end,round((nxt.start+.045)*SR));break
        length=end-start
        if length<=0:continue
        y=x[:length].copy()
        k=min(length//2,round(.008*SR))
        tail=min(length//2,round((.8 if bank=="meta_piano" else .12)*SR))
        if k:y[:k]*=(.5-.5*np.cos(np.linspace(0,np.pi,k)))[:,None]
        if tail:y[-tail:]*=(.5+.5*np.cos(np.linspace(0,np.pi,tail)))[:,None]
        output[start:end]+=y*(n.velocity/80)**.6
    return output
