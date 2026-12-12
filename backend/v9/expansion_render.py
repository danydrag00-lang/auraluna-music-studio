"""Playback of measured expansion recordings; explicit opt-in, no synthetic fallback."""
import hashlib,json,math,os,tempfile
from functools import lru_cache
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly, butter, sosfilt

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

@lru_cache(maxsize=48)
def read(path,digest):
    if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:raise RuntimeError("Expansion checksum mismatch")
    x,sr=sf.read(path,dtype="float32",always_2d=True)
    if not len(x) or x.shape[1] not in (1,2) or not np.isfinite(x).all():raise RuntimeError("Invalid expansion audio")
    if sr!=SR:
        g=math.gcd(sr,SR);x=resample_poly(x,SR//g,sr//g,axis=0).astype(np.float32)
    if x.shape[1]==1:x=np.repeat(x,2,axis=1)
    if np.max(np.abs(x))<1e-5:raise RuntimeError("Silent expansion audio")
    return x

def decay_flutter_db(x):
    """Heuristic: periodic amplitude variations in the recorded decay, not vibrato proof."""
    hop=SR//50
    start=int(.30*SR)
    stop=min(len(x),int(3.0*SR))
    blocks=x[start:stop]
    count=len(blocks)//hop
    if count<40:return None
    power=np.mean(blocks[:count*hop].reshape(count,hop,2)**2,axis=(1,2),dtype=np.float64)
    active=power>max(float(power.max())*1e-3,1e-12)
    if np.count_nonzero(active)<40:return None
    # Fit away the ordinary exponential decay before examining fluctuations.
    from scipy.signal import butter,sosfiltfilt
    levels=10*np.log10(np.maximum(power,1e-12))
    trend=np.polyval(np.polyfit(np.flatnonzero(active),levels[active],1),np.arange(count))
    residual=levels-trend
    residual[~active]=0.
    ripple=sosfiltfilt(butter(2,[2,12],fs=50,btype="bandpass",output="sos"),residual)
    return float(np.sqrt(np.mean(ripple[active]**2)))

@lru_cache(maxsize=128)
def sample_diagnostics(path,digest):
    """Objective recording diagnostics, not a claim of noise-free audio."""
    x=read(path,digest)
    peak=float(np.max(np.abs(x)))
    result={"peak_dbfs":20*math.log10(max(peak,1e-12)),
            "near_full_scale_fraction":float(np.mean(np.abs(x)>=.999)),
            "dc_offset":float(np.max(np.abs(np.mean(x,axis=0)))),
            "terminal_noise_candidate":False,"decay_flutter_db":decay_flutter_db(x)}
    if len(x)>=SR:
        tail=x[-SR//4:]
        levels=np.array([np.sqrt(np.mean(b.astype(np.float64)**2)) for b in np.array_split(tail,5)])
        rms=float(np.sqrt(np.mean(tail.astype(np.float64)**2)))
        from scipy.signal import welch
        _,power=welch(tail,fs=SR,nperseg=1024,axis=0)
        flat=float(np.mean(np.exp(np.mean(np.log(power+1e-20),axis=0))/np.mean(power+1e-20,axis=0)))
        result.update(terminal_rms_dbfs=20*math.log10(max(rms,1e-12)),terminal_spectral_flatness=flat,
            terminal_noise_candidate=bool(1e-7<rms<peak*.002 and levels.max()<2*max(levels.min(),1e-9) and flat>.12))
    return result

@lru_cache(maxsize=16)
def piano_prepared(path,digest):
    # Work on a copy of verified audio; never modify the source library.
    from scipy.signal import butter,sosfilt,stft,istft
    x=read(path,digest).copy()
    x=sosfilt(butter(2,22,fs=SR,btype="highpass",output="sos"),x,axis=0).astype(np.float32)
    # Learn noise only from a low-level, stationary terminal region.
    # A tonal or changing tail is not a valid noise reference.
    if len(x)>=SR:
        tail=x[-SR//4:]
        rms=np.sqrt(np.mean(tail.astype(np.float64)**2))
        peak=float(np.max(np.abs(x)))
        blocks=np.array_split(tail,5)
        levels=np.array([np.sqrt(np.mean(b.astype(np.float64)**2)) for b in blocks])
        if 1e-7<rms<peak*.002 and levels.max()<2*max(levels.min(),1e-9):
            n=1024
            _,_,z=stft(x,fs=SR,nperseg=n,noverlap=768,axis=0)
            _,_,nz=stft(tail,fs=SR,nperseg=n,noverlap=768,axis=0)
            # scipy returns (frequency, channel, time).
            noise=np.median(np.abs(nz)**2,axis=-1,keepdims=True)
            flatness=np.exp(np.mean(np.log(noise+1e-20),axis=0))/np.mean(noise+1e-20,axis=0)
            if np.all(flatness>.12):
                power=np.abs(z)**2
                gain=np.sqrt(np.clip(1-noise/(power+1e-20),.50,1.))
                # Shared stereo gain avoids moving the stereo image.
                gain=np.mean(gain,axis=1,keepdims=True)
                _,clean=istft(z*gain,fs=SR,nperseg=n,noverlap=768,time_axis=-1,freq_axis=0)
                clean=clean.T[:len(x)]
                if clean.shape==x.shape and np.isfinite(clean).all():x=clean.astype(np.float32)
    return x

@lru_cache(maxsize=48)
def piano_pitch(path,digest,pitch,measured,dry=False):
    from fractions import Fraction
    if dry:
        # Keep measured acoustic tone; avoid a second spectral restoration pass.
        x=read(path,digest)
    else:
        x=piano_prepared(path,digest)
    ratio=2**((pitch-measured)/12)
    # Avoid unnecessary filtering for negligible tuning correction.
    if abs(pitch-measured)<(.15 if dry else .01):return x
    f=Fraction(1/ratio).limit_denominator(1000)
    return resample_poly(x,f.numerator,f.denominator,axis=0).astype(np.float32)

def cached_piano(path,digest,pitch,measured,soft):
    # Cache only local acoustic preprocessing, not generated musical sections.
    # Source identity and preprocessing version are part of the cache key.
    root=os.environ.get("AURALUNA_SAMPLE_CACHE")
    def prepare():
        x=piano_pitch(path,digest,pitch,measured,dry=True)
        if not soft:return x
        # Stable dry acoustic tone: reduce sub-bass rumble and bright hammer ringing.
        x=sosfilt(_RUMBLE_FILTER,x,axis=0)
        upper=sosfilt(_SOFT_FILTER,x,axis=0)
        x=x-(1-10**(-5/20))*upper
        # A stable, modest stereo image; do not amplify out-of-phase ringing.
        mid=x.mean(axis=1,keepdims=True)
        return (mid+.40*(x-mid)).astype(np.float32)
    if not root:return prepare()
    try:
        folder=Path(root)
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        stat=Path(path).stat()
        key=hashlib.sha256(json.dumps(["acoustic-cache-v4-stable",digest,stat.st_size,stat.st_mtime_ns,pitch,measured,soft,SR,np.__version__]).encode()).hexdigest()
        dest=folder/(key+".npy")
        if dest.is_file():
            try:
                cached=np.load(dest,allow_pickle=False)
                if cached.dtype==np.float32 and cached.ndim==2 and cached.shape[1]==2 and len(cached)>0 and np.isfinite(cached).all():
                    os.utime(dest,None)
                    return cached
            except (OSError,ValueError,EOFError):pass
        # Verify the source via existing sample read/checksum path before saving.
        x=prepare()
        if x.nbytes>32*1024**2:return x
        with tempfile.NamedTemporaryFile(dir=folder,suffix=".tmp",delete=False) as f:
            tmp=Path(f.name)
            try:
                np.save(f,x,allow_pickle=False)
                f.flush()
                os.replace(tmp,dest)
            finally:tmp.unlink(missing_ok=True)
        # Bound disk use, never remove source recordings or job checkpoints.
        entries=sorted(folder.glob("*.npy"),key=lambda q:q.stat().st_mtime)
        total=sum(q.stat().st_size for q in entries)
        for q in entries:
            if total<=512*1024**2:break
            size=q.stat().st_size
            q.unlink(missing_ok=True)
            total-=size
        return x
    except OSError:
        return prepare()

@lru_cache(maxsize=32)
def soft_piano_pitch(path,digest,pitch,measured):
    return cached_piano(path,digest,pitch,measured,True)

@lru_cache(maxsize=32)
def dry_piano_pitch(path,digest,pitch,measured):
    return cached_piano(path,digest,pitch,measured,False)

_RUMBLE_FILTER=butter(2,32,fs=SR,btype="highpass",output="sos")
_SOFT_FILTER=butter(1,2200,fs=SR,btype="highpass",output="sos")

def dynamic(r):
    d=r["dynamic_label"]
    if d.startswith("mf"):return 65
    if d.startswith("f"):return 95
    if d.startswith("p"):return 35
    return min(115,25+int(d.lstrip("vl"))*20)

def piano_pedal_releases(notes):
    """Approximate harmonic half-pedalling with recorded tails, not synthetic strings."""
    # Bass changes are conservative pedal reset markers. Group rolled attacks.
    bass=[]
    for n in notes:
        if n.pitch>=60:continue
        if not bass or n.start-bass[-1][0]>.12:
            bass.append((n.start,n.pitch%12))
    resets=[t for i,(t,p) in enumerate(bass) if i and p!=bass[i-1][1]]
    from bisect import bisect_right
    ends=[]
    for n in notes:
        i=bisect_right(resets,n.end)
        # Preserve a modest overlap at harmonic boundaries, cap pedal wash.
        cap=n.end+(1.45 if n.pitch<60 else 1.15)
        ends.append(min(cap,resets[i]+.10) if i<len(resets) else cap)
    return ends

def recorded_pedal_ends(notes,controls,frames):
    """Interpret MIDI CC64 as damper release timing, using recorded decay only."""
    from bisect import bisect_right
    changes=sorted((float(c.time),int(c.value)) for c in controls if c.number==64)
    times=[t for t,v in changes]
    ends=[]
    for n in notes:
        i=bisect_right(times,n.end)-1
        tail=.35
        if i>=0 and changes[i][1]>=64:
            off=next((t for t,v in changes[i+1:] if v<64),frames/SR)
            tail=min(4.,max(.35,off-n.end+.35))
        ends.append(min(frames/SR,n.end+tail))
    return ends

def render(root,bank,notes,frames,rng,pedal_controls=None,solo_sleep=False):
    root=Path(root);rows=index(str(root),bank)
    out=np.zeros((frames,2),np.float32)
    last=None
    audited=set()
    previous_by_pitch={}
    gentle=solo_sleep and bank=="steinway_b" and os.environ.get("AURALUNA_SLEEP_TOUCH")=="gentle"
    ordered=sorted(notes,key=lambda n:n.start)
    pedal_ends=(recorded_pedal_ends(ordered,pedal_controls,frames) if pedal_controls is not None else piano_pedal_releases(ordered)) if bank=="steinway_b" else []
    if solo_sleep and bank=="steinway_b" and pedal_controls is None:
        # Do not truncate a chord at the next simultaneous attack.
        harmonic_ends=piano_pedal_releases(ordered)
        pedal_ends=[min(frames/SR,harmonic_ends[i],n.end+((.12 if n.pitch<60 else .20) if gentle else (.65 if n.pitch<60 else .45))) for i,n in enumerate(ordered)]
    elif gentle and pedal_controls is not None:
        # Retain the performed note lengths; avoid long pedal wash in sleep mode.
        pedal_ends=[min(end,n.end+(.12 if n.pitch<60 else .20)) for n,end in zip(ordered,pedal_ends)]
    next_same={};reattacks={}
    if bank=="steinway_b":
        for i in range(len(ordered)-1,-1,-1):
            n=ordered[i]
            if n.pitch in next_same:reattacks[i]=next_same[n.pitch]
            next_same[n.pitch]=n.start
    for i,n in enumerate(ordered):
        if not 0<=n.start<n.end or not 1<=n.velocity<=127:raise ValueError("Invalid note")
        # Reference soft touch: preserve relative expression, but avoid hard sample layers.
        velocity=min(38,max(22,round(26+(n.velocity-26)*.65))) if gentle else n.velocity
        if gentle and n.pitch<60:velocity=max(18,velocity-4)
        eligible=[r for r in rows if abs(r["midi"]-n.pitch)<=3]
        if not eligible:raise RuntimeError("No verified recording within three semitones: "+bank+" "+str(n.pitch))
        if solo_sleep and bank=="steinway_b":
            # Screen the nearest recorded pitches for clipping, DC and stationary noise.
            nearest=min(abs(r["midi"]-n.pitch) for r in eligible)
            pool=[r for r in eligible if abs(r["midi"]-n.pitch)==nearest]
            def rank(r):
                d=sample_diagnostics(str(bank_directory(root,bank)/r["path"]),r["id"])
                flutter=d.get("decay_flutter_db")
                # Prefer stable tails within comparable dynamic layers, not a
                # loud sample merely because its decay is steadier.
                velocity_error=abs(dynamic(r)-velocity)
                return (d["near_full_scale_fraction"]>.0001 or d["dc_offset"]>.01, d["terminal_noise_candidate"],
                        max(0,dynamic(r)-velocity-6) if gentle else 0,
                        velocity_error//6 if gentle else velocity_error,
                        (flutter if flutter is not None else 1.0) if gentle else 0.,
                        velocity_error,abs(r["measured_midi"]-n.pitch),r["id"]==previous_by_pitch.get(n.pitch),r["id"])
            r=min(pool,key=rank)
            previous_by_pitch[n.pitch]=r["id"]
            if rank(r)[0]:raise RuntimeError("No clean nearest-pitch piano sample")
        else:r=min(eligible,key=lambda r:(abs(r["midi"]-n.pitch),abs(dynamic(r)-n.velocity),r["id"]==last,r["id"]))
        last=r["id"]
        path=str(bank_directory(root,bank)/r["path"])
        start=round(n.start*SR)
        if start>=frames:continue
        if r["id"] not in audited:
            audited.add(r["id"])
            print("ACOUSTIC_SAMPLE_DIAGNOSTIC "+json.dumps({"sample":r["id"],"bank":bank,**sample_diagnostics(path,r["id"])}),flush=True)
        sustained=bank in ("flute","cello")
        release=.65 if sustained else .8
        if bank=="steinway_b":
            x=soft_piano_pitch(path,r["id"],n.pitch,r["measured_midi"]) if gentle else (dry_piano_pitch(path,r["id"],n.pitch,r["measured_midi"]) if solo_sleep else piano_pitch(path,r["id"],n.pitch,r["measured_midi"]))
            # Preserve the recorded decay, with a register-dependent release.
            # Shorten same-key tails at a reattack rather than stacking voices.
            release=(.12 if n.pitch<60 else .20) if gentle else .35 if pedal_controls is not None else (((.26 if n.pitch<60 else .34) if gentle else (.75 if n.pitch<60 else .55)) if solo_sleep else (1.45 if n.pitch<60 else 1.15))
            end=min(frames,start+len(x),round(pedal_ends[i]*SR))
            if i in reattacks:end=min(end,round((reattacks[i]+(0. if solo_sleep else .06))*SR))
            length=end-start
            if length<=0:continue
            y=x[:length].copy()
            release=min(release,max(.06,(end/SR)-n.end))
        else:
            x=read(path,r["id"])
            ratio=2**((n.pitch-r["measured_midi"])/12)
            length=min(frames-start,int((len(x)-1)/ratio),round((n.end-n.start+release)*SR))
            if length<=0:continue
            from fractions import Fraction
            f=Fraction(1/ratio).limit_denominator(1000)
            y=resample_poly(x,f.numerator,f.denominator,axis=0)[:length].copy()
        length=len(y)
        # Soft piano attacks follow the requested playing velocity, while
        # retaining the recorded hammer transient rather than synthesizing it.
        attack=(.012+.018*max(0.,min(1.,(48-n.velocity)/24))) if bank=="steinway_b" else (.09 if sustained else .008)
        if solo_sleep and bank=="steinway_b":attack=.008+.010*max(0.,min(1.,(48-n.velocity)/24))
        if solo_sleep and bank=="steinway_b":
            # Gentle fade prevents a sharp attack; no synthetic vibrato or modulation.
            attack=(.020+.012*max(0.,min(1.,(48-velocity)/24))) if gentle else (.022+.010*max(0.,min(1.,(48-n.velocity)/24)))
        a=min(length//2,int(attack*SR))
        b=min(length//2,int(release*SR))
        if a:y[:a]*=(.5-.5*np.cos(np.linspace(0,np.pi,a)))[:,None]
        if b:y[-b:]*=(.5+.5*np.cos(np.linspace(0,np.pi,b)))[:,None]
        note_gain=(velocity/80)**(.95 if gentle else .6)
        if gentle:
            # C4 and above carry the melody; lower notes are accompaniment.
            note_gain*=.20 if n.pitch<60 else .70
        out[start:start+length]+=y*note_gain
    return out
