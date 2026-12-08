"""Playback of measured expansion recordings; explicit opt-in, no synthetic fallback."""
import hashlib,json,math
from functools import lru_cache
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

SR=48000
BANKS={"steinway_b":"NoSus","concert_harp":None,"flute":"susNV","cello":"susvib"}
def bank_directory(root,bank):
    direct=Path(root)/bank
    nested=direct/bank
    candidates=[p for p in (direct,nested) if (p/"manifest.json").is_file()]
    if len(candidates)>1:raise RuntimeError("Ambiguous acoustic bank layout: "+bank)
    if candidates:return candidates[0]
    # Older Meta banks may have only a root sample map.
    if direct.is_dir() and not nested.is_dir():return direct
    raise RuntimeError("Missing acoustic bank manifest: "+bank)

@lru_cache(maxsize=8)
def index(root,bank):
    root=Path(root).resolve()
    if bank not in BANKS:raise ValueError("Unknown expansion bank")
    d=json.loads((bank_directory(root,bank)/"manifest.json").read_text())
    if d["bank"]!=bank or d["license"]!="CC0-1.0":raise RuntimeError("Invalid expansion manifest")
    rows=d["samples"];seen=set()
    for r in rows:
        p=r["path"]
        if Path(p).name!=p or p in seen or not (bank_directory(root,bank)/p).is_file():raise RuntimeError("Missing or duplicate expansion recording")
        seen.add(p)
        if r["instrument"]!=bank or r["license"]!="CC0-1.0" or not r["pitch_verified"] or not r["technical_verified"]:raise RuntimeError("Unverified expansion recording")
        if BANKS[bank] and r["articulation"]!=BANKS[bank]:raise RuntimeError("Unexpected articulation")
        if not 21<=r["midi"]<=108 or abs(r["measured_midi"]-r["midi"])>.45:raise RuntimeError("Invalid measured pitch")
        if p!=r["id"]+".wav":raise RuntimeError("Invalid sample identity")
    if len({r["midi"] for r in rows})<3:raise RuntimeError("Insufficient expansion coverage")
    return rows

@lru_cache(maxsize=16)
def read(path,digest):
    if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:raise RuntimeError("Expansion checksum mismatch")
    x,sr=sf.read(path,dtype="float32",always_2d=True)
    if not len(x) or x.shape[1] not in (1,2) or not np.isfinite(x).all():raise RuntimeError("Invalid expansion audio")
    if sr!=SR:
        g=math.gcd(sr,SR);x=resample_poly(x,SR//g,sr//g,axis=0).astype(np.float32)
    if x.shape[1]==1:x=np.repeat(x,2,axis=1)
    if np.max(np.abs(x))<1e-5:raise RuntimeError("Silent expansion audio")
    return x

def dynamic(r):
    d=r["dynamic_label"]
    if d.startswith("mf"):return 65
    if d.startswith("f"):return 95
    if d.startswith("p"):return 35
    return min(115,25+int(d.lstrip("vl"))*20)

def render(root,bank,notes,frames,rng):
    root=Path(root);rows=index(str(root),bank)
    out=np.zeros((frames,2),np.float32)
    last=None
    for n in sorted(notes,key=lambda n:n.start):
        if not 0<=n.start<n.end or not 1<=n.velocity<=127:raise ValueError("Invalid note")
        eligible=[r for r in rows if abs(r["midi"]-n.pitch)<=3]
        if not eligible:raise RuntimeError("No verified recording within three semitones: "+bank+" "+str(n.pitch))
        r=min(eligible,key=lambda r:(abs(r["midi"]-n.pitch),abs(dynamic(r)-n.velocity),r["id"]==last,r["id"]))
        last=r["id"]
        x=read(str(bank_directory(root,bank)/r["path"]),r["id"])
        ratio=2**((n.pitch-r["measured_midi"])/12)
        start=round(n.start*SR)
        if start>=frames:continue
        sustained=bank in ("flute","cello")
        release=.65 if sustained else .8
        length=min(frames-start,int((len(x)-1)/ratio),round((n.end-n.start+release)*SR))
        if length<=0:continue
        # Bandlimited rational resampling instead of linear interpolation.
        from fractions import Fraction
        f=Fraction(1/ratio).limit_denominator(1000)
        y=resample_poly(x,f.numerator,f.denominator,axis=0)[:length].copy()
        length=len(y)
        a=min(length//2,int((.09 if sustained else .008)*SR))
        b=min(length//2,int(release*SR))
        if a:y[:a]*=(.5-.5*np.cos(np.linspace(0,np.pi,a)))[:,None]
        if b:y[-b:]*=(.5+.5*np.cos(np.linspace(0,np.pi,b)))[:,None]
        out[start:start+length]+=y*(n.velocity/80)**.6
    return out
