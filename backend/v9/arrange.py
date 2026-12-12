"""Render an existing Aria arrangement with acoustic samples; no synthetic fallback."""
import argparse, json, re, subprocess, tempfile, math, os
from pathlib import Path
from functools import lru_cache
import numpy as np
import pretty_midi as pm
import soundfile as sf
from scipy.signal import resample_poly, butter, sosfilt, fftconvolve
from scipy.ndimage import map_coordinates

SR=48000
P=argparse.ArgumentParser()
P.add_argument("--root",default="/kaggle/working/Auraluna-V9")
P.add_argument("--midi",default=None)
P.add_argument("--instruments",default="felt_piano,flute,cello,harp")
P.add_argument("--nature",choices=["none","rain","river","ocean","forest"],default="river")
P.add_argument("--mood",choices=["luxury_spa","deep_sleep","meditation","study_focus"],default="luxury_spa")
P.add_argument("--seconds",type=int,default=30)
P.add_argument("--section",action="store_true")
P.add_argument("--gains",default="{}")
a=P.parse_args()
gains=json.loads(a.gains)
if not isinstance(gains,dict) or any(not isinstance(v,(int,float)) or not math.isfinite(v) or not -60<=v<=12 for v in gains.values()):raise ValueError("Gains must be dB offsets between -60 and +12")
root=Path(a.root)
assert 15<=a.seconds<=300
names=a.instruments.split(",")
assert names and len(set(names))==len(names) and set(names)<=set(["felt_piano","grand_piano","flute","cello","harp","handpan","bansuri","singing_bowls","clarinet","oboe","bassoon","nylon_guitar","upright_piano","steel_guitar","steinway_b","concert_harp","orchestral_flute","cello_section"])
src=Path(a.midi) if a.midi else max((root/"productions").rglob("arrangement.mid"),key=lambda p:p.stat().st_mtime)
out=src.parent/"ensemble"
out.mkdir(exist_ok=True)
rng=np.random.default_rng(int(os.environ["AURALUNA_PERFORMANCE_SEED"]) if "AURALUNA_PERFORMANCE_SEED" in os.environ else None)
original=pm.PrettyMIDI(str(src))
notes=sorted([n for i in original.instruments if not i.is_drum for n in i.notes if n.start<a.seconds],key=lambda n:n.start)
# Master-score windows may contain genuine rests and final padding.
master_window=os.environ.get("AURALUNA_MASTER_SCORE_WINDOW")=="1"
if not notes:raise RuntimeError("Source MIDI contains no notes")
trained_sleep=os.environ.get("AURALUNA_TRAINED_ENSEMBLE")=="1" and a.mood=="deep_sleep" and names==["steinway_b"]
if not master_window and not trained_sleep and max(n.end for n in notes)<a.seconds*.8:
    raise RuntimeError(f"Independent MIDI duration inadequate: last note {max(n.end for n in notes):.3f}s, requested {a.seconds}s")
if trained_sleep:
    print(f"PIANO_RENDER: score ends {max(n.end for n in notes):.3f}s; audio window {a.seconds}s; full-track silence checks retained",flush=True)
frames=a.seconds*SR
def note(p,s,e,v):
    return pm.Note(int(v),int(p),float(s),float(min(e,a.seconds)))
trained_ensemble=os.environ.get("AURALUNA_TRAINED_ENSEMBLE")=="1"
if trained_ensemble:
    from trained_instruments import PROGRAMS
    if any(n not in PROGRAMS for n in names):
        raise ValueError("Selected instrument does not support independent trained MIDI")
    if len({PROGRAMS[n] for n in names})!=len(names):
        raise ValueError("Select only one acoustic variant per MIDI instrument")
    parts={n:[note(v.pitch,v.start,v.end,v.velocity) for t in original.instruments if not t.is_drum and t.program==PROGRAMS[n] for v in t.notes if v.start<a.seconds] for n in names}
    if any(not ns for ns in parts.values()):
        raise RuntimeError("Missing independent trained instrument track")
    # External expressive performer may opt out of legacy phrase shaping.
    # This is a rendering contract, not evidence that a trained model is installed.
    preserve_piano=os.environ.get("AURALUNA_PRESERVE_PIANO_EXPRESSION")=="1"
    if preserve_piano and (names!=["steinway_b"] or os.environ.get("AURALUNA_TRAINED_PERFORMANCE")!="1"):
        raise RuntimeError("Preserved piano expression requires trained solo Steinway")
    # Deterministic phrase shaping on the independent neural score.
    # Preserve pitches, chord membership and note count; no random jitter.
    if a.mood in ("luxury_spa","deep_sleep","meditation","study_focus"):
        for name,ns in parts.items():
            if preserve_piano and name=="steinway_b":continue
            ordered=sorted(ns,key=lambda n:(n.start,n.pitch))
            groups=[]
            for n in ordered:
                if not groups or n.start-groups[-1][0].start>.025:
                    groups.append([])
                groups[-1].append(n)
            center=float(np.median([n.velocity for n in ns]))
            sustained=name in ("cello","cello_section","flute","orchestral_flute","clarinet","oboe","bassoon")
            for j,g in enumerate(groups):
                t=g[0].start
                phase=(t%8.0)/8.0
                arc=math.sin(math.pi*phase)
                offset=.035*math.sin(2*math.pi*t/8.0)
                next_time=groups[j+1][0].start if j+1<len(groups) else a.seconds
                top=max(n.pitch for n in g)
                for n in g:
                    original_duration=n.end-n.start
                    base=42 if a.mood=="deep_sleep" else 52
                    emphasis=(1 if sustained else (2 if n.pitch==top else -2))
                    if a.mood=="deep_sleep" and name=="steinway_b":
                        # Retain the neural performance; gently favour the melody over low accompaniment.
                        emphasis=2 if n.pitch==top and len(g)>1 else 0
                        bass_trim=2 if n.pitch<52 else 0
                        n.velocity=int(np.clip(center+.85*(n.velocity-center)+emphasis-bass_trim+2*arc-1,24,65))
                    else:
                        n.velocity=int(np.clip(base+.65*(n.velocity-center)+8*arc-4+emphasis,24,72))
                    start=min(a.seconds-.005,max(0.,n.start+offset))
                    end=min(a.seconds,start+original_duration)
                    if sustained and len(g)==1 and next_time>n.start+.10:
                        end=min(a.seconds,max(start+.005,min(next_time-.025,end+.05)))
                    n.start=start
                    n.end=max(start+.001,end)
    style=os.environ.get("AURALUNA_FLUTE_STYLE")
