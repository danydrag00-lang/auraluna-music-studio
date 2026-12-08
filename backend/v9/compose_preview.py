"""First end-to-end V9 smoke test: original Aria MIDI, acoustic piano, optional rain."""
# The same downloaded script also runs as a private, job-local inference service.
# This branch must precede audio imports: the Aria virtualenv is separate.
import sys
if len(sys.argv)>1 and sys.argv[1]=="--serve-aria":
    import json, socket, time, traceback
    from argparse import Namespace
    from functools import lru_cache
    from pathlib import Path
    from aria import run as aria_run
    socket_path,checkpoint=sys.argv[2:4]
    original_loader=aria_run._load_inference_model_torch
    @lru_cache(maxsize=1)
    def cached_loader(checkpoint_path,config_name,strict=True):
        started=time.monotonic()
        model=original_loader(checkpoint_path,config_name,strict)
        print(f"PERF Aria model loaded: {time.monotonic()-started:.1f}s",flush=True)
        return model
    aria_run._load_inference_model_torch=cached_loader
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        listener.bind(socket_path)
        listener.listen(1)
        print("Aria inference service ready",flush=True)
        while True:
            conn,_=listener.accept()
            with conn,conn.makefile("rwb") as stream:
                try:
                    request=json.loads(stream.readline(65536))
                    output=Path(request["output"])
                    aria_run.generate(Namespace(
                        variations=1,prompt_duration=15,backend="torch_cuda",
                        length=2048,checkpoint_path=checkpoint,
                        prompt_midi_path=request["seed"],save_dir=str(output),
                        temp=float(request.get("temperature",.98)),min_p=.035,top_p=None,end=False,compile=False))
                    response={"ok":True}
                except Exception as exc:
                    traceback.print_exc()
                    response={"ok":False,"error":str(exc)}
                    cached_loader.cache_clear()
                    import torch
                    torch.cuda.empty_cache()
                try:
                    stream.write((json.dumps(response)+"\n").encode())
                    stream.flush()
                except OSError:
                    pass
    raise SystemExit(0)

import argparse, json, os, subprocess, uuid, hashlib, time, socket, math
from pathlib import Path
import numpy as np
import pretty_midi
import soundfile as sf
from scipy.signal import butter,sosfilt

p=argparse.ArgumentParser()
p.add_argument("--mood",choices=["deep_sleep","luxury_spa","meditation","peaceful_piano","study_focus"],default="luxury_spa")
p.add_argument("--seconds",type=int,default=30)
p.add_argument("--engine",choices=["aria","fast","studio"],default="aria")
p.add_argument("--midi-only",action="store_true",help="Skip unused preview rendering during production")
p.add_argument("--rain",action="store_true")
a=p.parse_args()
bpm=os.environ.get('AURALUNA_BPM')
if bpm is not None:
    bpm=int(bpm)
    if not 30<=bpm<=140 or a.engine not in ('fast','studio'):p.error('Custom BPM requires Fast or Studio and 30–140 BPM')