else:
    roles={"steinway_b":"grand_piano","concert_harp":"harp","orchestral_flute":"flute","cello_section":"cello"}
    parts={n:[] for n in dict.fromkeys(roles.get(n,n) for n in names)}
    for name in ("felt_piano","grand_piano","upright_piano"):
        if name in parts: parts[name]=[note(n.pitch,n.start,n.end,n.velocity) for n in notes]
    if os.environ.get("AURALUNA_REGENERATE")=="1":
        for name in ("felt_piano","grand_piano","upright_piano"):
            if name in parts:
                parts[name]=[note(n.pitch,max(0,n.start+float(rng.uniform(-.025,.025))),max(n.start+.05,n.end+float(rng.uniform(-.04,.04))),int(np.clip(n.velocity+rng.integers(-4,5),28,68))) for n in notes if n.start<a.seconds-.05]
    last=69
    if "handpan" in parts:
        import fluidsynth
        synth=fluidsynth.Synth(gain=.8,samplerate=SR)
        sfid=synth.sfload(str(next((root/"instruments/handpan").rglob("*.sf2"))))
        synth.program_select(0,sfid,0,0)
        playable=[]
        for pitch in range(36,89):
            synth.all_sounds_off(0); synth.noteon(0,pitch,65)
            x=np.asarray(synth.get_samples(12000),dtype=np.float32)
            if np.sqrt(np.mean(x*x))>15:playable.append(pitch)
        synth.delete()
        if not playable:raise RuntimeError("No playable handpan keys")
        for t in np.cumsum(rng.uniform(2.8,4.5,size=int(a.seconds/2)+1)):
            if t>=a.seconds-1:break
            active=[n for n in notes if n.start<t+1 and n.end>t]
            compatible=[p for p in playable if any(p%12==n.pitch%12 for n in active)]
            if not compatible:continue
            pitch=int(rng.choice(compatible))
            parts["handpan"].append(note(pitch,t,t+float(rng.uniform(2.0,3.0)),rng.integers(38,49)))
    for t in np.arange(0,a.seconds-1,4):
        active=[n for n in notes if n.start<t+1.2 and n.end>t]
        if not active: continue
        bass=min(n.pitch for n in active)
        pcs=set(n.pitch%12 for n in active)
        if "cello" in parts:
            pitch=next(p for p in range(40,52) if p%12==bass%12)
            parts["cello"].append(note(pitch,t+.15,t+3.5,rng.integers(35,45)))
        if "flute" in parts and (not parts["flute"] or rng.random()<(.60 if a.mood=="deep_sleep" else .78)):
            choices=[p for p in range(65,82) if p%12 in pcs]
            pitch=min(choices,key=lambda p:abs(p-last)+rng.uniform(0,4))
            parts["flute"].append(note(pitch,t+.6,t+float(rng.uniform(2.5,3.4)),rng.integers(39,49))); last=pitch
        for wind,lo,hi in (("clarinet",55,77),("oboe",60,80),("bassoon",40,65)):
            if wind not in parts:continue
            if parts[wind] and rng.random()<.25:continue
            candidates=[p for p in range(lo,hi) if p%12 in pcs]
            if wind=="bassoon":candidates=[p for p in candidates if p%12==bass%12] or candidates
            if candidates:
                prior=parts[wind][-1].pitch if parts[wind] else (lo+hi)//2
                pitch=min(candidates,key=lambda p:abs(p-prior)+rng.uniform(0,3))
                parts[wind].append(note(pitch,t+.45,t+2.9,rng.integers(32,49)))
        for guitar_name in ("nylon_guitar","steel_guitar"):
            if guitar_name not in parts:continue
            # Fingerpicked chord tones with a low root and gentle staggered upper notes.
            root_pitch=next(p for p in range(40,52) if p%12==bass%12)
            upper=sorted(p for p in range(55,68) if p%12 in pcs)
            pattern=[root_pitch]+upper[:3]+upper[:2][::-1]
            for j,pitch in enumerate(pattern):
                onset=t+.10+j*.55+float(rng.uniform(0,.025))
                if onset<a.seconds-.1:parts[guitar_name].append(note(pitch,onset,onset+1.7,rng.integers(38,53)))
        if "harp" in parts and (not parts["harp"] or rng.random()<.70):
            choices=sorted({next(p for p in range(60,72) if p%12==pc) for pc in pcs})
            for j,p in enumerate(choices[:3]):
                parts["harp"].append(note(p,t+.25+j*.45,t+2.5+j*.45,rng.integers(33,43)))
    # Let the upper voice of the composition guide a melodic lead, rather
    # than selecting one arbitrary chord tone every four seconds.
    if os.environ.get("AURALUNA_REGENERATE")!="1":
        melodic_roles=[k for k in ("flute","oboe","clarinet","cello","bassoon") if k in parts]
        groups=[]
        for n in notes:
            if not groups or n.start-groups[-1][0].start>.055:groups.append([])
            groups[-1].append(n)
        melody_notes=[max(g,key=lambda n:n.pitch) for g in groups]
        if melodic_roles and melody_notes:
            leader=melodic_roles[0]
            ranges={"flute":(65,81),"oboe":(60,79),"clarinet":(55,76),"cello":(48,67),"bassoon":(40,64)}
            lo,hi=ranges[leader];prior=(lo+hi)//2
            directed=[]
            piano_present=any(k in parts for k in ("felt_piano","grand_piano","upright_piano"))
            for j,n in enumerate(melody_notes):
                if n.start>=a.seconds-.15:continue
                # With piano, use alternating response phrases; otherwise carry the melody.
                if piano_present and int(n.start//8)%2==0:continue
                if directed and n.start-directed[-1].start<.38:continue
                choices=[p for p in range(lo,hi+1) if p%12==n.pitch%12]
                if not choices:continue
                p=min(choices,key=lambda x:abs(x-prior)+.35*abs(x-n.pitch))
                start=n.start+(.12 if piano_present else .025)
                end=min(a.seconds,max(start+.20,n.end))
                if end<=start:continue
                if directed and directed[-1].end>start-.045:
                    directed[-1].end=max(directed[-1].start+.05,start-.045)
                directed.append(note(p,start,end,int(np.clip(n.velocity*.75+6,30,55))))
                prior=p
            if directed:parts[leader]=directed
    style=os.environ.get("AURALUNA_FLUTE_STYLE")
    if "flute" in parts and style in ("morning_flute","garden_flute","moonlit_flute"):
        from flute_songs import melody
        tonic=int(os.environ.get("AURALUNA_TONIC","50"))+12
        parts["flute"]=[note(*event) for event in melody(style,a.seconds,tonic,rng)]

    # Sleep arrangements reserve the bass register for the supporting bowed voice.
    if a.mood=="deep_sleep" and os.environ.get("AURALUNA_REGENERATE")!="1":
        if "cello" in parts or "bassoon" in parts:
            for name in ("felt_piano","grand_piano","upright_piano"):
                if name in parts:
                    for n in parts[name]:
                        while n.pitch<55:n.pitch+=12
        # Leave genuine spaces between sustained responses; retain the melody.
        for name in ("cello","bassoon","flute","clarinet","oboe"):
            if name in parts:
                for n in parts[name]:
                    n.end=min(n.end,n.start+2.8)

    parts={n:[note(v.pitch,v.start,v.end,v.velocity) for v in parts[roles.get(n,n)]] for n in names}
    # Instrument-specific performance direction; retain the trained piano's timing.
    # These are acoustic articulation heuristics, not separately trained models.
    if os.environ.get("AURALUNA_REGENERATE")!="1":
        wind_names={"flute","orchestral_flute","clarinet","oboe","bassoon"}
        plucked_names={"harp","concert_harp","nylon_guitar","steel_guitar"}
        for name,ns in parts.items():
            if name not in wind_names|plucked_names|{"cello","cello_section","handpan"}:continue
            ordered=sorted(ns,key=lambda n:(n.start,n.pitch))
            for j,n in enumerate(ordered):
                arc=math.sin(2*math.pi*n.start/24)
                n.velocity=int(np.clip(n.velocity+2*arc,25,65))
                if name in wind_names:
                    # Give monophonic wind phrases a breath at phrase boundaries.
                    next_start=ordered[j+1].start if j+1<len(ordered) else a.seconds
                    gap=.24 if (j+1)%4==0 else .045
                    if next_start>n.start+.12:n.end=min(n.end,next_start-gap)
                    n.end=max(n.start+.04,min(n.end,a.seconds))
                elif name in {"cello","cello_section"}:
                    next_start=ordered[j+1].start if j+1<len(ordered) else a.seconds
                    if next_start>n.start+.08:n.end=min(a.seconds,next_start,n.end+.12)
                elif name in plucked_names:
                    n.velocity=max(25,n.velocity-(2 if j%3 else 0))
    # Shared phrase timing and melody/accompaniment balance, not random per-note jitter.
    if a.mood in ("luxury_spa","deep_sleep","meditation") and "steinway_b" in parts and os.environ.get("AURALUNA_REGENERATE")!="1" and os.environ.get("AURALUNA_TRAINED_PERFORMANCE")!="1":
        ns=sorted(parts["steinway_b"],key=lambda n:(n.start,n.pitch))
        groups=[]
        for n in ns:
            if not groups or n.start-groups[-1][0].start>.035:groups.append([])
            groups[-1].append(n)
        shaped=[]
        for g in groups:
            t=g[0].start
            phrase=math.sin(2*math.pi*t/16)
            offset=.025*phrase
            top=max(n.pitch for n in g)
            for j,n in enumerate(g):
                start=max(0.,n.start+offset+min(j,4)*.009)
                end=min(a.seconds,n.end+offset+.075)
                if end<=start+.025:continue
                v=int(np.clip(n.velocity+2*phrase+(1 if n.pitch==top else -3),24,42)) if a.mood=="deep_sleep" else int(np.clip(44+(n.velocity-50)*.55+4*phrase+(3 if n.pitch==top else -5),28,65))
                shaped.append(note(n.pitch,start,end,v))
        if shaped:parts["steinway_b"]=shaped

# Introduce voices gradually on the opening section only. Do not restart
# the intro on every section or alter a regenerated individual stem.
intro_enabled=not trained_ensemble and a.mood in ("deep_sleep","luxury_spa","meditation") and int(os.environ.get("AURALUNA_SECTION","0"))==0 and os.environ.get("AURALUNA_REGENERATE")!="1"
lead=next((n for n in ("felt_piano","grand_piano","upright_piano","steinway_b","harp","concert_harp","nylon_guitar","steel_guitar","flute","orchestral_flute","bansuri","clarinet","oboe","cello","cello_section","bassoon","handpan","singing_bowls") if n in names),names[0])
intro_delays={}
if intro_enabled:
    span=min(18.,a.seconds*.4)
    order=[lead]+[n for n in names if n!=lead]
    for index,name in enumerate(order):
        delay=0. if index==0 else span*(.35+.65*(index-1)/max(1,len(order)-2))
        intro_delays[name]=delay
        ns=parts[name]
        if not ns:continue
        if name==lead:
            if os.environ.get("AURALUNA_TRAINED_PERFORMANCE")=="1":continue
            # Single, gentle mid-register note rather than a bass chord attack.
            opening=[n for n in ns if n.start<min(4.,span*.45)]
            if opening:
                first=min(opening,key=lambda n:(abs(n.pitch-65),n.start))
                start=min(n.start for n in opening)
                first_duration=max(.15,min(3.2,first.end-first.start))
                first.start=start;first.end=min(a.seconds,start+first_duration)
                first.velocity=min(first.velocity,34)
                parts[name]=[first]+[n for n in ns if n.start>=min(4.,span*.45)]
        else:
            remaining=[n for n in ns if n.start>=delay]
            if remaining:parts[name]=remaining
            else:
                # Retain coverage in short previews with a gentle later entry.
                first=ns[-1]
                duration=min(first.end-first.start,a.seconds-delay-.05)
                if duration>0:parts[name]=[note(first.pitch,delay,delay+duration,min(first.velocity,36))]
def intro_envelope(x,name):
    if not intro_enabled:return x
    delay=int(intro_delays.get(name,0.)*SR)
    # Lead already receives a master fade; avoid multiplying two long fades.
    fade=min(int((.35 if name==lead else min(3.,a.seconds*.12))*SR),max(0,len(x)-delay))
    x[:delay]=0
    if fade:
        w=(.5-.5*np.cos(np.linspace(0,np.pi,fade,dtype=np.float32)))[:,None]
        x[delay:delay+fade]*=w
    post_rms=float(np.sqrt(np.mean(x*x,dtype=np.float64)))
    track_quality[name]["post_opening_rms_dbfs"]=20*math.log10(max(post_rms,1e-12))
    if post_rms<10**(-85/20):raise RuntimeError("Instrument silent after opening envelope: "+name)
    track_quality[name]["opening_delay_seconds"]=delay/SR
    track_quality[name]["opening_fade_seconds"]=fade/SR
    return x

@lru_cache(maxsize=48)
def load(path):
    x,s=sf.read(path,dtype="float32",always_2d=True)
    if s!=SR:
        g=math.gcd(s,SR); x=resample_poly(x,SR//g,s//g,axis=0).astype(np.float32)
    if not np.isfinite(x).all():raise RuntimeError("Invalid source recording: "+path)
    x=x-np.mean(x,axis=0,dtype=np.float64).astype(np.float32)
    return x
def stereo(x):
    return np.repeat(x,2,axis=1) if x.shape[1]==1 else x[:,:2]
def mix_note(bus,x,n,attack,release):
    start=round(n.start*SR)
    length=min(len(x),round((n.end-n.start+release)*SR),len(bus)-start)
    if length<=0:return
    x=stereo(x[:length]).copy()
    k=min(length//2,max(1,round(attack*SR)))
    r=min(length//2,max(1,round(release*SR)))
    if k:x[:k]*=(.5-.5*np.cos(np.linspace(0,np.pi,k,dtype=np.float32)))[:,None]
    if r:x[-r:]*=(.5+.5*np.cos(np.linspace(0,np.pi,r,dtype=np.float32)))[:,None]
    bus[start:start+length]+=x*(n.velocity/127)**.8
def felt(ns):
    sfz=next((root/"instruments/felt_piano").rglob("*.sfz"))
    text=sfz.read_text(errors="replace")
    regions=[]
    for block in text.split("<region>")[1:]:
        d=dict(re.findall(r"(\w+)=([^\s<>]+)",block.split("<")[0]))
        if "sample" not in d:continue
        key=int(d.get("pitch_keycenter",d.get("key",d.get("lokey","-1"))))
        regions.append((key,int(d.get("lovel",0)),int(d.get("hivel",127)),sfz.parent/d["sample"].replace("\\","/")))
    if not regions:raise RuntimeError("No SFZ regions")
    bus=np.zeros((frames,2),np.float32)
    for n in ns:
        candidates=[r for r in regions if r[1]<=n.velocity<=r[2]]
        if not candidates:raise RuntimeError("Missing velocity layer")
        key,lo,hi,path=min(candidates,key=lambda r:(abs(r[0]-n.pitch),abs((r[1]+r[2])/2-n.velocity)))
        if key!=n.pitch:raise RuntimeError("Missing exact felt piano key "+str(n.pitch))
        mix_note(bus,load(str(path)),n,.012 if a.mood in ("luxury_spa","deep_sleep","meditation") else .005,.75 if a.mood in ("luxury_spa","deep_sleep","meditation") else .35)
    return bus
def acoustic(name,ns):
    files=[]
    for path in (root/"instruments"/name).rglob("*.wav"):
        stem=path.stem
        if name=="flute" and "susnv" not in stem.lower():continue
        if name=="cello" and "susvib" not in stem.lower():continue
        m=re.search(r"_([A-G][#b]?-?\d+)_",stem)
        if m:files.append((pm.note_name_to_number(m.group(1))+12,path))
    if not files:raise RuntimeError("No sustained samples for "+name)
    bus=np.zeros((frames,2),np.float32)
    for n in ns:
        nearest=min(abs(p-n.pitch) for p,_ in files)
        candidates=sorted([(p,path) for p,path in files if abs(p-n.pitch)==nearest],key=lambda r:str(r[1]))
        # Vary only among equally close authentic recordings; preserve stereo.
        preferred=[r for r in candidates if re.search(r"(?:_|-)v1(?:_|$)",r[1].stem,re.I)] if n.velocity<45 else candidates
        pool=preferred or candidates
        pitch,path=pool[int(rng.integers(len(pool)))]
        x=load(str(path))
        ratio=2**((n.pitch-pitch)/12)
        size=min(int((n.end-n.start+.85)*SR),int((len(x)-1)/ratio))
        if size<1:continue
        if abs(ratio-1)<1e-8:y=x[:size].copy()
        else:
            positions=np.arange(size,dtype=np.float64)*ratio
            y=np.column_stack([map_coordinates(x[:,c],[positions],order=3,mode="nearest") for c in range(x.shape[1])])
        attack=float(rng.uniform(.08,.18)) if name=="flute" else float(rng.uniform(.14,.26))
        release=float(rng.uniform(.40,.65)) if name=="flute" else float(rng.uniform(.55,.85))
        mix_note(bus,y,n,attack,release)
    return bus
def font_render(name,ns):
    font=next((root/"instruments"/name).rglob("*.sf2"))
    with tempfile.TemporaryDirectory() as tmp:
        mid=Path(tmp)/"part.mid"; wav=Path(tmp)/"part.wav"
        m=pm.PrettyMIDI(); i=pm.Instrument(0);i.notes=ns;m.instruments.append(i);m.write(str(mid))
        with (out/(name+".log")).open("w") as log:
            subprocess.run(["fluidsynth","-ni","-g","0.8","-r",str(SR),"-O","s24","-T","wav","-F",str(wav),str(font),str(mid)],stdout=log,stderr=subprocess.STDOUT,check=True)
        if sf.info(wav).subtype!="PCM_24":raise RuntimeError("SoundFont renderer did not produce 24-bit PCM")
        x,s=sf.read(wav,dtype="float32",always_2d=True)
        assert s==SR
        return np.pad(stereo(x[:frames]),((0,max(0,frames-len(x))),(0,0)))
def balance(x,db,cap=8):
    rms=float(np.sqrt(np.mean(x*x)))
    if not np.isfinite(rms) or rms<1e-8:raise RuntimeError("Silent or invalid track")
    return x*min(cap,10**(db/20)/rms)
mix=np.zeros((frames,2),np.float32)
levels={"felt_piano":-30,"grand_piano":-30,"flute":-36,"cello":-38,"harp":-37,"handpan":-31,"bansuri":-31,"singing_bowls":-39,"clarinet":-37,"oboe":-39,"bassoon":-38,"nylon_guitar":-32,"upright_piano":-30,"steel_guitar":-34,"steinway_b":-30,"concert_harp":-37,"orchestral_flute":-36,"cello_section":-38}
if trained_ensemble and a.mood in ("luxury_spa","meditation","deep_sleep") and len(names)>1:
    # Initial acoustic ensemble targets; user gain offsets remain independent.
    for name in names:
        levels[name]=(-32 if name in ("felt_piano","grand_piano","upright_piano","steinway_b") else -35 if name in ("cello","cello_section","bassoon") else -34) - (2 if a.mood=="deep_sleep" else 0)
report={}
# Subtle gain-only placement keeps stereo recordings intact and avoids phase widening.
positions={"felt_piano":0,"grand_piano":0,"flute":.17,"cello":-.16,"harp":.12,"handpan":-.08,"bansuri":.10,"singing_bowls":-.07,"clarinet":.13,"oboe":-.12,"bassoon":-.09,"nylon_guitar":-.08,"upright_piano":0,"steel_guitar":.08,"steinway_b":0,"concert_harp":.12,"orchestral_flute":.17,"cello_section":-.16}
def place(x,name):
    pan=positions[name]
    x[:,0]*=math.sqrt(1-pan);x[:,1]*=math.sqrt(1+pan)
    return x
track_quality={}
# Dry reference path isolates artificial room and spectral processing for neural solo sleep.
dry_sleep_piano=trained_ensemble and a.mood=="deep_sleep" and names==["steinway_b"]
stable_sleep_piano=dry_sleep_piano and os.environ.get("AURALUNA_SLEEP_TOUCH")=="gentle"
def restore_noise(x, gentle=False):
    # Learn a stationary noise spectrum only from demonstrably quiet,
    # non-digital-silence frames. Never treat an entire soft musical note as noise.
    from scipy.signal import stft,istft
    from scipy.ndimage import uniform_filter
    n=2048;hop=512
    f,t,z=stft(x.T,fs=SR,nperseg=n,noverlap=n-hop,axis=-1)
    power=np.mean(np.abs(z)**2,axis=0)
    level=power.sum(axis=0)
    reference=float(np.percentile(level,85))
    quiet=(level>reference*1e-9)&(level<reference*.001)
    report={"status":"skipped_no_reliable_noise_profile","quiet_frames":int(quiet.sum()),"max_attenuation_db":0.}
    if reference<=1e-20 or quiet.sum()<25:return x,report
    profile=np.median(power[:,quiet],axis=1)
    flatness=float(np.exp(np.mean(np.log(profile+1e-20)))/max(np.mean(profile),1e-20))
    report["profile_flatness"]=flatness
    if flatness<.12:return x,report
    # Linked stereo mask; conservative six dB ceiling and smoothing protect timbre.
    gain=np.sqrt(np.maximum(.50 if gentle else .25,1-(.85 if gentle else 1.15)*profile[:,None]/np.maximum(power,1e-20)))
    gain=uniform_filter(gain,size=(3,5),mode="nearest")
    gain[f<100]=1
    _,y=istft(z*gain[None,:,:],fs=SR,nperseg=n,noverlap=n-hop)
    y=y.T[:len(x)].astype(np.float32)
    if y.shape!=x.shape or not np.isfinite(y).all():return x,report
    change=float(np.sum((y-x)**2,dtype=np.float64)/max(np.sum(x*x,dtype=np.float64),1e-20))
    report["relative_removed_energy"]=change
    if change>(.008 if gentle else .015):
        report["status"]="skipped_excessive_signal_change"
        return x,report
    report.update(status="applied",max_attenuation_db=float(-20*np.log10(max(gain.min(),1e-12))))
    return y,report
def clean_track(x,name):
    if not np.isfinite(x).all():raise RuntimeError("Non-finite track: "+name)
    # Floating-point accumulation can legitimately exceed digital full scale.
    # Apply constant headroom before any processing or integer PCM conversion.
    # Preserve relative dynamics rather than clipping or compressing individual notes.
    raw_peak=float(np.max(np.abs(x)))
    gain=min(1.,10**(-6/20)/max(raw_peak,1e-12))
    if gain<1.:x=x*gain
    energy=float(np.mean(x*x,dtype=np.float64))
    # Remove DC and subsonic rumble without cutting musical bass fundamentals.
    x=sosfilt(butter(2,22,fs=SR,btype="highpass",output="sos"),x,axis=0).astype(np.float32)
    restoration={"status":"skipped_recorded_phrase"}
    if dry_sleep_piano and name=="steinway_b":
        denoise=os.environ.get("AURALUNA_SLEEP_DENOISE","auto")
        if denoise in ("gentle","auto"):x,restoration=restore_noise(x,gentle=True)
        else:restoration={"status":"bypassed_dry_piano_reference"}
    elif os.environ.get("AURALUNA_SLEEP_DENOISE","auto") in ("auto","gentle"):x,restoration=restore_noise(x,gentle=True)
    if dry_sleep_piano and name=="steinway_b" and (stable_sleep_piano or os.environ.get("AURALUNA_CHATGPT_SCORE")=="1"):
        # Warm reference timbre: measured recording has ~99.46% spectral
        # power below 1 kHz. Start with conservative shaping rather than
        # force exact matching or erase natural acoustic overtones.
        x=sosfilt(butter(2,40,fs=SR,btype="highpass",output="sos"),x,axis=0)
        # Preserve the acoustic harmonics; add body rather than over-darkening.
        # Parallel low shelf using a first-order low-pass; unity at high frequencies.
        warmth=sosfilt(butter(1,200,fs=SR,btype="lowpass",output="sos"),x,axis=0)
        warmth_db=1.0 if stable_sleep_piano else 1.5
        x=x+(10**(warmth_db/20)-1)*warmth
        brightness=sosfilt(butter(2,[2000,4000],fs=SR,btype="bandpass",output="sos"),x,axis=0)
        attack_cut_db=2.5 if stable_sleep_piano else 2.0
        x=x-(1-10**(-attack_cut_db/20))*brightness
        x=sosfilt(butter(2,5500,fs=SR,btype="lowpass",output="sos"),x,axis=0).astype(np.float32)
        restoration["reference_tone"]={"highpass_hz":40,"low_shelf_approx_db":warmth_db,"low_shelf_hz":200,"attack_band_reduction_db":attack_cut_db,"attack_band_hz":[2000,4000],"lowpass_hz":5500,"scope":"Warm acoustic reference EQ; measured output comparison required"}
    # Conservative adaptive EQ enhancer, operating on existing acoustic energy.
    # No exciter, saturation, stereo widening, or artificial reverberation.
    if dry_sleep_piano and not stable_sleep_piano and name=="steinway_b" and os.environ.get("AURALUNA_ACOUSTIC_ENHANCER","auto")=="auto":
        from scipy.signal import welch, sosfiltfilt
        hz,psd=welch(x,fs=SR,nperseg=min(8192,len(x)),axis=0)
        power=psd.sum(axis=1)
        total_power=max(float(power.sum()),1e-20)
        body=float(power[(hz>=60)&(hz<250)].sum()/total_power)
        clarity=float(power[(hz>=700)&(hz<1800)].sum()/total_power)
        harshness=float(power[(hz>=2000)&(hz<4000)].sum()/total_power)
        # Small corrections only, conditional on measured band energy.
        body_db=float(np.clip(10*math.log10(.35*max(1-body,1e-9)/(.65*max(body,1e-9))),-1.5,.5)) if body>.025 else 0.
        clarity_db=min(.8,max(0.,10*math.log10(.09/max(clarity,1e-9)))) if clarity>.01 and harshness<.035 else 0.
        harsh_db=min(1.5,max(0.,10*math.log10(max(harshness,1e-9)/.05)))
        original=x.copy()
        for lo,hi,db in [(60,250,body_db),(700,1800,clarity_db),(2000,4000,-harsh_db)]:
            if abs(db)<.05:continue
            band=sosfiltfilt(butter(2,[lo,hi],fs=SR,btype="bandpass",output="sos"),original,axis=0)
            x=(x+(10**(db/20)-1)*band).astype(np.float32)
        # Reject processing that materially changes the original piano signal.
        delta=float(np.sum((x-original)**2,dtype=np.float64)/max(np.sum(original**2,dtype=np.float64),1e-20))
        applied=bool(np.isfinite(x).all() and delta<=.02)
        if not applied:x=original
        restoration["acoustic_enhancer"]={"status":"applied" if applied and max(abs(body_db),clarity_db,harsh_db)>=.05 else ("unchanged" if applied else "bypassed_signal_protection"),"body_fraction":body,"clarity_fraction":clarity,"harshness_fraction":harshness,"body_gain_db":body_db if applied else 0.,"clarity_gain_db":clarity_db if applied else 0.,"harshness_cut_db":harsh_db if applied else 0.,"relative_difference_energy":delta,"scope":"Adaptive low-gain acoustic EQ; no new harmonics; listening verification required"}
    # Refine authentic stereo side detail against measured correlation, not
    # just a theoretical mid/side ratio. Preserve low bass and mono centre.
    if dry_sleep_piano and not stable_sleep_piano and name=="steinway_b" and os.environ.get("AURALUNA_ACOUSTIC_ENHANCER","auto")=="auto":
        from scipy.signal import sosfiltfilt
        mid=(x[:,0]+x[:,1])*.5
        side=(x[:,0]-x[:,1])*.5
        me=float(np.mean(mid*mid,dtype=np.float64))
        se=float(np.mean(side*side,dtype=np.float64))
        def stereo_corr(z):
            l=z[:,0];r=z[:,1]
            lp=float(np.var(l,dtype=np.float64));rp=float(np.var(r,dtype=np.float64))
            return float(np.clip((np.mean(l*r,dtype=np.float64)-float(np.mean(l,dtype=np.float64))*float(np.mean(r,dtype=np.float64)))/max(math.sqrt(lp*rp),1e-20),-1.,1.))
        initial=stereo_corr(x)
        achieved=initial
        width=1.
        mono_loss=10*math.log10(max(me,1e-20)/max(me+se,1e-20))
        if initial>.35 and .005<se/max(me,1e-20)<.6:
            upper_side=sosfiltfilt(butter(2,120,fs=SR,btype="highpass",output="sos"),side).astype(np.float32)
            # Search bounded existing-side gains. Never synthesize side content
            # or accept poor mono compatibility just to hit a reference number.
            for trial in (1.2,1.4,1.6,1.8,2.0,2.2):
                addition=(trial-1)*upper_side
                candidate=x.copy()
                candidate[:,0]+=addition
                candidate[:,1]-=addition
                total=float(np.mean(candidate*candidate,dtype=np.float64))
                loss=10*math.log10(max(me,1e-20)/max(total,1e-20))
                if not np.isfinite(candidate).all() or loss< -2.5:break
                corr=stereo_corr(candidate)
                if corr<.20:break
                if abs(corr-.294)<abs(achieved-.294):
                    width=trial;achieved=corr;mono_loss=loss
                if corr<=.35:break
            if width>1.:
                addition=(width-1)*upper_side
                x[:,0]+=addition;x[:,1]-=addition
        restoration["natural_stereo"]={"side_gain":width,"correlation_before":initial,"correlation_after":achieved,"target_correlation":.294,"mono_fold_down_db":mono_loss,"scope":"Bounded existing stereo side energy; no delays or artificial ambience"}
    # Solo piano only: correct persistent speaker imbalance without narrowing
    # stereo, adding artificial width, changing timing, or boosting a dead channel.
    if dry_sleep_piano and name=="steinway_b" and os.environ.get("AURALUNA_SPEAKER_BALANCE","auto")=="auto":
        blocks=x[:len(x)//SR*SR].reshape(-1,SR,2)
        if len(blocks):
            powers=np.mean(blocks*blocks,axis=1,dtype=np.float64)
            active=powers.sum(axis=1)>max(float(np.max(powers.sum(axis=1)))*.01,1e-12)
            both=active & (np.min(powers,axis=1)>1e-12)
            if np.count_nonzero(both)>=3:
                ratios=10*np.log10(powers[both,0]/powers[both,1])
                imbalance=float(np.median(ratios))
                global_ratio=10*math.log10(max(float(np.sum(powers[both,0])),1e-20)/max(float(np.sum(powers[both,1])),1e-20))
                consistency=float(np.mean(np.sign(ratios)==np.sign(imbalance)))
                # Do not correct deliberate note-by-note stereo placement.
                # Attenuate only the louder channel, maximum 3 dB.
                correction=min(1.,max(0.,abs(global_ratio)-.05)) if consistency>=.65 and imbalance*global_ratio>0 else 0.
                channel=0 if global_ratio>0 else 1
                before=10*math.log10(max(float(np.mean(x[:,0]**2,dtype=np.float64)),1e-20)/max(float(np.mean(x[:,1]**2,dtype=np.float64)),1e-20))
                if correction>0:x[:,channel]*=10**(-correction/20)
                after=10*math.log10(max(float(np.mean(x[:,0]**2,dtype=np.float64)),1e-20)/max(float(np.mean(x[:,1]**2,dtype=np.float64)),1e-20))
                restoration["speaker_balance"]={"status":"corrected" if correction>0 else "unchanged","left_minus_right_before_db":before,"left_minus_right_after_db":after,"persistent_fraction":consistency,"attenuation_db":correction,"scope":"Stereo-preserving constant gain; not physical speaker calibration"}
            else:restoration["speaker_balance"]={"status":"insufficient_reliable_stereo_activity"}
    band=sosfilt(butter(2,[200,500],fs=SR,btype="bandpass",output="sos"),x,axis=0)
    fraction=float(np.mean(band*band,dtype=np.float64))/max(float(np.mean(x*x,dtype=np.float64)),1e-12)
    cut=0.
    if a.mood=="deep_sleep" and len(names)>1 and name not in ("cello","bassoon","singing_bowls"):
        cut=min(2.5,max(0.,10*math.log10(max(fraction,1e-12)/.42)))
        x=(x-(1-10**(-cut/20))*band).astype(np.float32)
    # Short boundary fades prevent discontinuities in rendered sections.
    fade=min(int(.025*SR),len(x)//2)
    if fade:
        w=(.5-.5*np.cos(np.linspace(0,np.pi,fade,dtype=np.float32)))[:,None]
        x[:fade]*=w;x[-fade:]*=w[::-1]
    # Filtering may introduce overshoot; guarantee headroom on the actual cleaned stem.
    cleaned_peak=float(np.max(np.abs(x)))
    post_gain=min(1.,10**(-6/20)/max(cleaned_peak,1e-12))
    if post_gain<1.:x=x*post_gain
    track_quality[name]={"raw_peak_dbfs":20*math.log10(max(raw_peak,1e-12)),"headroom_gain_db":20*math.log10(gain*post_gain),"input_rms_dbfs":10*math.log10(max(energy,1e-12)),"low_mid_fraction_estimate":fraction,"low_mid_cut_db":cut,"peak_dbfs":20*math.log10(max(float(np.max(np.abs(x))),1e-12)),"restoration":restoration,"scope":"Conservative stationary noise restoration, DC/rumble, tonal balance and boundaries"}
    return x
def soften_transients(x,name):
    # Linked, gently smoothed gain reduction only on excessive local peaks.
    # Preserve sample timbre; never synthesise missing acoustic material.
    if os.environ.get("AURALUNA_ACOUSTIC_ENHANCER","auto")!="auto" and a.mood not in ("luxury_spa","deep_sleep","meditation"):return x
    step=SR//100
    count=(len(x)+step-1)//step
    peaks=np.array([np.max(np.abs(x[i*step:min(len(x),(i+1)*step)])) for i in range(count)])
    active=peaks[peaks>1e-6]
    if len(active)<20:return x
    ref=float(np.percentile(active,90))
    threshold=max(1e-6,ref*1.25)
    depth=3.0 if name in ("felt_piano","grand_piano","steinway_b","harp","handpan","nylon_guitar","singing_bowls") else 2.0
    desired=np.clip(20*np.log10(np.maximum(peaks,1e-9)/threshold),0,depth)
    smooth=np.zeros_like(desired)
    for i,d in enumerate(desired):
        prev=smooth[i-1] if i else 0.
        smooth[i]=max(d,prev*.88)
    for i in range(len(smooth)-2,-1,-1):smooth[i]=max(smooth[i],smooth[i+1]*.55)
    for i in range(count):
        start=i*step;stop=min(len(x),start+step)
        end=smooth[min(i+1,count-1)]
        gain=10**(-np.linspace(smooth[i],end,stop-start,dtype=np.float32)/20)
        x[start:stop]*=gain[:,None]
    track_quality[name]["transient_control"]={"max_reduction_db":float(smooth.max()),"reference_peak_dbfs":20*math.log10(ref),"method":"linked local peak attenuation"}
    return x
for name,ns in parts.items():
    if name in ("bansuri","singing_bowls"):
        candidates=sorted((root/"instruments"/name).rglob("*.wav"))
        if not candidates:raise RuntimeError("No recorded samples for "+name)
        path=candidates[int(rng.integers(len(candidates)))]
        recording=stereo(load(str(path)))
        x=np.zeros((frames,2),np.float32)
        if name=="bansuri":
            # Recorded phrase, not a chromatic instrument. Keep original pitch.
            # Use a continuous excerpt when available. For shorter recordings,
            # alternate intact excerpts and gentle pauses rather than leaving a long empty tail.
            if len(recording)<SR:raise RuntimeError("Bansuri recording too short")
            cursor=0; phrases=0; previous_offset=None
            while cursor<frames:
                remaining=frames-cursor
                length=min(len(recording),remaining)
                if length<SR//2:break
                if len(recording)>remaining:
                    length=remaining
                elif len(recording)>SR*18:
                    length=min(length,int(SR*rng.uniform(12,24)))
                if style=="happy_bansuri":
                    length=min(length,int(SR*rng.uniform(3.5,7.5)))
                max_offset=len(recording)-length
                offset=int(rng.integers(0,max_offset+1))
                if previous_offset is not None and max_offset>SR*2 and abs(offset-previous_offset)<SR:
                    offset=(offset+max_offset//2)%(max_offset+1)
                segment=recording[offset:offset+length].copy()
                fade=min(SR//2,len(segment)//4)
                if fade:
                    envelope=(.5-.5*np.cos(np.linspace(0,np.pi,fade,dtype=np.float32)))[:,None]
                    segment[:fade]*=envelope
                    segment[-fade:]*=envelope[::-1]
                segment*=float(rng.uniform(.92,1.0))
                x[cursor:cursor+length]+=segment
                phrases+=1;previous_offset=offset
                cursor+=length+int(SR*(rng.uniform(.35,.85) if style=="happy_bansuri" else rng.uniform(1.0,2.8)))
            report[name]=phrases
        else:
            starts=[0]
            while starts[-1]+SR*22<frames:
                starts.append(starts[-1]+int(SR*rng.uniform(15,22)))
            for start in starts:
                segment=recording[:min(len(recording),frames-start)].copy()
                fade=min(SR,len(segment)//2)
                if fade:segment[-fade:]*=np.linspace(1,0,fade)[:,None]
                x[start:start+len(segment)]+=segment
            report[name]=len(starts)
        x=intro_envelope(place(balance(soften_transients(clean_track(x,name),name),levels[name])*10**(gains.get(name,0)/20),name),name)
        if os.environ.get("AURALUNA_STEMS")=="1":sf.write(out/("stem_"+name+".flac"),x,SR,subtype="PCM_24")
        mix+=x
        continue
    if not ns:raise RuntimeError("No playable notes for selected instrument: "+name)
    if name in ("clarinet","oboe","bassoon"):
        from woodwind_bank import render
        x=render(root,name,ns,frames,rng)
    elif name in ("steinway_b","concert_harp","orchestral_flute","cello_section"):
        from expansion_render import render
        controls=[c for inst in original.instruments if not inst.is_drum and inst.program==0 for c in inst.control_changes if c.number==64] if name=="steinway_b" and os.environ.get("AURALUNA_TRAINED_PERFORMANCE")=="1" else None
        x=render(os.environ["AURALUNA_EXPANSION"],{"steinway_b":"steinway_b","concert_harp":"concert_harp","orchestral_flute":"flute","cello_section":"cello"}[name],ns,frames,rng,pedal_controls=(controls or None) if dry_sleep_piano else controls,solo_sleep=dry_sleep_piano)
    elif name in ("nylon_guitar","upright_piano","steel_guitar"):
        if not os.environ.get("AURALUNA_ACOUSTIC_V2"):raise RuntimeError("Premium acoustic dataset required")
        from acoustic_v2_render import render
        x=render(os.environ["AURALUNA_ACOUSTIC_V2"],{"nylon_guitar":"meta_nylon_guitar","upright_piano":"meta_piano","steel_guitar":"meta_steel_guitar"}[name],ns,frames,rng,soft=a.mood!="study_focus")
    else:x=felt(ns) if name=="felt_piano" else acoustic(name,ns) if name in ("flute","cello") else font_render(name,ns)
    x=clean_track(x,name)
    polish=os.environ.get("AURALUNA_ACOUSTIC_ENHANCER","auto")=="auto"
    if polish:x=soften_transients(x,name)
    piano_trim=-6.0 if stable_sleep_piano and name=="steinway_b" else 0.0
    x=balance(x,levels[name])*10**((gains.get(name,0)+piano_trim)/20)
    track_quality[name]["audio_polish"]={"enabled":polish,"piano_trim_db":piano_trim,"scope":"Dry instrument only; bounded noise and transient reduction, no added echo"}
    x=intro_envelope(place(x,name),name)
    stem_peak=float(np.max(np.abs(x)))
    stem_gain=min(1.,10**(-6/20)/max(stem_peak,1e-12))
    if stem_gain<1.:x*=stem_gain
    track_quality[name]["mixed_stem_headroom_db"]=20*math.log10(stem_gain)
    track_quality[name]["mixed_stem_rms_dbfs"]=10*math.log10(max(float(np.mean(x*x,dtype=np.float64)),1e-12))
    track_quality[name]["mixed_stem_peak_dbfs"]=20*math.log10(max(float(np.max(np.abs(x))),1e-12))
    track_quality[name]["target_rms_dbfs"]=levels[name]+gains.get(name,0)+piano_trim
    if os.environ.get("AURALUNA_STEMS")=="1":sf.write(out/("stem_"+name+".flac"),x,SR,subtype="PCM_24")
    mix+=x
    report[name]=len(ns)
# Light synthetic room impulse, applied only as an effect to real samples.
sleep_room=("off" if stable_sleep_piano else os.environ.get("AURALUNA_SLEEP_REVERB","off")) if dry_sleep_piano else "default"
if dry_sleep_piano and sleep_room=="off":
    print("ACOUSTIC_RENDER: dry recorded Steinway; no artificial room",flush=True)
else:
    ir_t=np.arange(SR*(1 if dry_sleep_piano else 2))/SR
    room_rng=np.random.default_rng(20261127)
    ir=room_rng.normal(size=(len(ir_t),2))*np.exp(-ir_t/((.20 if sleep_room=="soft" else .32) if dry_sleep_piano else (.45 if a.mood=="deep_sleep" else .35)))[:,None]
    ir[:int(.018*SR)]=0
    ir=sosfilt(butter(2,4200,fs=SR,output="sos"),ir,axis=0)
    ir/=np.sqrt(np.sum(ir*ir,axis=0))
    wet=(.012 if sleep_room=="soft" else .022) if dry_sleep_piano else (.025 if a.mood=="deep_sleep" else .035 if a.mood=="luxury_spa" else .06)
    for c in range(2):mix[:,c]+=wet*fftconvolve(mix[:,c],ir[:,c].astype(np.float32),mode="full")[:frames]
    if dry_sleep_piano:print("ACOUSTIC_RENDER: optional short "+sleep_room+" room effect",flush=True)
mix=sosfilt(butter(2,25,fs=SR,btype="highpass",output="sos"),mix,axis=0).astype(np.float32)
mix=balance(mix,-30 if a.mood=="deep_sleep" else -28,4)
if a.nature!="none":
    path=next((root/"nature"/a.nature).rglob("*.wav"))
    x=stereo(load(str(path)))
    n=min(SR*3,len(x)//4)
    assert n>0
    w=np.linspace(0,1,n)[:,None]
    loop=np.concatenate([x[-n:]*(1-w)+x[:n]*w,x[n:-n]])
    mix+=balance(loop[np.arange(frames)%len(loop)],-39)
if not a.section:
    fade=min(SR*4,frames//4)
    mix[:fade]*=np.linspace(0,1,fade)[:,None]
    mix[-fade:]*=np.linspace(1,0,fade)[:,None]
ceiling=10**(-8/20)
threshold=.7*ceiling
absx=np.abs(mix)
mix=np.sign(mix)*np.where(absx>threshold,threshold+(ceiling-threshold)*np.tanh((absx-threshold)/(ceiling-threshold)),absx)
if not np.isfinite(mix).all():raise RuntimeError("Non-finite samples in ensemble")
sf.write(out/"ensemble.flac",mix,SR,subtype="PCM_24")
if not a.section:
    subprocess.run(["ffmpeg","-y","-loglevel","error","-i",str(out/"ensemble.flac"),"-b:a","320k",str(out/"ensemble.mp3")],check=True)
arr=pm.PrettyMIDI()
for name,ns in parts.items():
    if not ns:continue
    i=pm.Instrument({"felt_piano":0,"grand_piano":0,"harp":46,"cello":42,"flute":73,"handpan":114,"clarinet":71,"oboe":68,"bassoon":70,"nylon_guitar":24,"upright_piano":0,"steel_guitar":25,"steinway_b":0,"concert_harp":46,"orchestral_flute":73,"cello_section":42}[name],name=name);i.notes=ns
    if name=="steinway_b" and os.environ.get("AURALUNA_TRAINED_PERFORMANCE")=="1":
        i.control_changes=[pm.ControlChange(64,int(c.value),float(c.time)) for inst in original.instruments if not inst.is_drum and inst.program==0 for c in inst.control_changes if c.number==64 and 0<=c.time<=a.seconds]
        i.control_changes.sort(key=lambda c:c.time)
    arr.instruments.append(i)
arr.write(str(out/"ensemble.mid"))
licences=[]
for p in (root/"licenses").glob("*.json"):
    d=json.loads(p.read_text())
    if p.stem in report or d.get("category","").removeprefix("instruments/") in report or (a.nature!="none" and d.get("category")=="nature/"+a.nature):licences.append(d)
(out/"licences.json").write_text(json.dumps(licences,indent=2))
(out/"report.json").write_text(json.dumps({"source":str(src),"seconds":a.seconds,"notes":report,"track_quality":track_quality,"opening":{"enabled":intro_enabled,"lead":lead if intro_enabled else None,"delays":intro_delays},"nature":a.nature,"rms_dbfs":20*np.log10(max(1e-12,float(np.sqrt(np.mean(mix*mix))))),"peak_dbfs":20*np.log10(max(1e-12,float(np.max(np.abs(mix))))),"tuning":"VSCO sustained samples assumed +12 semitones from prior audit; verify current library","licence_note":"Source records only; review attribution and model output rights."},indent=2))
print("ENSEMBLE READY:",out/("ensemble.flac" if a.section else "ensemble.mp3"))
print((out/"report.json").read_text())