if not 15<=a.seconds<=(120 if a.engine in ("fast","studio") else 60):p.error("Unsupported composition section duration")
root=Path(os.environ.get("AURALUNA_ROOT","/kaggle/working/Auraluna-V9"))
out=root/"productions"/uuid.uuid4().hex[:12]
out.mkdir(parents=True)
rng=np.random.default_rng(int(os.environ["AURALUNA_PERFORMANCE_SEED"]) if "AURALUNA_PERFORMANCE_SEED" in os.environ else None)
sr=48000
if a.engine=="studio":
    # Original rule-based composer: long phrases, seventh/add9 harmony,
    # close-position voice leading, sparse melody, and section-level development.
    key=int(os.environ.get("AURALUNA_TONIC","50"))
    section=int(os.environ.get("AURALUNA_SECTION","0"))
    sections=max(1,int(os.environ.get("AURALUNA_SECTIONS","1")))
    thematic=os.environ.get("AURALUNA_COMPOSITION","independent")=="thematic"
    theme=np.random.default_rng(int(os.environ.get("AURALUNA_MOTIF_SEED","1")))
    ai_score=json.loads(os.environ["AURALUNA_AI_SCORE"]) if "AURALUNA_AI_SCORE" in os.environ else None
    minor=ai_score["mode"]=="minor" if ai_score else a.mood=="deep_sleep"
    scale=[0,2,3,5,7,8,10] if minor else [0,2,4,5,7,9,11]
    progressions=[(0,5,3,0,2,3,4,0),(0,2,5,3,0,5,4,0),(0,3,5,2,3,1,4,0),(0,5,0,3,2,5,4,0),(0,2,3,5,3,1,4,0),(0,4,5,2,0,3,1,0),(0,1,5,3,2,5,4,0),(0,3,1,5,2,0,4,0),(0,5,2,4,3,0,1,0),(0,2,0,4,5,3,4,0),(0,3,0,5,1,2,4,0),(0,4,2,5,0,1,3,0)]
    progression=progressions[int(theme.integers(len(progressions)))]
    motif=theme.integers(0,7,size=int(theme.integers(5,10)))
    if ai_score:
        progression=ai_score["progression"]
        motif=ai_score["motif"]
    revision=min(2,max(0,int(os.environ.get("AURALUNA_QUALITY_REVISION","0"))))
    feedback=set(json.loads(os.environ.get("AURALUNA_PRODUCER_CONCERNS","[]")))
    style=os.environ.get("AURALUNA_FLUTE_STYLE",a.mood)
    # Peaceful piano is lyrical rather than the ultra-sparse sleep score.
    sleep=a.mood=="deep_sleep" and style!="peaceful_piano"
    phrase_style=int(theme.integers(0,4))
    melody_center=int(theme.choice([65,69,72,76]))
    beat=float(theme.uniform(.83,.94) if a.mood=="study_focus" else theme.uniform(1.55,1.95) if minor else theme.uniform(1.13,1.55))
    if bpm is not None:beat=60/bpm
    bars=max(1,math.ceil(a.seconds/(beat*4))) if bpm is not None else max(2,round(a.seconds/(beat*4)))
    weights=np.array([1+.012*math.sin(i*.7)+float(rng.uniform(-.01,.01)) if a.mood=="study_focus" else 1+.045*math.sin(i*.7)+float(rng.uniform(-.025,.025)) for i in range(bars)])
    edges=np.concatenate(([0.],np.cumsum(weights/weights.sum()*a.seconds))) if bpm is None else np.minimum(a.seconds,np.arange(bars+1)*beat*4)
    edges[-1]=a.seconds
    midi=pretty_midi.PrettyMIDI(initial_tempo=bpm or 120)
    track=pretty_midi.Instrument(0)
    track.name="Studio Premium harmonic score"
    previous=[key+12,key+16,key+19];last=key+19
    def note(p,t,d,v):
        t=max(0.,float(t));end=min(float(a.seconds),t+float(d))
        if end>t:track.notes.append(pretty_midi.Note(int(np.clip(v,28,65)),int(p),t,end))
    def pc(d):return (key+scale[d%7])%12
    if sleep:
        # Original legato two-hand score. Quietness is achieved by touch and
        # mastering, not by removing the accompaniment.
        track.name="Deep Sleep Flowing Piano"
        last=key+19
        inner_last=key+7
        for i in range(bars):
            t=float(edges[i]);length=float(edges[i+1]-t)
            if length<.08:continue
            degree=int(progression[(i//2+(section//2 if thematic else 0))%len(progression)])
            if i==0 and section==0 or i==bars-1 and section==sections-1:degree=0
            phase=i%4
            arc=math.sin(math.pi*(phase+.5)/4)
            chord=[degree,degree+2,degree+4]
            bass=min((p for p in range(46,60) if p%12==pc(degree)),key=lambda p:abs(p-51))
            # Soft left-hand broken chord, with sustained notes underneath melody.
            note(bass,t+length*.04,length*.84,28+2*arc)
            for j,d in enumerate([degree+4,degree+2]):
                inner=min((p for p in range(53,65) if p%12==pc(d)),key=lambda p:abs(p-inner_last)+.3*abs(p-59))
                inner_last=inner
                slot=(.26,.62)[j]
                note(inner,t+length*slot,length*((.85 if j==0 else .60) if "insufficient overlapping voices" in feedback else (.69 if j==0 else .45)),28+1.5*arc)
            # Four-bar question and answer: melody overlaps soft accompaniment.
            slots=(.12,.50,.78) if phase==1 and not revision else (.12,.58) if phase!=3 else (.14,)
            for j,slot in enumerate(slots):
                motion=int(motif[(i*2+j)%len(motif)])
                target=degree if phase==3 or (i==bars-1 and section==sections-1) else min(chord,key=lambda d:min((d-motion)%7,(motion-d)%7))
                candidates=[p for p in range(62,77) if p%12==pc(target)]
                pitch=min(candidates,key=lambda p:abs(p-last)+.25*abs(p-67)+(1.5 if p==last and j else 0))
                last=pitch
                following=slots[j+1] if j+1<len(slots) else 1.04
                duration=length*max(.12,following-slot+(.12 if "insufficient musical continuity" in feedback else .025))
                note(pitch,t+length*slot,duration,35+3*arc+rng.uniform(-1,1))
        midi.instruments.append(track)
        midi.write(str(out/"arrangement.mid"))
        print("DEEP SLEEP FLOWING MIDI READY:",out/"arrangement.mid",flush=True)
        raise SystemExit(0)
    if a.mood=="luxury_spa" or style=="peaceful_piano":
        # Signature spa score: a lyrical foreground, broken-chord support,
        # four-bar question/answer phrasing and deliberate breathing space.
        # Honour AI harmony, motif, mode and explicit tempo.
        track.name="Luxury Spa Signature"
        previous=[key+12,key+16,key+19]
        last=key+19
        import itertools
        for i in range(bars):
            t=float(edges[i]);length=float(edges[i+1]-t)
            if length<=.04:continue
            degree=int(progression[(i+(section//2 if thematic else 0))%len(progression)])
            if i==0 and section==0:degree=0
            if i==bars-1 and section==sections-1:degree=0
            chord=[degree,degree+2,degree+4,degree+8]
            phase=i%4
            arc=math.sin(math.pi*(phase+.5)/4)
            soft=2*arc
            # Middle register root, not an emphatic low octave.
            bass=min((p for p in range(48,61) if p%12==pc(degree)),key=lambda p:abs(p-53))
            options=[[p for p in range(53,73) if p%12==pc(d)] for d in chord[1:]]
            voicings=[sorted(v) for v in itertools.product(*options) if len(set(v))==3 and max(v)-min(v)<=16]
            voices=min(voicings,key=lambda v:sum(abs(x-y) for x,y in zip(v,previous))) if voicings else sorted(o[0] for o in options)
            previous=voices
            # Begin with the melody; support arrives after it has spoken.
            first_bar=i==0 and section==0
            slots=(.04,.37,.65) if phase in (0,1) else (.08,.46) if phase==2 else (.10,)
            if style=="peaceful_piano":slots=(.10,.55) if phase!=3 else (.12,)
            elif style=="moonlit_flute":slots=(.12,) if phase==3 else (.12,.57)
            elif style in ("happy_bansuri","morning_flute"):slots=(.05,.30,.55,.77) if phase!=3 else (.10,.58)
            elif style=="garden_flute":slots=(.10,.48) if phase!=3 else (.12,)
            if ai_score:slots=slots[:max(1,min(3,ai_score["density"]))]
            if revision:slots=slots[:2]
            for j,slot in enumerate(slots):
                motion=int(motif[(phase*2+j+(section//2 if thematic else 0))%len(motif)])
                target=min(chord[:3],key=lambda d:min((d-motion)%7,(motion-d)%7))
                if phase==3 or (i==bars-1 and section==sections-1):target=degree
                candidates=[p for p in range(62,80) if p%12==pc(target)]
                pitch=min(candidates,key=lambda p:abs(p-last)+.25*abs(p-70)+float(rng.uniform(0,.5)))
                last=pitch
                next_slot=slots[j+1] if j+1<len(slots) else .91
                duration=length*max(.09,min(.62,next_slot-slot-.055))
                if i==bars-1 and j==len(slots)-1:duration=length*(1-slot)
                lead_velocity={"peaceful_piano":37,"moonlit_flute":36,"happy_bansuri":47,"morning_flute":44,"garden_flute":40}.get(style,43)
                note(pitch,t+length*slot,duration,lead_velocity+soft+rng.uniform(-1.5,1.5))
            note(bass,t+length*(.48 if first_bar else .12),length*(.38 if first_bar else .70),30+soft)
            for j,pitch in enumerate(voices[:2] if phase==3 or revision else voices):
                offset=(.56 if first_bar else .23)+j*.13
                if offset<.88:note(pitch,t+length*offset,length*min(.45,.94-offset),31+soft+rng.uniform(-1,1))
        midi.instruments.append(track)
        midi.write(str(out/"arrangement.mid"))
        print("LUXURY SPA SIGNATURE MIDI READY:",out/"arrangement.mid",flush=True)
        raise SystemExit(0)
    for i in range(bars):
        t=float(edges[i]);length=float(edges[i+1]-t)
        arc=math.sin(math.pi*(section+(i+.5)/bars)/sections)
        degree=progression[(i+(section//2 if thematic else 0))%8]
        if i==0 or i==bars-1:degree=0
        elif i==bars-2 and bars>3:degree=4
        chord=[degree,degree+2,degree+4,degree+(6 if i%4 in (1,2) else 8)]
        if sleep:chord=[degree,degree+2,degree+4,degree+8 if not revision else degree+4]
        bass=next(p for p in range(38,50) if p%12==pc(degree))
        note(bass,t,length*(.68 if sleep else .93),34+3*arc+rng.uniform(-2,2) if sleep else 38+4*arc+rng.uniform(-2,2))
        # Search inversions for minimum total motion across three inner voices.
        import itertools
        options=[[p for p in range(50,73) if p%12==pc(d)] for d in chord[1:]]
        voicings=[sorted(v) for v in itertools.product(*options) if len(set(v))==3 and max(v)-min(v)<=19]
        voices=min(voicings,key=lambda v:sum(abs(x-y) for x,y in zip(v,previous))+.3*abs(sum(v)-sum(previous))) if voicings else sorted(o[0] for o in options)
        previous=voices
        ordered=voices if phrase_style!=2 else voices[::-1]
        spacing=(.10,.18,.055,.14)[phrase_style]
        if sleep:ordered=ordered[:2] if revision or i%4==3 else ordered
        for j,pitch in enumerate(ordered):
            offset=length*(.08+j*spacing)
            note(pitch,t+offset,length*((.48-j*.04) if sleep else (.70-j*.06)),(32+3*arc if sleep else 35+5*arc)+rng.uniform(-3,3))
        # Quiet answering notes: fifth or ninth, never an unrelated pitch.
        if not sleep and not minor and i%4 in (1,2) and rng.random()<.65:
            pc_answer=pc(degree+(4 if i%2 else 8))
            answer=min((p for p in range(52,73) if p%12==pc_answer),key=lambda p:abs(p-voices[-1]))
            note(answer,t+length*.68,length*.26,34+3*arc)
        # Answer a melodic question in the second half of each four-bar phrase.
        density=int(rng.integers(1,3) if minor or a.mood=="study_focus" else rng.integers(2,5))
        if ai_score:density=ai_score["density"]
        if sleep:density=min(density,1 if revision else 2)
        if i%4==3:density=1
        if i==bars-1:density=1
        patterns=((.20,.43,.65,.82),(.12,.32,.58,.80),(.28,.48,.67,.85),(.16,.38,.60,.76))
        for j,slot in enumerate(patterns[phrase_style][:density]):
            if j and rng.random()<(0.35 if minor else .15):continue
            motion=int(motif[(i+j)%len(motif)])
            target=(motion if ai_score else chord[motion%len(chord)]) if i%4!=3 else degree
            if sleep:target=min(chord[:3],key=lambda d:min((d-motion)%7,(motion-d)%7))
            # Diatonic passing tones resolve on the following chord tone.
            if not minor and j==1 and density>=3 and i%4!=3 and rng.random()<.5:target=(target+1)%7
            if i==bars-1:target=0
            candidates=[p for p in range(60,85) if p%12==pc(target)]
            center=melody_center+round(3*math.sin(i*.48))
            pitch=min(candidates,key=lambda p:abs(p-last)+.45*abs(p-center)+float(rng.uniform(0,3)))
            last=pitch
            note(pitch,t+length*slot,length*((.22 if density>1 else .42) if sleep else (.27 if density>1 else .65)),(39+4*arc if sleep else 45+6*arc)+rng.uniform(-3,3))
    midi.instruments.append(track)
    midi.write(str(out/"arrangement.mid"))
    print("STUDIO PREMIUM MIDI READY:",out/"arrangement.mid",flush=True)
    raise SystemExit(0)
if a.engine=="fast":
    # Section-aware composition: recurring motifs, gentle breathing space, stable tonal centre.
    key=int(os.environ.get("AURALUNA_TONIC","50"))
    section=int(os.environ.get("AURALUNA_SECTION","0"))
    sections=max(1,int(os.environ.get("AURALUNA_SECTIONS","1")))
    shared=int(os.environ.get("AURALUNA_MOTIF_SEED","0")) or int(rng.integers(1,2**31))
    thematic=os.environ.get("AURALUNA_COMPOSITION","independent")=="thematic"
    theme=np.random.default_rng(shared)
    scale=[0,2,3,5,7,8,10] if a.mood=="deep_sleep" else [0,2,4,5,7,9,11]
    progressions=[[0,5,3,0],[0,3,1,0],[0,2,3,5],[0,3,4,0],[5,3,0,2],[0,4,5,3],[0,2,5,4],[0,1,3,0],[3,0,2,5],[0,5,1,4],[0,3,5,2],[0,4,2,3]]
    roots=progressions[(int(theme.integers(len(progressions)))+(section//2 if thematic else 0))%len(progressions)]
    beat=float(theme.uniform(.83,.94) if a.mood=="study_focus" else theme.uniform(1.05,1.28) if a.mood=="luxury_spa" else theme.uniform(1.35,1.75))
    if bpm is not None:beat=60/bpm
    motif=theme.integers(0,3,size=int(theme.integers(5,10)))
    phrase_style=int(theme.integers(0,4))
    midi=pretty_midi.PrettyMIDI(initial_tempo=bpm or 120)
    track=pretty_midi.Instrument(0)
    previous=key+12
    def note(p,t,d,v):
        t=max(0,t);end=min(a.seconds,t+d)
        if end>t:track.notes.append(pretty_midi.Note(int(np.clip(v,25,68)),int(p),float(t),float(end)))
    t=0.;i=0
    while t<a.seconds:
        breath=1+.012*math.sin(i*.72)+float(rng.uniform(-.01,.01)) if a.mood=="study_focus" else 1+.055*math.sin(i*.72)+float(rng.uniform(-.025,.025))
        b=beat*breath;phrase=b*4
        degree=roots[i%len(roots)]
        if i==0 or t+phrase>=a.seconds:degree=0
        degrees=[(degree+j)%7 for j in (0,2,4)]
        pitches=[key+scale[d] for d in degrees]
        root=pitches[0]
        contour=math.sin(math.pi*min(1,(section+t/a.seconds)/sections))
        swell=3*contour+2*math.sin(i*.55)
        note(root-12,t,phrase*.90,39+swell+rng.uniform(-3,3))
        for j,pitch in enumerate(pitches):
            note(pitch,t+b*(.15+j*(.48 if i%4<2 else .18)),phrase*(.65-.06*j),37+swell+rng.uniform(-4,4))
        slots=([.45,1.35,2.30,3.15],[.65,1.8,2.95],[.30,1.25,2.65],[.80,1.55,2.30,3.05])[phrase_style] if i%4!=3 else [.85,2.4]
        if a.mood in ("deep_sleep","study_focus"):slots=slots[:2]
        for j,slot in enumerate(slots):
            if j and rng.random()<( .36 if a.mood=="deep_sleep" else .19):continue
            d=degrees[int(motif[(j+i)%len(motif)])] if rng.random()<(.88 if thematic else .65) else int(rng.choice(degrees))
            candidates=[key+scale[d]+o for o in (0,12,24) if 60<=key+scale[d]+o<=84]
            pitch=min(candidates,key=lambda n:abs(n-previous)+float(rng.uniform(0,3)))
            previous=pitch
            note(pitch,t+b*slot+float(rng.uniform(-.035,.035)),b*float(rng.uniform(.75,1.25)),48+swell+rng.uniform(-5,5))
        t+=phrase;i+=1
    midi.instruments.append(track)
    midi.write(str(out/"arrangement.mid"))
    print("FAST MIDI READY:",out/"arrangement.mid",flush=True)
    raise SystemExit(0)
# Compose a genuinely new harmonic and melodic prompt for every section.
# Do not transpose the same twelve-note phrase.
key=int(rng.choice([45,47,48,50,52,53,55,57]))
mode=int(rng.integers(0,3))
scale=([0,2,4,5,7,9,11],[0,2,3,5,7,9,10],[0,2,4,5,7,9,10])[mode]
progressions=[(0,3,5,0),(0,5,1,4),(0,2,3,0),(5,3,0,4),(0,1,5,3),(0,4,2,5),(3,0,5,4),(0,5,3,2)]
roots=progressions[int(rng.integers(len(progressions)))]
speed={"deep_sleep":1.3,"luxury_spa":1.0,"meditation":1.2,"peaceful_piano":1.1,"study_focus":.95}[a.mood]
seed=pretty_midi.PrettyMIDI()
track=pretty_midi.Instrument(0)
previous=key+19
edges=np.concatenate(([0.],np.cumsum(rng.uniform(3.0,4.4,4))))
edges*=14.6/edges[-1]
def add_prompt(p,t,d,v):
    end=min(14.95,t+d)
    if end>t:track.notes.append(pretty_midi.Note(int(np.clip(v,32,65)),int(p),float(t),float(end)))
for i,degree in enumerate(roots):
    t=float(edges[i]);length=float(edges[i+1]-t)
    chord=[(degree+j)%7 for j in (0,2,4,6)]
    root_pc=(key+scale[degree])%12
    bass=min((p for p in range(39,59) if p%12==root_pc),key=lambda p:abs(p-(key-5)))
    add_prompt(bass,t,length*.90,rng.integers(39,48))
    for j,d in enumerate(rng.permutation(chord[1:])[:int(rng.integers(2,4))]):
        pc=(key+scale[int(d)])%12
        p=min((p for p in range(50,69) if p%12==pc),key=lambda p:abs(p-(key+8)))
        add_prompt(p,t+length*(.08+j*.20),length*(.72-j*.12),rng.integers(36,47))
    slots=np.array([.18,.36,.56,.77,.88]); n=int(rng.integers(2,5)) if a.mood!="deep_sleep" else int(rng.integers(1,3))
    for slot in sorted(rng.choice(slots,size=n,replace=False)+rng.uniform(-.035,.035,n)):
        d=int(rng.choice(chord if rng.random()<.8 else range(7)))
        pc=(key+scale[d])%12
        options=[p for p in range(60,82) if p%12==pc]
        previous=min(options,key=lambda p:abs(p-previous)+rng.uniform(0,6))
        add_prompt(previous,t+length*slot,length*rng.uniform(.18,.42),rng.integers(44,61))
seed.instruments.append(track)
seed.write(str(out/"seed.mid"))
started=time.monotonic()
service=os.environ.get("AURALUNA_ARIA_SOCKET")
if service:
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        deadline=time.monotonic()+90
        while True:
            try:
                conn.connect(service)
                break
            except (FileNotFoundError,ConnectionRefusedError):
                if time.monotonic()>=deadline:raise RuntimeError("Aria service did not start; inspect aria-service.log")
                time.sleep(.5)
        conn.settimeout(1800)
        with conn.makefile("rwb") as stream:
            stream.write((json.dumps({"seed":str(out/"seed.mid"),"output":str(out),"temperature":.82 if a.mood=="deep_sleep" else .92})+"\n").encode())
            stream.flush()
            reply=json.loads(stream.readline(65536))
            if not reply.get("ok"):raise RuntimeError("Aria service: "+reply.get("error","unknown error"))
else:
    with (out/"aria.log").open("w") as log:
        subprocess.run(["/tmp/aria-env/bin/aria","generate","--backend","torch_cuda","--checkpoint_path",str(root/"models/model.safetensors"),"--prompt_midi_path",str(out/"seed.mid"),"--prompt_duration","15","--variations","1","--temp","0.98","--min_p","0.035","--length","2048","--save_dir",str(out)],stdout=log,stderr=subprocess.STDOUT,check=True)
print(f"Aria generation: {time.monotonic()-started:.1f}s",flush=True)
files=sorted(out.glob("res*.mid"))
if not files: raise RuntimeError("Aria produced no MIDI; inspect "+str(out/"aria.log"))
generated=pretty_midi.PrettyMIDI(str(files[0]))
midi=pretty_midi.PrettyMIDI()
piano=pretty_midi.Instrument(0)
for inst in generated.instruments:
    if inst.is_drum: continue
    for cc in inst.control_changes:
        if cc.number==64 and cc.time*speed<a.seconds:
            piano.control_changes.append(pretty_midi.ControlChange(64,cc.value,cc.time*speed))
    for n in inst.notes:
        start=n.start*speed
        end=min(n.end*speed,a.seconds)
        if start<end:
            piano.notes.append(pretty_midi.Note(max(16,min(65 if a.mood=="deep_sleep" else 80,round(n.velocity*(.65 if a.mood=="deep_sleep" else .8)))),n.pitch,start,end))
if len(piano.notes)<8 or max(n.end for n in piano.notes)<a.seconds*.8:
    raise RuntimeError("Generated phrase too short; retry with a new seed")
midi.instruments.append(piano)
midi.write(str(out/"arrangement.mid"))
if a.midi_only:
    print("MIDI READY:",out/"arrangement.mid",flush=True)
    raise SystemExit(0)
font=next(iter(sorted((root/"instruments/grand_piano").rglob("*.sf2"))))
with (out/"render.log").open("w") as log:
    subprocess.run(["fluidsynth","-ni","-g","0.8","-r",str(sr),"-F",str(out/"raw.wav"),str(font),str(out/"arrangement.mid")],stdout=log,stderr=subprocess.STDOUT,check=True)
audio,rate=sf.read(out/"raw.wav",dtype="float32",always_2d=True)
assert rate==sr
frames=sr*a.seconds
audio=np.pad(audio[:frames],((0,max(0,frames-len(audio))),(0,0)))
audio=sosfilt(butter(2,25,fs=sr,btype="highpass",output="sos"),audio,axis=0).astype(np.float32)
def balance(x,db):
    rms=float(np.sqrt(np.mean(x*x)))
    if not np.isfinite(rms) or rms<1e-7: raise RuntimeError("Silent or invalid track")
    return x*min(10**(db/20)/rms,8)
audio=balance(audio,-30 if a.mood=="deep_sleep" else -28)
if a.rain:
    rain=next(iter(sorted((root/"nature/rain").rglob("*.wav"))))
    x,rate=sf.read(rain,dtype="float32",always_2d=True)
    if rate!=sr: raise RuntimeError("Unexpected rain sample rate")
    if x.shape[1]==1: x=np.repeat(x,2,axis=1)
    x=x[:,:2]
    n=min(sr*3,len(x)//4)
    if n<1: raise RuntimeError("Empty rain recording")
    w=np.linspace(0,1,n,dtype=np.float32)[:,None]
    loop=np.concatenate([x[-n:]*(1-w)+x[:n]*w,x[n:-n]])
    audio+=balance(loop[np.arange(frames)%len(loop)],-39)
fade=min(sr*3,frames//4)
audio[:fade]*=np.linspace(0,1,fade)[:,None]
audio[-fade:]*=np.linspace(1,0,fade)[:,None]
peak=float(np.max(np.abs(audio)))
if not np.isfinite(peak) or peak<1e-6: raise RuntimeError("Invalid final audio")
audio*=min(1,10**(-8/20)/peak)
sf.write(out/"preview.flac",audio,sr,subtype="PCM_24")
subprocess.run(["ffmpeg","-y","-loglevel","error","-i",str(out/"preview.flac"),"-b:a","320k",str(out/"preview.mp3")],check=True)
records=[]
for f in (root/"licenses").glob("*.json"):
    record=json.loads(f.read_text())
    if f.stem=="grand_piano" or (a.rain and record.get("category")=="nature/rain"): records.append(record)
(out/"licences.json").write_text(json.dumps(records,indent=2))
(out/"generation.json").write_text(json.dumps({"mood":a.mood,"seconds":a.seconds,"sample_rate":sr,"notes":len(piano.notes),"midi_sha256":hashlib.sha256(files[0].read_bytes()).hexdigest(),"instruments":["grand_piano"],"rain":a.rain,"licence_note":"Source records only; model output rights and attribution require review."},indent=2))
(out/"raw.wav").unlink()
print("PREVIEW READY:",out/"preview.mp3")
