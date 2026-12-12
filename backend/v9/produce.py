"""V9 production controller. Run beside compose_preview.py and arrange.py.
Checkpoints are local; copy the job directory to durable storage before session loss.
"""
import argparse, json, math, os, subprocess, sys, tempfile, uuid, hashlib, time
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

def encoded_peak_padding(current_db,measured_dbtp,ceiling_dbtp):
    """Increase post-limiter headroom only when the decoded export overshoots."""
    if not all(math.isfinite(v) for v in (current_db,measured_dbtp,ceiling_dbtp)):
        raise ValueError("Non-finite true-peak measurement")
    if measured_dbtp<=ceiling_dbtp:return current_db
    return current_db+(measured_dbtp-ceiling_dbtp)+.5

def master_filter_tail(gain_db,pre_peak_db,padding_db):
    """Keep codec safety attenuation after oversampled limiting/resampling."""
    return (f"volume={gain_db:.6f}dB,aresample=192000,"
            f"alimiter=limit={10**(pre_peak_db/20):.8f}:attack=5:release=180:level=false:latency=true,"
            f"aresample=48000,volume={-padding_db:.6f}dB")

def opening_peak_events(peaks, opening_windows=None):
    """Find material level outliers and excessive opening attacks in 1s windows."""
    import statistics
    events=[]
    for i,peak in enumerate(peaks):
        if opening_windows is not None and i>=opening_windows:break
        neighbors=[p for j,p in enumerate(peaks[max(0,i-5):i+6],start=max(0,i-5))
                   if j!=i and p>-45.]
        # A firm attack in the first fifteen seconds should remain well below
        # the whole-track delivery ceiling. Later notes may develop gently.
        ceiling=-8. if i<15 else -5.
        if len(neighbors)>=3:
            ceiling=min(ceiling,max(-18.,statistics.median(neighbors)+5.))
        if peak>ceiling+.5:
            events.append({"seconds":i,"peak_dbfs":round(peak,2),
                           "ceiling_dbfs":round(ceiling,2),
                           "attenuation_db":round(min(12.,peak-ceiling+.6),2)})
    return events

def opening_peak_filter(envelopes):
    """Smooth, linked local attenuation before the encoder; never boost a note."""
    if not envelopes:return ""
    terms=[]
    for t,cut in sorted(envelopes.items()):
        # Start the correction before the detected window and release slowly.
        terms.append(f"{cut:.3f}*max(0,min(1,min((t-{t-.3:.3f})/.3,({t+2.5:.3f}-t)/1.5)))")
    return "volume='pow(10,-min(18,"+"+".join(terms)+")/20)':eval=frame"

SR=48000
ROOT=Path(os.environ.get("AURALUNA_ROOT","/kaggle/working/Auraluna-V9"))
HERE=Path(__file__).resolve().parent
PRESETS={
 "yoga_zen":("meditation","handpan,singing_bowls","forest"),
 "happy_bansuri":("luxury_spa","bansuri","none"),
 "morning_flute":("luxury_spa","flute","none"),
 "garden_flute":("luxury_spa","flute","forest"),
 "moonlit_flute":("luxury_spa","flute","river"),
 "indian_meditation":("meditation","bansuri,singing_bowls","river"),
 "luxury_spa":("luxury_spa","felt_piano,flute,cello,harp","river"),
 "deep_sleep":("deep_sleep","felt_piano,cello","rain"),
 "meditation":("meditation","flute,harp","ocean"),
 "study_focus":("study_focus","felt_piano,harp","none"),
 "emotional_relaxation":("meditation","felt_piano,cello","ocean"),
 "peaceful_piano":("deep_sleep","felt_piano","none"),
 "rain_sleep":(None,None,"rain"),
 "ocean_sleep":(None,None,"ocean"),
 "forest_relaxation":(None,None,"forest"),
 "river_relaxation":(None,None,"river"),
}
# Original engineering defaults, not measured competitor audio statistics.
STYLE_PROFILES={"yoga_zen":[58,-23,-6,8,14],"happy_bansuri":[82,-20,-3,3,8],"morning_flute":[72,-21,-4,5,10],"garden_flute":[62,-22,-5,7,12],"moonlit_flute":[50,-25,-7,9,16],"indian_meditation":[48,-24,-7,10,16],"luxury_spa":[60,-21,-5,8,12],"deep_sleep":[50,-26,-8,10,18],"meditation":[54,-24,-7,9,15],"study_focus":[72,-23,-6,6,10],"emotional_relaxation":[62,-22,-5,7,14],"peaceful_piano":[55,-24,-7,8,14],"rain_sleep":[None,-27,-9,12,18],"ocean_sleep":[None,-27,-9,12,18],"forest_relaxation":[None,-24,-7,8,12],"river_relaxation":[None,-24,-7,8,12]}
p=argparse.ArgumentParser()
p.add_argument("--preset",choices=PRESETS,default="luxury_spa")
p.add_argument("--tuning",choices=["standard","a432","c528"],default="standard")
p.add_argument("--composition",choices=["independent","thematic"],default="independent")
p.add_argument("--engine",choices=["aria","fast","studio","trained"],default="aria")
p.add_argument("--seconds",type=int,default=120)
p.add_argument("--job",default=None)
p.add_argument("--seed",default="")
p.add_argument("--seed-variation",type=int,default=1)
p.add_argument("--max-sections",type=int,default=2)
p.add_argument("--aac-mode",choices=["premium","vbr","balanced"],default="premium")
p.add_argument("--mastering",choices=["original","sleep","spa","youtube"],default="original")
p.add_argument("--format",choices=["mp3","m4a","flac","wav"],default="mp3")
p.add_argument("--variations",type=int,choices=[1,2,3],default=1)
p.add_argument("--gains",default="{}")
p.add_argument("--instruments",default=None)
p.add_argument("--nature-layers",default=None)
p.add_argument("--nature",choices=["none","rain","river","ocean","forest"],default=None)
p.add_argument("--bpm",type=int,default=None)
a=p.parse_args()
if a.bpm is not None and (not 30<=a.bpm<=140 or a.engine not in ("fast","studio","trained")):p.error("Custom BPM requires Fast or Studio and 30–140 BPM")
gains=json.loads(a.gains)
allowed={"felt_piano","grand_piano","flute","cello","harp","handpan","bansuri","singing_bowls","clarinet","oboe","bassoon","nylon_guitar","upright_piano","steel_guitar","steinway_b","concert_harp","orchestral_flute","cello_section"}
if not isinstance(gains,dict) or any(k not in allowed or not isinstance(v,(int,float)) or not math.isfinite(v) or not -60<=v<=12 for k,v in gains.items()):p.error("Invalid instrument gains")
if a.instruments and not set(a.instruments.split(","))<=allowed:p.error("Invalid instruments")
if not 15<=a.seconds<=43200 or a.max_sections<1: p.error("Duration 15–43200 seconds; positive max-sections")
job_id=a.job or uuid.uuid4().hex[:12]
if a.seed and (a.engine not in ("fast","studio") or not a.seed.isascii() or not a.seed.isalnum() or len(a.seed)>48):p.error("Seed requires Fast Acoustic and 1–48 ASCII letters or digits")
if not 1<=a.seed_variation<=3 or (a.seed_variation!=1 and (not a.seed or a.variations!=1)):p.error("Selected seed variation requires a fixed seed and one output")
creative_seed=a.seed or job_id
def seed_for(*parts):return int(hashlib.sha256(":".join(map(str,(creative_seed,*parts))).encode()).hexdigest()[:16],16)
if not job_id.isalnum():p.error("Job ID must be alphanumeric")
job=ROOT/"jobs"/job_id; job.mkdir(parents=True,exist_ok=True)
manifest=job/"job.json"
config={"quality_revision":64,"mastering":a.mastering,"seed_variation":a.seed_variation,"seed":creative_seed,"aac_mode":a.aac_mode,"tuning":a.tuning,"nature_layers":a.nature_layers,"composition":a.composition,"engine":a.engine,"preset":a.preset,"seconds":a.seconds,"format":a.format,"variations":a.variations}
if a.bpm is not None:config['bpm']=a.bpm
external_score=job/"chatgpt_score.mid" if os.environ.get("AURALUNA_CHATGPT_SCORE")=="1" else None
if external_score is not None:
    if a.engine!="trained" or a.instruments!="steinway_b" or a.preset!="deep_sleep" or not external_score.is_file():
        p.error("ChatGPT score requires a local uploaded solo piano score")
    config["composition_source"]="imported_chatgpt_midi"
    config["score_sha256"]=hashlib.sha256(external_score.read_bytes()).hexdigest()
if a.engine=='trained' and a.preset=='deep_sleep':
    config['sleep_effects']={k:os.environ.get('AURALUNA_SLEEP_'+k.upper(),default) for k,default in [('touch','expressive'),('denoise','off'),('reverb','off')]}
# Optional local performer; absent by default to preserve current production.
pianist=None
provider_path=os.environ.get("AURALUNA_PIANIST_PROVIDER")
performer_manifest=os.environ.get("AURALUNA_PIANIST_MANIFEST")
if provider_path or performer_manifest:
    if not provider_path or not performer_manifest or a.engine!="trained" or a.instruments!="steinway_b":
        p.error("External pianist requires both local files and trained solo Steinway")
    from piano_provider import configuration
    pianist=configuration(provider_path,performer_manifest,a.preset)
    config["pianist"]={k:pianist[k] for k in ("style","manifest_sha256","checkpoint_sha256","provider_sha256")}
ai_score=json.loads(os.environ['AURALUNA_AI_SCORE']) if 'AURALUNA_AI_SCORE' in os.environ else None
if ai_score is not None:config['ai_score']=ai_score
if gains or a.instruments is not None or a.nature is not None:config.update(gains=gains,instruments=a.instruments,nature=a.nature)
if manifest.exists():
    state=json.loads(manifest.read_text())
    if state["config"]!=config:raise RuntimeError("Resume with original job settings")
else:state={"config":config,"sections":{}}
def save():
    tmp=manifest.with_suffix(".tmp");tmp.write_text(json.dumps(state,indent=2));os.replace(tmp,manifest)
save()
print("JOB ID:",job_id,flush=True)
mood,instruments,nature=PRESETS[a.preset]
if a.instruments is not None:
    instruments=a.instruments or None
    mood=(mood or "meditation") if instruments else None
if a.nature is not None:nature=a.nature
if a.engine=="trained":
    from trained_instruments import PROGRAMS
    chosen=(instruments or "").split(",")
    if not instruments or any(n not in PROGRAMS for n in chosen) or len({PROGRAMS[n] for n in chosen})!=len(chosen) or a.seconds>3600 or a.variations!=1:
        p.error("Trained beta requires distinct pitched instruments, one variation, maximum 3600 seconds")
    if a.seconds>120 and (chosen!=["steinway_b"] or a.preset!="deep_sleep" or a.format!="m4a" or a.aac_mode!="balanced"):
        p.error("Long trained beta requires solo Steinway deep sleep and balanced M4A")
layers=json.loads(a.nature_layers) if a.nature_layers is not None else ({nature:0} if nature!="none" else {})
if not isinstance(layers,dict) or any(k not in {"rain","river","ocean","forest"} or type(v) not in (int,float) or not math.isfinite(v) or not -30<=v<=6 for k,v in layers.items()):p.error("Invalid nature mixer")
if not mood and not layers:p.error("Select at least one sound source")
if not mood and a.tuning!="standard":p.error("Tuning requires instruments")
# Fail closed: every selectable recording in a used category must have a
# matching no-attribution licence; unselected categories are irrelevant.
free_licenses={"CC0","CC0 1.0","CC0-1.0","Public domain"}
def free_record(d):
    return isinstance(d,dict) and d.get("license") in free_licenses and d.get("commercial_use") is True and not d.get("attribution_required") and bool(d.get("source") or d.get("source_url") or d.get("url"))
def check_asset_licences():
    entries=[(f.stem,json.loads(f.read_text())) for f in sorted((ROOT/"licenses").glob("*.json"))]
    selected=[]
    categories=["instruments/"+n for n in (instruments or "").split(",") if n]+["nature/"+n for n in layers]
    for category in categories:
        group,name=category.split("/")
        if group=="instruments" and name in ("steinway_b","concert_harp","orchestral_flute","cello_section"):
            from expansion_render import index
            bank={"steinway_b":"steinway_b","concert_harp":"concert_harp","orchestral_flute":"flute","cello_section":"cello"}[name]
            bankroot=os.environ["AURALUNA_EXPANSION"]
            rows=index(bankroot,bank)
            selected.append({"bank":bank,"license":"CC0-1.0","commercial_use":True,"attribution_required":False,"source":rows[0]["source"],"listening_review":"pending"})
            continue
        if group=="instruments" and name in ("nylon_guitar","upright_piano","steel_guitar"):
            if not os.environ.get("AURALUNA_ACOUSTIC_V2"):raise RuntimeError("Premium acoustic dataset required")
            bank,digest={"nylon_guitar":("meta_nylon_guitar","e7fa168b97a72ecc1257917f85cb524fe7c2e1f098dfdcaf8f5c0e29cabe768e"),"upright_piano":("meta_piano","0536f29ea2342fe63571d3031e9c8edde2558f6abf7f31ebc866dee3a635bf60"),"steel_guitar":("meta_steel_guitar","caaa8a9c07217f4a82d1dfd9f5657c286155464b66bf4dd27797811c2558a909")}[name]
            from acoustic_v2_render import index
            bankroot=Path(os.environ["AURALUNA_ACOUSTIC_V2"])
            index(bank,str(bankroot))
            d=json.loads((bankroot/bank/"manifest.json").read_text())
            if not free_record(d) or d.get("source_sha256")!=digest:raise RuntimeError("Premium nylon licence or archive identity mismatch")
            selected.append(d)
            continue
        folder=ROOT/category
        candidates=[x for x in folder.rglob("*") if x.is_file() and x.suffix.lower() in (".wav",".sf2",".sfz",".flac",".ogg",".aif",".aiff")]
        if not candidates:raise RuntimeError("CC0 policy: missing audio assets for "+name)
        bank=[d for stem,d in entries if group=="instruments" and stem==name and not d.get("file") and not d.get("path")]
        exact=[(stem,d) for stem,d in entries if d.get("category")==category]
        if bank:
            if not all(free_record(d) for d in bank):raise RuntimeError("CC0 policy: attribution-required or unverified bank: "+name)
            selected.extend(bank)
        for path in candidates:
            matches=[d for stem,d in exact if d.get("file")==str(path.relative_to(ROOT)) or stem==path.stem or d.get("id")==path.stem]
            if matches:
                if not all(free_record(d) for d in matches):raise RuntimeError("CC0 policy: restricted recording "+path.name)
                selected.extend(matches)
            elif not bank:raise RuntimeError("CC0 policy: no matching licence for "+path.name)
    if not selected:raise RuntimeError("CC0 policy: no source licence records")
    return [json.loads(x) for x in sorted(set(json.dumps(d,sort_keys=True) for d in selected))]
approved_licences=check_asset_licences()

pitch_ratio={"standard":1.0,"a432":432/440,"c528":528/(440*2**(3/12))}[a.tuning]
if pitch_ratio!=1:
    filters=subprocess.run(["ffmpeg","-hide_banner","-filters"],capture_output=True,text=True,check=True).stdout
    if "rubberband" not in filters:raise RuntimeError("High-quality pitch-shifting filter unavailable; no lower-quality fallback used")
import shutil
# Conservative disk budget: uncompressed 24-bit checkpoints plus final output, with 512 MiB scratch allowance.
bytes_per_second={"mp3":40000,"m4a":50000 if a.aac_mode=="vbr" else 25000 if a.aac_mode=="balanced" else 33000,"flac":288000,"wav":288000}[a.format]
if a.format=="wav" and a.seconds*288000>=2**32-65536:p.error("WAV exceeds RIFF size limit; choose FLAC or MP3")
existing=sum(x.stat().st_size for x in job.rglob("*") if x.is_file())
required=max(0,a.variations*a.seconds*(bytes_per_second+(310000 if mood else 0))-existing)+512*1024**2
editable=a.tuning=="standard" and a.seconds<=(120 if not mood or a.engine in ("fast","studio","trained") else 60)
if editable:
    tracks=len(instruments.split(",")) if instruments else 0
    required+=a.variations*a.seconds*SR*6*(tracks+len(layers))
if shutil.disk_usage(job).free<required:raise RuntimeError("Insufficient estimated free disk; choose shorter duration, fewer variations or MP3")
overlap=4*SR
# Equal-size 15–60 second source sections; no final tiny section.
section_limit=60 if a.engine=="trained" else (120 if a.engine in ("fast","studio") else 60)
count=max(1,math.ceil((a.seconds-4)/(section_limit-4))) if mood else 0
section_seconds=max(15,math.ceil((a.seconds+4*max(0,count-1))/max(1,count)))
def run(cmd,log,env=None):
    started=time.monotonic()
    try:
        with log.open("a") as f:subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,check=True,env=env)
    except subprocess.CalledProcessError:
        # Surface the child traceback in Kaggle, not just the wrapper error.
        from collections import deque
        with log.open(errors="replace") as f:
            print("CHILD PROCESS ERROR:",Path(cmd[1]).name,flush=True)
            for line in deque(f,maxlen=60):print(line.rstrip(),flush=True)
        raise
    finally:
        print(f"PERF {Path(cmd[1]).name}: {time.monotonic()-started:.1f}s",flush=True)
def valid(path,frames):
    try:
        info=sf.info(path);return info.frames==frames and info.samplerate==SR and info.channels==2 and info.subtype=="PCM_24"
    except Exception:return False
def melodic_fingerprint(midi):
    # Compare transposition-independent contours, not only byte-identical MIDI.
    from collections import Counter
    notes=sorted((n for track in midi.instruments if not track.is_drum for n in track.notes),key=lambda n:(n.start,-n.pitch))
    # Extract the upper voice in short onset groups, reducing chord doubling.
    tops={}
    for n in notes:
        tick=round(n.start*5)
        tops[tick]=max(tops.get(tick,0),n.pitch)
    pitches=[tops[t] for t in sorted(tops)]
    intervals=[max(-12,min(12,b-a)) for a,b in zip(pitches,pitches[1:])]
    return dict(Counter(",".join(map(str,intervals[i:i+4])) for i in range(max(0,len(intervals)-3))))
def melodic_similarity(a,b):
    if sum(a.values())<8 or sum(b.values())<8:return None
    keys=a.keys()|b.keys()
    return sum(min(a.get(k,0),b.get(k,0)) for k in keys)/sum(max(a.get(k,0),b.get(k,0)) for k in keys)
def get_loop(nature):
    selection=json.loads(os.environ.get("AURALUNA_NATURE_SELECTION","{}"))
    if nature in selection:
        identity=selection[nature]
        if not isinstance(identity,str) or len(identity)!=64 or any(c not in "0123456789abcdef" for c in identity):
            raise RuntimeError("Invalid nature recording identity")
        path=ROOT/"nature"/nature/(identity+".wav")
        if not path.is_file():raise RuntimeError("Selected nature recording unavailable: "+nature)
        with path.open("rb") as source:
            if hashlib.file_digest(source,"sha256").hexdigest()!=identity:raise RuntimeError("Selected nature recording checksum mismatch: "+nature)
    else:
        candidates=sorted((ROOT/"nature"/nature).rglob("*.wav"))
        if not candidates:raise RuntimeError("Missing nature recording: "+nature)
        path=candidates[int(hashlib.sha256((creative_seed+":"+str(musical_v)+":"+nature).encode()).hexdigest(),16)%len(candidates)]
    x,s=sf.read(path,dtype="float32",always_2d=True)
    if s!=SR:
        g=math.gcd(s,SR);x=resample_poly(x,SR//g,s//g,axis=0)
    if x.shape[1]==1:x=np.repeat(x,2,axis=1)
    x=x[:,:2].copy();x-=x.mean(axis=0)
    if os.environ.get("AURALUNA_ACOUSTIC_ENHANCER","auto")=="auto":
        # Natural ambience is intentional sound. Remove only subsonic rumble;
        # never apply speech denoising or broadband gating to nature recordings.
        from scipy.signal import butter, sosfilt
        x=sosfilt(butter(2,20,fs=SR,btype="highpass",output="sos"),x,axis=0).astype(np.float32)
    n=min(3*SR,len(x)//4)
    if n<1:raise RuntimeError("Invalid ambience")
    w=(.5-.5*np.cos(np.linspace(0,np.pi,n,dtype=np.float32)))[:,None]
    x=np.concatenate([x[-n:]*(1-w)+x[:n]*w,x[n:-n]])
    rms=float(np.sqrt(np.mean(x*x)))
    if rms<1e-8 or not np.isfinite(rms):raise RuntimeError("Silent ambience")
    x*=min(8,10**((-39 if mood else -28)/20)/rms)
    return np.roll(x,int(hashlib.sha256((creative_seed+":"+str(musical_v)).encode()).hexdigest(),16)%len(x),axis=0)
budget=a.max_sections
for v in range(1,a.variations+1):
    musical_v=v+a.seed_variation-1
    folder=job/f"variation_{v}";folder.mkdir(exist_ok=True)
    if (folder/"completed.json").exists() and (folder/("music."+a.format)).exists():continue
    shared_score=None
    if external_score is not None:
        import pretty_midi
        shared_score=pretty_midi.PrettyMIDI(str(external_score))
        print("Rendering supplied ChatGPT score; no neural composition or paid API",flush=True)
    elif a.engine=="trained" and a.preset=="deep_sleep" and instruments=="steinway_b" and a.seconds>120 and os.environ.get("AURALUNA_LOCAL_REUSE")=="1":
        from continuous_score import build_master
        shared_score=build_master(folder,a.seconds,112,{"programs":[0],"bpm":a.bpm or 60,"mood":"deep_sleep"},HERE/"skytnt_provider.py",lambda i,j:seed_for(musical_v,i,j,"continuous")%2**31)
        print("Master score complete; rendering one fixed composition",flush=True)
    for i in range(count):
        key=f"{v}:{i}"
        dest=folder/f"section_{i:04d}.flac"
        if key in state["sections"] and valid(dest,section_seconds*SR):continue
        if budget==0:
            print("CHECKPOINT SAVED. Repeat with --job",job_id,flush=True);sys.exit(0)
        # Isolated production directory prevents selecting an old MIDI from another job.
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            isolated=Path(tmp)
            for d in ("models","instruments","nature","licenses"):
                (isolated/d).symlink_to(ROOT/d,target_is_directory=True)
            env=dict(os.environ,AURALUNA_ROOT=str(isolated),AURALUNA_TONIC=str([48,50,53,55,57][int(hashlib.sha256((creative_seed+str(musical_v)).encode()).hexdigest(),16)%5]))
            if a.engine in ("fast","studio","trained"):env["AURALUNA_PERFORMANCE_SEED"]=str(seed_for(musical_v,i,"performance"))
            env.update(AURALUNA_TRAINED_PERFORMANCE="1" if a.engine=="aria" else "0",AURALUNA_FLUTE_STYLE=a.preset,AURALUNA_SECTION=str(i),AURALUNA_SECTIONS=str(count),AURALUNA_MOTIF_SEED=str(int(hashlib.sha256((creative_seed+":"+str(musical_v)+(":"+str(i) if a.composition=="independent" else "")).encode()).hexdigest()[:16],16)),AURALUNA_COMPOSITION=a.composition)
            if ai_score is not None:env["AURALUNA_TONIC"]=str(ai_score["tonic"])
            env.pop("AURALUNA_BPM",None)
            if a.bpm is not None:env["AURALUNA_BPM"]=str(a.bpm)
            elif a.engine in ("fast","studio","trained") and STYLE_PROFILES[a.preset][0] is not None:env["AURALUNA_BPM"]=str(STYLE_PROFILES[a.preset][0])
            if editable and count==1:env["AURALUNA_STEMS"]="1"
            env.pop("AURALUNA_QUALITY_REVISION",None)
            env.pop("AURALUNA_PRESERVE_PIANO_EXPRESSION",None)
            env.pop("AURALUNA_MASTER_SCORE_WINDOW",None)
            if shared_score is not None:env["AURALUNA_MASTER_SCORE_WINDOW"]="1"
            local_long=a.engine=="trained" and a.seconds>120 and os.environ.get("AURALUNA_LOCAL_REUSE")=="1"
            relaxed_local=a.engine=="trained" and a.preset=="deep_sleep" and instruments=="steinway_b" and os.environ.get("AURALUNA_LOCAL_REUSE")=="1"
            max_attempts=4 if relaxed_local else (12 if a.engine=="trained" and a.seconds>120 else 3)
            retry_offset=max(0,int(os.environ.get("AURALUNA_RESUME_ATTEMPT","0")))*max_attempts
            for attempt in range(max_attempts):
                trial=attempt+retry_offset
                print(f"Section {i+1}/{count}: attempt {attempt+1}/{max_attempts}",flush=True)
                env["AURALUNA_PERFORMANCE_SEED"]=str(seed_for(musical_v,i,trial,"performance"))
                try:
                    if a.engine=="trained":
                        from producer_brain import produce as choose_candidate
                        from trained_instruments import PROGRAMS
                        midi=isolated/"productions"/f"candidate_{attempt}"/"arrangement.mid"
                        midi.parent.mkdir(parents=True,exist_ok=True)
                        continuous=a.engine=="trained" and a.preset=="deep_sleep" and os.environ.get("AURALUNA_LOCAL_REUSE")=="1"
                        context_path=folder/f"section_{i-1:04d}.mid" if i>0 and continuous else None
                        reference_path=folder/"section_0000.mid" if i>0 and continuous else None
                        if shared_score is None and continuous and i>0 and (not context_path.is_file() or not reference_path.is_file()):raise RuntimeError("Missing accepted score context; cannot continue coherently")
                        if shared_score is not None:
                            from continuous_score import render_view
                            if external_score is not None and count==1:
                                shutil.copyfile(external_score,midi)
                            else:render_view(shared_score,i*(section_seconds-4),section_seconds,midi)
                            trained_report={"method":"imported ChatGPT score" if external_score is not None else "fixed master score render window","artistic_approval":False}
                        else:
                            trained_report=choose_candidate({"continuous_music":continuous,"reference_midi":str(reference_path) if reference_path else None,"previous_midi":str(context_path) if context_path else None,"programs":[PROGRAMS[n] for n in instruments.split(",")],"seconds":section_seconds,"bpm":a.bpm or STYLE_PROFILES[a.preset][0] or 60,"mood":a.preset,"retry":trial,"seed":seed_for(musical_v,i,trial,"trained")%2**31},midi,HERE/"skytnt_provider.py",candidates=1 if local_long else 2,timeout=900)
                        env["AURALUNA_TRAINED_ENSEMBLE"]="1"
                        env["AURALUNA_TRAINED_PERFORMANCE"]="1"
                        if shared_score is not None:env["AURALUNA_PRESERVE_PIANO_EXPRESSION"]="1"
                    else:
                        run([sys.executable,str(HERE/"compose_preview.py"),"--mood",mood,"--seconds",str(section_seconds),"--midi-only","--engine",a.engine],folder/"compose.log",env)
                        midi=max((isolated/"productions").rglob("arrangement.mid"),key=lambda p:p.stat().st_mtime)
                    # Hash the composed score before expressive timing changes.
                    pianist_report=None
                    import pretty_midi
                    m=pretty_midi.PrettyMIDI(str(midi))
                    signature=hashlib.sha256(json.dumps(sorted((n.pitch,round(n.start,2),round(n.end,2)) for t in m.instruments for n in t.notes)).encode()).hexdigest()
                    if shared_score is None and any(x.get("signature")==signature for k,x in state["sections"].items() if k!=key):continue
                    fingerprint=melodic_fingerprint(m)
                    similarities=[melodic_similarity(fingerprint,x.get("fingerprint",{})) for k,x in state["sections"].items() if k!=key]
                    maximum=max((x for x in similarities if x is not None),default=None)
                    # Retry highly similar independent sections, but never reject legitimate recurring themes.
                    if not local_long and (a.engine=="aria" or a.composition=="independent") and maximum is not None and maximum>.85 and attempt<min(5,max_attempts-1):
                        print(f"Variation {v}: retrying similar section ({maximum:.2f})",flush=True)
                        env["AURALUNA_MOTIF_SEED"]=str(seed_for(musical_v,i,attempt+1,"motif"))
                        continue
                    if pianist is not None and external_score is None:
                        from piano_provider import perform
                        performed_midi=midi.with_name("performed.mid")
                        performed_midi.unlink(missing_ok=True)
                        pianist_report=perform(pianist,midi,performed_midi,section_seconds,seed_for(musical_v,i,attempt,"pianist")%2**31)
                        midi=performed_midi
                        env["AURALUNA_PRESERVE_PIANO_EXPRESSION"]="1"
                    run([sys.executable,str(HERE/"arrange.py"),"--root",str(isolated),"--midi",str(midi),"--mood",mood,"--seconds",str(section_seconds),"--instruments",instruments,"--nature","none","--section","--gains",json.dumps(gains)],folder/"arrange.log",env)
                    ensemble=midi.parent/"ensemble"
                    section_report=json.loads((ensemble/"report.json").read_text())
                    expected=set(instruments.split(","))
                    rendered=section_report.get("notes",{})
                    if any(not rendered.get(name,0) for name in expected):raise RuntimeError("Missing instrument in rendered section")
                    track_quality=section_report.get("track_quality",{})
                    if set(track_quality)!=expected:raise RuntimeError("Missing individual track diagnostics")
                    for name,metrics in track_quality.items():
                        if not all(isinstance(metrics.get(k),(int,float)) and math.isfinite(metrics[k]) for k in ("input_rms_dbfs","low_mid_fraction_estimate","low_mid_cut_db","peak_dbfs")):raise RuntimeError("Invalid acoustic diagnostics: "+name)
                        if metrics["input_rms_dbfs"]<-85:raise RuntimeError("Near-silent instrument: "+name)
                        if metrics["peak_dbfs"]>0:raise RuntimeError("Overloaded instrument: "+name)
                    source=ensemble/"ensemble.flac"
                    if not valid(source,section_seconds*SR):raise RuntimeError("Invalid section")
                    # Evaluate actual rendered PCM, not just the MIDI plan.
                    from scipy.signal import welch
                    audio,_=sf.read(source,dtype="float32",always_2d=True)
                    hz,psd=welch(audio,fs=SR,nperseg=8192,axis=0)
                    spectrum=psd.sum(axis=1);energy=max(float(spectrum.sum()),1e-20)
                    low_mid=float(spectrum[(hz>=200)&(hz<500)].sum()/energy)
                    high=float(spectrum[hz>=4000].sum()/energy)
                    rms=np.sqrt(np.mean(audio[:len(audio)//4800*4800].reshape(-1,4800,2)**2,axis=(1,2)))
                    active=rms[rms>max(float(np.max(rms))*.04,1e-8)]
                    changes=np.abs(np.diff(20*np.log10(np.maximum(rms,1e-8))))
                    jumps=float(np.mean(changes>12)) if changes.size else 0.
                    review={"low_mid_fraction":low_mid,"high_frequency_fraction":high,"abrupt_level_change_fraction":jumps,"active_fraction":float(len(active)/max(len(rms),1)),"attempt":attempt+1,"method":"PCM spectral and dynamics heuristics; not subjective listening"}
                    concerns=[]
                    if a.engine=="trained" and mood=="deep_sleep" and expected=={"steinway_b"}:
                        left,right=audio[:,0],audio[:,1]
                        stereo_energy=float(np.mean(audio*audio,dtype=np.float64))
                        mono_energy=float(np.mean(((left+right)*.5)**2,dtype=np.float64))
                        mono_loss=10*math.log10(max(mono_energy,1e-20)/max(stereo_energy,1e-20))
                        review["mono_fold_down_db"]=mono_loss
                        review["stereo_correlation"]=float(np.corrcoef(left,right)[0,1]) if np.std(left)>0 and np.std(right)>0 else None
                        review["leading_activity_seconds"]=float(np.argmax(rms>max(float(np.max(rms))*.04,1e-8)))*.1
                        review["mains_band_fraction"]=float(spectrum[((hz>=45)&(hz<=65))].sum()/energy)
                        if mono_loss<-8:concerns.append("excessive stereo cancellation")
                        if review["leading_activity_seconds"]>1.5:concerns.append("delayed acoustic onset")
                    if mood=="deep_sleep":
                        if low_mid>.78 and len(expected)>1:concerns.append("congested register")
                        if high>.22:concerns.append("excessive upper-frequency energy")
                        if jumps>.18:concerns.append("abrupt dynamics")
                    # Assess the performed arrangement, including accompaniment,
                    # rather than only the original harmonic score.
                    performed=pretty_midi.PrettyMIDI(str(ensemble/"ensemble.mid"))
                    events=[n for track in performed.instruments for n in track.notes]
                    velocity_spread=float(np.percentile([n.velocity for n in events],90)-np.percentile([n.velocity for n in events],10)) if events else None
                    # Sweep simultaneous note boundaries; measure duration of
                    # congested voicings without counting recorded ambience.
                    boundaries=sorted([(n.start,1) for n in events]+[(n.end,-1) for n in events])
                    previous=0.;voices=0;crowded=0.;maximum_voices=0
                    for boundary,delta in boundaries:
                        if voices>6:crowded+=max(0.,boundary-previous)
                        voices+=delta
                        maximum_voices=max(maximum_voices,voices)
                        previous=boundary
                    review["musical_expression"]={"midi_note_count":len(events),"notes_per_second":len(events)/section_seconds,"velocity_p90_p10":velocity_spread,"maximum_simultaneous_notes":maximum_voices,"crowded_voicing_fraction":crowded/section_seconds,"scope":"Rendered MIDI events only; recorded phrases excluded"}
                    if events:
                        ordered_events=sorted(events,key=lambda n:(n.start,n.pitch))
                        covered=0.;polyphonic_seconds=0.;cursor=0.;voices=0;longest_gap=0.
                        for boundary,delta in boundaries:
                            span=max(0.,boundary-cursor)
                            if voices>0:covered+=span
                            if voices>1:polyphonic_seconds+=span
                            if voices==0:longest_gap=max(longest_gap,span)
                            voices+=delta;cursor=boundary
                        longest_gap=max(longest_gap,section_seconds-cursor)
                        groups=[]
                        for n in ordered_events:
                            if not groups or n.start-groups[-1][0].start>.045:groups.append([])
                            groups[-1].append(n)
                        tops=[max(g,key=lambda n:n.pitch) for g in groups]
                        intervals=np.diff([n.start for n in tops])
                        steps=np.abs(np.diff([n.pitch for n in tops]))
                        review["musical_flow"]={"note_coverage_fraction":covered/section_seconds,"polyphonic_duration_fraction":polyphonic_seconds/section_seconds,"longest_score_gap_seconds":longest_gap,"onset_interval_cv":float(np.std(intervals)/max(np.mean(intervals),1e-9)) if len(intervals)>1 else None,"upper_voice_stepwise_fraction":float(np.mean(steps<=2)) if len(steps) else None,"source_engine":a.engine,"human_performance_verified":False,"scope":"Score continuity and onset-group upper voice proxy; not proof of human composition"}
                        if mood=="deep_sleep" and expected=={"steinway_b"}:
                            if a.engine=="trained":
                                # Expressive solo sleep preserves harmony.
                                # Judge continuity from the actual acoustic tails as well as score gaps.
                                review["musical_flow"]["profile"]="expressive_trained_solo"
                                if review["active_fraction"]<.35 or longest_gap>6.0:concerns.append("insufficient solo continuity")
                                if len(events)/section_seconds>3.5:concerns.append("excessive solo note density")
                                if maximum_voices>8:concerns.append("excessive solo piano polyphony")
                                if len({n.pitch for n in events})<5:concerns.append("insufficient melodic variety")
                                if polyphonic_seconds/section_seconds<.08:concerns.append("insufficient harmonic accompaniment")
                            else:
                                if covered/section_seconds<.60:concerns.append("insufficient musical continuity")
                                if polyphonic_seconds/section_seconds<.15:concerns.append("insufficient overlapping voices")
                    if mood=="deep_sleep" and events:
                        if crowded/section_seconds>.45:concerns.append("excessive simultaneous note overlap")
                        if velocity_spread>35:concerns.append("excessive note velocity variation")
                    if ai_score is not None:
                        scale=(0,2,3,5,7,8,10) if ai_score["mode"]=="minor" else (0,2,4,5,7,9,11)
                        pitch_classes={(ai_score["tonic"]+x)%12 for x in scale}
                        duration=sum(n.end-n.start for n in events)
                        outside=sum(n.end-n.start for n in events if n.pitch%12 not in pitch_classes)
                        review["plan_alignment"]={"tonic_midi":ai_score["tonic"],"mode":ai_score["mode"],"out_of_scale_duration_fraction":outside/max(duration,1e-9) if events else None,"requested_instruments":sorted(expected),"rendered_instruments":sorted(rendered),"tempo_bpm":a.bpm,"scope":"MIDI pitch classes and renderer manifest; not acoustic pitch or natural-language interpretation"}
                        if mood=="deep_sleep" and events and outside/max(duration,1e-9)>.15:concerns.append("excessive off-scale note duration")
                    if a.engine=="trained":review["trained_candidate_selection"]=trained_report
                    if pianist_report is not None:review["external_pianist"]=pianist_report
                    review["concerns"]=list(concerns)
                    if relaxed_local:
                        review["musical_review"]="advisory"
                        # Only technical stereo cancellation remains a section-level gate.
                        concerns=[x for x in concerns if x=="excessive stereo cancellation"]
                        review["technical_concerns"]=concerns
                    review["producer_revision"]={"attempt":attempt+1,"maximum_attempts":max_attempts,"previous_feedback":json.loads(env.get("AURALUNA_PRODUCER_CONCERNS","[]")),"subjective_listening_verified":False}
                    if concerns and attempt<max_attempts-1:
                        # Preserve the user-selected sources and harmonic plan;
                        # revise arrangement dynamics and spacing for next render.
                        env["AURALUNA_QUALITY_REVISION"]=str(attempt+1)
                        env["AURALUNA_MOTIF_SEED"]=str(seed_for(musical_v,i,attempt+1,"quality"))
                        env["AURALUNA_PRODUCER_CONCERNS"]=json.dumps(concerns)
                        print("Audio review retry:",", ".join(concerns),flush=True)
                        continue
                    # Never checkpoint a failed section as a successful render.
                    if concerns:
                        (folder/f"section_{i:04d}_rejected.json").write_text(json.dumps(review,indent=2))
                        raise RuntimeError("Rendered section rejected: "+ "; ".join(concerns))
                    review["status"]="heuristic_checks_passed"
                    del audio

                    if pitch_ratio!=1:
                        shifted=ensemble/"tuned.flac"
                        frames=section_seconds*SR
                        filter_spec=f"rubberband=pitch={pitch_ratio:.12f}:tempo=1:pitchq=quality:channels=together,apad=whole_len={frames},atrim=end_sample={frames}"
                        run(["ffmpeg","-y","-loglevel","error","-i",str(source),"-af",filter_spec,"-c:a","flac","-sample_fmt","s32","-bits_per_raw_sample","24",str(shifted)],folder/"tuning.log")
                        if not valid(shifted,frames):raise RuntimeError("Invalid tuned section")
                        source=shifted
                    import shutil
                    temp=dest.with_suffix(".part")
                    # Section renderer already writes lossless PCM24 checkpoints.
                    shutil.move(str(source),str(temp));os.replace(temp,dest)
                    shutil.copy2(midi,folder/f"section_{i:04d}.mid")
                    for stem in ensemble.glob("stem_*.flac"):
                        if not valid(stem,section_seconds*SR):raise RuntimeError("Invalid acoustic stem")
                        shutil.copy2(stem,folder/stem.name)
                    state["sections"][key]={"signature":signature,"fingerprint":fingerprint,"similarity":maximum,"instrument_events":rendered,"track_quality":track_quality,"audio_review":review,"opening":section_report.get("opening",{}),"file":str(dest.relative_to(job))}
                    save();break
                except (subprocess.CalledProcessError,RuntimeError,ValueError) as exc:
                    print(f"Section {i+1}/{count}, attempt {attempt+1}/{max_attempts} rejected: {exc}",flush=True)
                    if attempt==max_attempts-1:raise
            else:raise RuntimeError("Repeated composition; resume job")
        budget-=1
        print(f"Variation {v}: section {i+1}/{count} saved",flush=True)
    export_started=time.monotonic()
    final=folder/("music."+a.format)
    done=folder/"completed.json"
    if done.exists() and final.exists():continue
    loops={name:get_loop(name) for name in layers}
    layer_scale=max(1,math.sqrt(sum(10**(gain/10) for gain in layers.values())))
    auto_nature=bool(loops) and bool(mood) and os.environ.get("AURALUNA_NATURE_AUTOMIX")=="1"
    if auto_nature:
        from nature_automix import NatureAutoMix
        nature_mixer=NatureAutoMix(SR,loops)
        print("Automatic nature mixing: analysing rendered music dynamics",flush=True)
    total=a.seconds*SR
    pos=0
    intermediate=folder/"master.part.flac"
    normalize_master=True
    target_lufs={"sleep":-26.0,"spa":-18.0,"original":-18.0,"youtube":-16.0}[a.mastering]
    expressive_subscription=external_score is not None and a.mastering=="sleep"
    reference_master=expressive_subscription and os.environ.get("AURALUNA_REFERENCE_MASTER","1")=="1"
    if expressive_subscription:target_lufs=-16.0 if reference_master else -25.0
    loud_min,loud_max=(-16.5,-15.5) if reference_master else (-30.,-24.)
    preferred_range=6.4 if reference_master else 8.0
    true_peak_limit=-8.0 if a.mastering=="sleep" else (-2.0 if ai_score is not None else -1.0)
    if a.mastering=="original":target_lufs,true_peak_limit=STYLE_PROFILES[a.preset][1:3]
    if reference_master:true_peak_limit=-1.2
    pre_peak=true_peak_limit-(.3 if reference_master else 1.0)
    temp=folder/("music.part."+a.format)
    # Stream straight to final encoder instead of retaining a full extra master.
    codec=["-b:a","320k"] if a.format=="mp3" else (["-c:a","aac","-profile:a","aac_low","-aac_coder","twoloop"]+(["-q:a","1.5"] if a.aac_mode=="vbr" else ["-b:a","192k" if a.aac_mode=="balanced" else "256k"])+["-movflags","+faststart"]) if a.format=="m4a" else ["-c:a","pcm_s24le"] if a.format=="wav" else ["-c:a","flac","-sample_fmt","s32","-bits_per_raw_sample","24"]
    from contextlib import contextmanager, ExitStack
    @contextmanager
    def encoder():
        with (folder/"export.log").open("ab") as log:
            proc=subprocess.Popen(["ffmpeg","-y","-loglevel","error","-f","f32le","-ar",str(SR),"-ac","2","-i","pipe:0",*(["-c:a","flac","-sample_fmt","s32","-bits_per_raw_sample","24",str(intermediate)] if normalize_master else [*codec,str(temp)])],stdin=subprocess.PIPE,stdout=log,stderr=log)
            class Writer:
                def write(self,x):proc.stdin.write(np.asarray(x,dtype="<f4").tobytes())
            try:
                yield Writer()
                proc.stdin.close()
                if proc.wait()!=0:raise RuntimeError("Encoding failed; inspect export.log")
            except BaseException:
                proc.kill();proc.wait();raise
    master_gain,peak_ceiling,fade_in,fade_out={"original":(0,-8,6,8),"sleep":(-3,-10,3,12),"spa":(0,-8,8,12),"youtube":(3,-4,6,8)}[a.mastering]
    if reference_master:master_gain,peak_ceiling=0,-3.0
    if a.mastering=="original":fade_in,fade_out=STYLE_PROFILES[a.preset][3:5]
    if a.engine=="trained" and a.preset=="deep_sleep" and instruments=="steinway_b":fade_in=min(fade_in,1.2)
    # Preserve at least 70% of a short preview outside the fade envelopes.
    fade_scale=min(1.0, .30*a.seconds/(fade_in+fade_out))
    fade_in*=fade_scale;fade_out*=fade_scale
    stats={"sum_squares":0.0,"samples":0,"peak":0.0,"limited_samples":0}
    if normalize_master and shutil.disk_usage(folder).free<total*6+128*1024**2:raise RuntimeError("Insufficient space for lossless normalization master; choose Original mastering or a shorter duration")
    # Adaptive subtractive EQ: gentle band attenuation only when excessive energy
    # is measured. Continuous filter state and smoothed gain across blocks.
    # Original mastering is deliberately untouched.
    stable_sleep_piano=(a.engine=="trained" and a.preset=="deep_sleep" and instruments=="steinway_b" and os.environ.get("AURALUNA_SLEEP_TOUCH")=="gentle")
    eq_enabled=a.mastering in ("sleep","spa","youtube") and not stable_sleep_piano
    eq_report={"enabled":eq_enabled,"method":"adaptive subtractive band EQ","bands":[]}
    if eq_enabled:
        from scipy.signal import butter,sosfilt
        eq_report["input_band_energy"]={}
        eq_report["output_band_energy"]={}
        diagnostic_sos=butter(2,[200,500],btype="bandpass",fs=SR,output="sos")
        diagnostic_state=[np.zeros((len(diagnostic_sos),2,2)) for _ in range(2)]
        diagnostic_energy=np.zeros((2,2),dtype=np.float64)
        def measure_band(x,index):
            filtered,diagnostic_state[index]=sosfilt(diagnostic_sos,x,axis=0,zi=diagnostic_state[index])
            diagnostic_energy[index]+=[np.sum(filtered*filtered,dtype=np.float64),np.sum(x*x,dtype=np.float64)]
        eq_bands=[]
        for name,lo,hi,threshold,max_cut in [
            ("sub_bass",20,80,.45,2.0),
            *(([("piano_bass_warmth",80,180,.32,1.5)]) if a.engine=="trained" and a.preset=="deep_sleep" and a.mastering=="sleep" and a.instruments=="steinway_b" else []),
            ("low_mid",180,550,.34 if a.mastering=="sleep" else .45,4.5 if a.mastering=="sleep" else 3.0),
            ("presence",2500,5500,.32,1.5),
            ("high",6500,14000,.18,1.5)]:
            sos=butter(2,[lo,hi],btype="bandpass",fs=SR,output="sos")
            eq_bands.append({"name":name,"hz":[lo,hi],"threshold":threshold,"max_cut_db":max_cut,"sos":sos,"zi":np.zeros((len(sos),2,2)),"gain":0.,"max_applied_cut_db":0.})
        def adaptive_eq(x):
            y=x.copy()
            # Analyse short blocks, not a whole hour in memory.
            for start in range(0,len(x),SR):
                stop=min(start+SR,len(x));block=x[start:stop]
                energy=float(np.mean(block*block,dtype=np.float64))
                for band in eq_bands:
                    filtered,band["zi"]=sosfilt(band["sos"],block,axis=0,zi=band["zi"])
                    ratio=float(np.mean(filtered*filtered))/max(energy,1e-12)
                    target=0. if energy<1e-9 else min(band["max_cut_db"],max(0.,10*math.log10(max(ratio,1e-12)/band["threshold"])))
                    old=band["gain"]
                    new=target+(old-target)*math.exp(-(stop-start)/(SR*2.0))
                    gain=np.linspace(old,new,stop-start,endpoint=False)
                    y[start:stop]-=(1-10**(-gain/20))[:,None]*filtered
                    band["gain"]=new
                    band["max_applied_cut_db"]=max(band["max_applied_cut_db"],new)
            return y
    # Progressive quality control on the continuous mixed time axis, including
    # crossfades and cached sections. Buffer one second irrespective of write size.
    progressive_enabled=a.engine=="trained" and a.preset=="deep_sleep" and a.mastering=="sleep"
    progressive_pending=np.empty((0,2),dtype=np.float32)
    progressive_previous=None
    progressive_gain_db=0.
    progressive_frames=0
    progressive_report={"enabled":progressive_enabled,"checked_blocks":0,"repairs":[],"scope":"Pre-encode continuous PCM dynamics; final decoded checks still required"}
    def progressive_blocks(x,finish=False):
        global progressive_pending,progressive_previous,progressive_gain_db,progressive_frames
        if not progressive_enabled:
            if len(x):yield x
            return
        data=np.concatenate((progressive_pending,x),axis=0)
        offset=0
        while len(data)-offset>=SR or (finish and offset<len(data)):
            block=data[offset:offset+SR].copy()
            offset+=len(block)
            t=progressive_frames/SR
            level=10*math.log10(max(float(np.mean(block*block,dtype=np.float64)),1e-24))
            old=progressive_gain_db
            target=max(0.,old-2.)
            # Compare with the previously corrected block. Absolute pre-master
            # silence is not equivalent to decoded silence after normalization.
            if progressive_previous is not None and min(level,progressive_previous)>-65 and 3<=t<a.seconds-3:
                target=max(target,level-progressive_previous-(12. if reference_master else 9.))
            target=min(18.,target)
            if target>old+.1:
                progressive_report["repairs"].append({"seconds":round(t,3),"source_rms_dbfs":round(level,2),"attenuation_db":round(target,2)})
                print(f"Progressive audio repair at {t:.1f}s: {target:.1f} dB local attenuation",flush=True)
            # Fast but continuous attack, gradual release; shared stereo gain.
            ramp=min(len(block),max(1,int(SR*(.025 if target>old else .9))))
            gains=np.full(len(block),target,dtype=np.float32)
            gains[:ramp]=np.linspace(old,target,ramp,dtype=np.float32)
            block*=10**(-gains[:,None]/20)
            progressive_previous=level if reference_master else 10*math.log10(max(float(np.mean(block*block,dtype=np.float64)),1e-24))
            progressive_gain_db=target
            progressive_frames+=len(block)
            progressive_report["checked_blocks"]+=1
            yield block
        progressive_pending=data[offset:].copy()
    with ExitStack() as handles, encoder() as writer:
        nature_writers={
            name:handles.enter_context(sf.SoundFile(folder/f"stem_nature_{name}.flac","w",samplerate=SR,channels=2,subtype="PCM_24"))
            for name in layers if editable
        }
        def write(x):
            global pos
            x=x[:max(0,total-pos)].copy()
            if not len(x):return
            ix=np.arange(pos,pos+len(x))
            backgrounds={name:loop[ix%len(loop)]*(10**(layers[name]/20)/layer_scale) for name,loop in loops.items()}
            if auto_nature:
                # Retain the ambience reference level when applying the quiet piano stem trim.
                reference_music=x/10**(-6/20) if stable_sleep_piano else x
                backgrounds=nature_mixer.mix(reference_music,backgrounds)
            for name,contribution in backgrounds.items():
                if name in nature_writers:nature_writers[name].write(contribution)
                x+=contribution
            if eq_enabled:
                measure_band(x,0)
                x=adaptive_eq(x)
                measure_band(x,1)
            fade=np.minimum(np.minimum(ix/(fade_in*SR),(total-1-ix)/(fade_out*SR)),1).clip(0,1)
            if a.mastering=="sleep":fade=np.sin(np.pi*.5*fade)
            elif a.mastering=="spa" or mood=="meditation":fade=.5-.5*np.cos(np.pi*fade)
            x*=fade[:,None]*(10**(master_gain/20))
            if a.engine=="trained" and a.preset=="deep_sleep" and instruments=="steinway_b":
                # Whole-track time axis: soften the first minute, including the first seam.
                # Start audibly, then smoothly approach the normal body level.
                intro=np.clip(ix/(min(60.,a.seconds)*SR),0.,1.)
                if reference_master:
                    # Ease from a softly audible opening into the normal body
                    # over the whole first minute; no abrupt gain steps.
                    opening_db=-4.5*(1.-intro*intro*(3.-2.*intro))
                    x*=10**(opening_db[:,None]/20)
                else:x*= (10**((-3.*(.5+.5*np.cos(np.pi*intro)))/20))[:,None]
            limit=10**(peak_ceiling/20)
            if not np.isfinite(x).all():raise RuntimeError("Invalid samples in master")
            stats["limited_samples"]+=int(np.count_nonzero(np.abs(x)>limit))
            # Smooth peak limiting instead of hard clipping.
            mag=np.abs(x); knee=.8*limit
            x=np.sign(x)*np.where(mag>knee,knee+(limit-knee)*np.tanh((mag-knee)/(limit-knee)),mag)
            for checked in progressive_blocks(x):
                stats["sum_squares"]+=float(np.sum(checked*checked,dtype=np.float64));stats["samples"]+=checked.size
                stats["peak"]=max(stats["peak"],float(np.max(np.abs(checked))))
                writer.write(checked)
            pos+=len(x)
        if mood:
            pending=None
            w=np.linspace(0,1,overlap,dtype=np.float32)[:,None]
            for i in range(count):
                x,_=sf.read(folder/f"section_{i:04d}.flac",dtype="float32",always_2d=True)
                if pending is not None:
                    write(pending*(1-w)+x[:overlap]*w if shared_score is not None else pending*np.cos(w*np.pi/2)+x[:overlap]*np.sin(w*np.pi/2))
                    x=x[overlap:]
                if i<count-1:write(x[:-overlap]);pending=x[-overlap:]
                else:write(x)
        else:
            while pos<total:write(np.zeros((min(10*SR,total-pos),2),np.float32))
        for checked in progressive_blocks(np.empty((0,2),dtype=np.float32),finish=True):
            stats["sum_squares"]+=float(np.sum(checked*checked,dtype=np.float64));stats["samples"]+=checked.size
            stats["peak"]=max(stats["peak"],float(np.max(np.abs(checked))))
            writer.write(checked)
    if progressive_enabled and progressive_frames!=total:raise RuntimeError("Progressive audio frame count mismatch")
    if editable and any(not valid(folder/f"stem_nature_{name}.flac",total) for name in layers):
        raise RuntimeError("Incomplete nature track")
    if pos!=total:raise RuntimeError(f"Wrong frame count {pos} != {total}")
    # Analyse short decoded windows only: bounded memory even for hour-long tracks.
    calm_opening=mood in ("deep_sleep","luxury_spa","meditation") or a.mastering in ("sleep","spa")
    def opening_review(path):
        seconds=min(60,a.seconds)
        data=subprocess.check_output(["ffmpeg","-v","error","-i",str(path),"-t",str(seconds),"-ar",str(SR),"-ac","2","-f","f32le","pipe:1"])
        x=np.frombuffer(data,dtype="<f4").reshape(-1,2)
        if not len(x) or not np.isfinite(x).all():raise RuntimeError("Invalid decoded opening")
        end=min(len(x),int(SR*min(5,a.seconds*.2)))
        peak=float(np.max(np.abs(x[:end])))
        body=x[int(len(x)*.45):int(len(x)*.85)]
        body_peak=float(np.percentile(np.abs(body),99.9)) if len(body) else peak
        peak_db=20*math.log10(max(peak,1e-10))
        relative=20*math.log10(max(peak,1e-10)/max(body_peak,1e-10))
        # Inspect the first minute in five-second windows for level progression.
        # Silence and musical breathing are not themselves defects.
        windows=[]
        for offset in range(0,len(x),5*SR):
            block=x[offset:offset+5*SR]
            rms=float(np.sqrt(np.mean(block*block,dtype=np.float64)))
            windows.append({"start_seconds":offset/SR,"rms_dbfs":round(20*math.log10(max(rms,1e-10)),2),"peak_dbfs":round(20*math.log10(max(float(np.max(np.abs(block))),1e-10)),2)})
        # Decoded peak-note screen only for the reference solo-piano path.
        # Do not treat a note emerging from silence as an automatic defect.
        peak_events=[]
        if reference_master:
            peaks=[20*math.log10(max(float(np.max(np.abs(x[i:i+SR]))),1e-10)) for i in range(0,len(x),SR)]
            # A short has a brief introduction, not a minute-long wind-down.
            # Keep the existing calm peak limits within that actual intro.
            # Whole-track true peak and sleep dynamics checks remain independent.
            opening_windows=math.ceil(end/SR) if a.seconds<=60 else None
            peak_events=opening_peak_events(peaks,opening_windows)
        passed=(peak_db<=true_peak_limit and relative<=6 and not peak_events) if reference_master else (peak_db<=-12 or (peak_db<=-6 and relative<=6))
        return {"status":"passed" if passed else "review_required","opening_seconds":end/SR,"opening_peak_dbfs":peak_db,"relative_to_body_peak_db":relative,"body_reference_percentile":99.9,"first_minute_level_windows":windows,"peak_note_events":peak_events,"peak_event_screen_seconds":end/SR if a.seconds<=60 else len(x)/SR,"scope":"Decoded peak-note and level screening; not subjective calmness"}
    opening_correction_db=0.
    opening_peak_envelopes={}
    normalization=None
    if normalize_master:
        import re
        def measure_audio(path,filters=""):
            af=(filters+"," if filters else "")+"ebur128=peak=true:framelog=verbose"
            result=subprocess.run(["ffmpeg","-hide_banner","-nostats","-v","info","-i",str(path),"-af",af,"-f","null","-"],capture_output=True,text=True)
            if result.returncode:
                detail=" ".join(result.stderr.splitlines()[-12:])[-1800:]
                raise RuntimeError(f"Mastering filter failed (FFmpeg {result.returncode}): {detail}")
            summary=result.stderr.rsplit("Summary:",1)[-1]
            values=[]
            for pattern in (r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS",r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS",r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU"):
                match=re.search(pattern,summary)
                if not match:raise RuntimeError("Cannot measure loudness, peak and range")
                values.append(float(match.group(1)))
            return values
        source_lufs,source_peak,source_range=measure_audio(intermediate)
        dynamics=[]
        # Only apply progressively stronger, slow stereo-linked compression
        # when the decoded sleep master fails the range gate. Preserve fades.
        profiles=[""] if a.mastering!="sleep" or a.seconds<30 else [
            "",
            "acompressor=threshold=0.025:ratio=2:attack=120:release=1500:knee=4:detection=rms:link=maximum",
            "acompressor=threshold=0.012:ratio=3:attack=100:release=1800:knee=4:detection=rms:link=maximum",
            "acompressor=threshold=0.009:ratio=3.5:attack=35:release=1800:knee=4:detection=rms:link=maximum"]
        if expressive_subscription and a.seconds>=30:
            # Keep natural phrase dynamics. Use mild linked compression only if
            # gain-only mastering fails the existing decoded-audio safety gates.
            profiles=["",
                "acompressor=threshold=0.04:ratio=1.5:attack=45:release=1200:knee=4:detection=rms:link=maximum",
                "acompressor=threshold=0.025:ratio=2:attack=50:release=1500:knee=4:detection=rms:link=maximum"]
        accepted=False
        codec_padding_db=0.
        for profile_index,profile in enumerate(profiles):
            adjusted_lufs,adjusted_peak,_=measure_audio(intermediate,profile) if profile else (source_lufs,source_peak,source_range)
            # A fixed peak-only gain can leave sparse piano far below target.
            # Allow bounded transient control, with a profile-specific limiter.
            gain_ceiling=min(24.0 if reference_master else 12.0,pre_peak-adjusted_peak+(4.0 if a.mastering=="sleep" else 0.0))
            gain=min(gain_ceiling,target_lufs-adjusted_lufs)
            for attempt in range(4):
                filters=(profile+"," if profile else "")+master_filter_tail(gain,pre_peak,codec_padding_db)
                if opening_correction_db:
                    hold=min(5.,a.seconds*.2);tail=min(12.,a.seconds*.45)
                    filters+=f",volume='pow(10,-{opening_correction_db:.3f}*max(0,min(1,({tail:.3f}-t)/{max(.1,tail-hold):.3f}))/20)':eval=frame"
                if opening_peak_envelopes:filters+=","+opening_peak_filter(opening_peak_envelopes)
                run(["ffmpeg","-y","-loglevel","error","-i",str(intermediate),"-af",filters,*codec,str(temp)],folder/"export.log")
                out_lufs,tp,out_range=measure_audio(temp)
                opening=opening_review(temp) if calm_opening else None
                print(f"Master check {profile_index+1}.{attempt+1}: {out_lufs:.1f} LUFS, {tp:.1f} dBTP, LRA {out_range:.1f} LU, gain {gain:.2f} dB, codec padding {codec_padding_db:.2f} dB",flush=True)
                if tp<=true_peak_limit and (opening is None or opening["status"]=="passed"):
                    if a.mastering=="sleep" and not loud_min<=out_lufs<=loud_max and attempt<3:
                        corrected=min(gain_ceiling,gain+max(-4.,min(4.,target_lufs-out_lufs)))
                        if abs(corrected-gain)>.1:
                            gain=corrected
                            continue
                    break
                if opening and opening["status"]!="passed" and attempt<3:
                    for event in opening.get("peak_note_events",[]):
                        t=event["seconds"]
                        opening_peak_envelopes[t]=min(18.,opening_peak_envelopes.get(t,0.)+event["attenuation_db"])
                    if not reference_master or opening["relative_to_body_peak_db"]>6 or opening["opening_peak_dbfs"]>true_peak_limit:
                        opening_correction_db=min(18.,opening_correction_db+(max(2.,opening["relative_to_body_peak_db"]-5.) if reference_master else max(3.,opening["opening_peak_dbfs"]+13.)))
                if attempt==3:break
                if tp>true_peak_limit:
                    codec_padding_db=encoded_peak_padding(codec_padding_db,tp,true_peak_limit)
                    print(f"Codec peak recovery: next post-limiter padding {codec_padding_db:.2f} dB",flush=True)
            dynamics.append({"profile":profile_index,"decoded_lufs":out_lufs,"decoded_range_lu":out_range,"decoded_true_peak_dbtp":tp,"encoding_attempts":attempt+1,"post_limiter_padding_db":codec_padding_db})
            local_rises=[]
            if a.engine=="trained" and a.preset=="deep_sleep" and a.mastering=="sleep":
                from sleep_audio_review import inspect as review_sleep_master
                audit=review_sleep_master(temp,SR)
                local_rises=[e for e in audit["events"] if e["type"]=="abrupt_level_rise"]
                dynamics[-1]["local_level_rises"]=local_rises
                if local_rises:
                    print(f"Sleep mastering: {len(local_rises)} abrupt level rises; trying next bounded dynamics profile",flush=True)
            if tp<=true_peak_limit and (opening is None or opening["status"]=="passed") and (a.mastering!="sleep" or a.seconds<30 or (out_range<=8 and loud_min<=out_lufs<=loud_max)) and not local_rises:
                accepted=True
                break
            print(f"Sleep mastering revision {profile_index+1}: decoded {out_lufs:.1f} LUFS, {tp:.1f} dBTP, LRA {out_range:.1f} LU; revising dynamics",flush=True)
        # Last bounded repair: attenuate flagged passages with smooth gain envelopes
        # on the lossless source, then measure and normalize again before encoding.
        local_repairs=[]
        if a.engine=="trained" and a.preset=="deep_sleep" and a.mastering=="sleep" and not accepted:
            from sleep_audio_review import inspect as review_sleep_master
            envelopes=[]
            for repair in range(8):
                audit=review_sleep_master(temp,SR)
                rises=[e for e in audit["events"] if e["type"]=="abrupt_level_rise"]
                if not rises and loud_min<=out_lufs<=loud_max and tp<=true_peak_limit and (not calm_opening or opening_review(temp)["status"]=="passed"):break
                for e in rises[:64]:
                    t=float(e["seconds"]);cut=min(12.,max(3.,float(e["change_db"])-9.))
                    # The flag denotes the start of the louder one-second block.
                    # Reach full attenuation by that block, not halfway into it.
                    # Keep the preceding comparison block largely unchanged.
                    envelopes.append(f"{cut:.3f}*max(0,min(1,min((t-{t-.18:.3f})/.18,({t+3.5:.3f}-t)/2.5)))")
                if len(envelopes)>512:break
                local_filter=("volume='pow(10,-min(20,"+"+".join(envelopes)+")/20)':eval=frame") if envelopes else ""
                # Mild reference-style compression; avoid progressively crushing the decay.
                base="acompressor=threshold=0.025:ratio=2:attack=40:release=1500:knee=4:detection=rms:link=maximum"
                if expressive_subscription:base="" if repair==0 else "acompressor=threshold=0.04:ratio=1.5:attack=50:release=1500:knee=4:detection=rms:link=maximum"
                if local_filter:base=local_filter+(","+base if base else "")
                if opening_correction_db:
                    hold=min(5.,a.seconds*.2);tail=min(12.,a.seconds*.45)
                    intro=f"volume='pow(10,-{opening_correction_db:.3f}*max(0,min(1,({tail:.3f}-t)/{max(.1,tail-hold):.3f}))/20)':eval=frame"
                    base=(base+"," if base else "")+intro
                adjusted_lufs,adjusted_peak,_=measure_audio(intermediate,base)
                gain=min(24. if reference_master else 12.,target_lufs-adjusted_lufs,pre_peak-adjusted_peak+6.)
                filters=(base+"," if base else "")+master_filter_tail(gain,pre_peak,codec_padding_db)
                if opening_peak_envelopes:filters+=","+opening_peak_filter(opening_peak_envelopes)
                run(["ffmpeg","-y","-loglevel","error","-i",str(intermediate),"-af",filters,*codec,str(temp)],folder/"export.log")
                out_lufs,tp,out_range=measure_audio(temp)
                # Re-encode with gain feedback; retain the same local envelope.
                for _ in range(4):
                    if tp<=true_peak_limit and loud_min<=out_lufs<=loud_max:break
                    old_padding=codec_padding_db
                    if tp>true_peak_limit:
                        codec_padding_db=encoded_peak_padding(codec_padding_db,tp,true_peak_limit)
                        next_gain=gain
                    else:
                        correction=target_lufs-out_lufs
                        next_gain=min(24. if reference_master else 12.,pre_peak-adjusted_peak+6.,gain+max(-4.,min(4.,correction)))
                    if abs(next_gain-gain)<.1 and codec_padding_db==old_padding:break
                    gain=next_gain
                    filters=(base+"," if base else "")+master_filter_tail(gain,pre_peak,codec_padding_db)
                    if opening_peak_envelopes:filters+=","+opening_peak_filter(opening_peak_envelopes)
                    run(["ffmpeg","-y","-loglevel","error","-i",str(intermediate),"-af",filters,*codec,str(temp)],folder/"export.log")
                    out_lufs,tp,out_range=measure_audio(temp)
                after=review_sleep_master(temp,SR)
                local_repairs.append({"attempt":repair+1,"before_rises":rises,"after_events":after["events"],"lufs":out_lufs,"peak_dbtp":tp,"range_lu":out_range})
                print(f"Local sleep repair {repair+1}: {out_lufs:.1f} LUFS, {len(after['events'])} flags",flush=True)
                if not after["events"] and loud_min<=out_lufs<=loud_max and tp<=true_peak_limit and out_range<=8 and (not calm_opening or opening_review(temp)["status"]=="passed"):
                    accepted=True
                    break
        # Joint recovery: measure the corrected lossless signal BEFORE global gain,
        # then check the actual encoded opening and loudness together.
        if reference_master and calm_opening and not accepted:
            for joint_attempt in range(5):
                opening=opening_review(temp)
                if opening["status"]=="passed" and loud_min<=out_lufs<=loud_max and tp<=true_peak_limit and out_range<=8:
                    audit=review_sleep_master(temp,SR)
                    if not audit["events"]:
                        accepted=True
                        break
                for event in opening.get("peak_note_events",[]):
                    t=event["seconds"]
                    opening_peak_envelopes[t]=min(18.,opening_peak_envelopes.get(t,0.)+event["attenuation_db"])
                if opening["relative_to_body_peak_db"]>6:
                    opening_correction_db=min(18.,opening_correction_db+max(1.,opening["relative_to_body_peak_db"]-5.))
                if tp>true_peak_limit:
                    codec_padding_db=encoded_peak_padding(codec_padding_db,tp,true_peak_limit)
                hold=min(5.,a.seconds*.2);tail=min(12.,a.seconds*.45)
                intro=f"volume='pow(10,-{opening_correction_db:.3f}*max(0,min(1,({tail:.3f}-t)/{max(.1,tail-hold):.3f}))/20)':eval=frame"
                # Mild compression, then local opening correction; measure both.
                parts=["acompressor=threshold=0.04:ratio=1.5:attack=45:release=1200:knee=4:detection=rms:link=maximum",intro]
                if opening_peak_envelopes:parts.append(opening_peak_filter(opening_peak_envelopes))
                base=",".join(parts)
                adjusted_lufs,adjusted_peak,_=measure_audio(intermediate,base)
                gain=min(24.,pre_peak-adjusted_peak+8.,target_lufs-adjusted_lufs+codec_padding_db)
                for gain_attempt in range(3):
                    filters=base+","+master_filter_tail(gain,pre_peak,codec_padding_db)
                    run(["ffmpeg","-y","-loglevel","error","-i",str(intermediate),"-af",filters,*codec,str(temp)],folder/"export.log")
                    out_lufs,tp,out_range=measure_audio(temp)
                    if tp>true_peak_limit:
                        codec_padding_db=encoded_peak_padding(codec_padding_db,tp,true_peak_limit)
                    elif not loud_min<=out_lufs<=loud_max and gain_attempt<2:
                        next_gain=min(24.,pre_peak-adjusted_peak+8.,gain+max(-3.,min(3.,target_lufs-out_lufs)))
                        if abs(next_gain-gain)<.1:break
                        gain=next_gain
                    else:break
                opening=opening_review(temp)
                audit=review_sleep_master(temp,SR)
                local_repairs.append({"joint_attempt":joint_attempt+1,"opening":opening["status"],"lufs":out_lufs,"peak_dbtp":tp,"range_lu":out_range,"after_events":audit["events"]})
                print(f"Joint mastering repair {joint_attempt+1}: {out_lufs:.1f} LUFS, {tp:.1f} dBTP, opening {opening['status']}",flush=True)
                if opening["status"]=="passed" and loud_min<=out_lufs<=loud_max and tp<=true_peak_limit and out_range<=8 and not audit["events"]:
                    accepted=True
                    break
        # Short reference masters: use bounded two-pass loudness normalization
        # after opening repair, rather than repeating the same peak-limited gain.
        if reference_master and a.seconds<=60 and not accepted:
            def loudnorm_measure(path,base,target_peak):
                af=(base+"," if base else "")+f"loudnorm=I={target_lufs}:TP={target_peak}:LRA=8:print_format=json"
                proc=subprocess.run(["ffmpeg","-hide_banner","-nostats","-v","info","-i",str(path),"-af",af,"-f","null","-"],capture_output=True,text=True)
                if proc.returncode:raise RuntimeError("Shorts loudness analysis failed")
                matches=re.findall(r'\{[^{}]*"input_i"[^{}]*\}',proc.stderr,re.S)
                if not matches:raise RuntimeError("Missing Shorts loudness measurement")
                values=json.loads(matches[-1])
                for key in ("input_i","input_tp","input_lra","input_thresh","target_offset"):
                    if not math.isfinite(float(values[key])):raise RuntimeError("Non-finite Shorts loudness measurement")
                return values
            for short_repair in range(3):
                opening=opening_review(temp)
                for event in opening.get("peak_note_events",[]):
                    t=event["seconds"]
                    opening_peak_envelopes[t]=min(18.,opening_peak_envelopes.get(t,0.)+event["attenuation_db"])
                if opening["relative_to_body_peak_db"]>6:
                    opening_correction_db=min(18.,opening_correction_db+max(1.,opening["relative_to_body_peak_db"]-5.))
                hold=min(5.,a.seconds*.2);tail=min(12.,a.seconds*.45)
                intro=f"volume='pow(10,-{opening_correction_db:.3f}*max(0,min(1,({tail:.3f}-t)/{max(.1,tail-hold):.3f}))/20)':eval=frame"
                base="acompressor=threshold=0.04:ratio=1.5:attack=45:release=1200:knee=4:detection=rms:link=maximum,"+intro
                if opening_peak_envelopes:base+=","+opening_peak_filter(opening_peak_envelopes)
                target_peak=max(-5.,true_peak_limit-.8-short_repair*.5)
                vals=loudnorm_measure(intermediate,base,target_peak)
                norm=f"loudnorm=I={target_lufs}:TP={target_peak}:LRA=8:measured_I={float(vals['input_i'])}:measured_TP={float(vals['input_tp'])}:measured_LRA={float(vals['input_lra'])}:measured_thresh={float(vals['input_thresh'])}:offset={float(vals['target_offset'])}:linear=true:print_format=summary"
                filters=base+","+norm+",aresample=48000"
                run(["ffmpeg","-y","-loglevel","error","-i",str(intermediate),"-af",filters,*codec,str(temp)],folder/"export.log")
                out_lufs,tp,out_range=measure_audio(temp)
                opening=opening_review(temp)
                audit=review_sleep_master(temp,SR)
                local_repairs.append({"shorts_two_pass":short_repair+1,"lufs":out_lufs,"peak_dbtp":tp,"range_lu":out_range,"opening":opening["status"],"after_events":audit["events"]})
                print(f"Shorts two-pass repair {short_repair+1}: {out_lufs:.1f} LUFS, {tp:.1f} dBTP, opening {opening['status']}",flush=True)
                if opening["status"]=="passed" and loud_min<=out_lufs<=loud_max and tp<=true_peak_limit and out_range<=8 and not audit["events"]:
                    accepted=True
                    break
        # For short masters, independently control the intro and body after
        # normalization. Raising the body rather than the intro resolves the
        # competing peak/loudness objectives without changing the score.
        if reference_master and a.seconds<=60 and not accepted:
            repaired=folder/"shorts_balanced.part.flac"
            run(["ffmpeg","-y","-loglevel","error","-i",str(temp),"-c:a","flac",str(repaired)],folder/"export.log")
            cuts={}
            body_gain=0.
            intro_cut=0.
            for balance_attempt in range(6):
                opening=opening_review(temp)
                for event in opening.get("peak_note_events",[]):
                    t=event["seconds"]
                    cuts[t]=min(18.,cuts.get(t,0.)+event["attenuation_db"])
                if opening["relative_to_body_peak_db"]>6:
                    intro_cut=min(12.,intro_cut+opening["relative_to_body_peak_db"]-5.)
                body_gain=max(-3.,min(10.,body_gain+max(-2.,min(3.,target_lufs-out_lufs))))
                # Smooth body gain after the protected first five seconds.
                start=min(5.,a.seconds*.2)
                ramp=min(5.,a.seconds*.2)
                terms=[f"{body_gain:.3f}*max(0,min(1,(t-{start:.3f})/{ramp:.3f}))",f"-{intro_cut:.3f}*max(0,min(1,({start+ramp:.3f}-t)/{ramp:.3f}))"]
                base="volume='pow(10,("+"+".join(terms)+")/20)':eval=frame"
                if cuts:base+=","+opening_peak_filter(cuts)
                filters=base+","+master_filter_tail(0.,pre_peak,codec_padding_db)
                run(["ffmpeg","-y","-loglevel","error","-i",str(repaired),"-af",filters,*codec,str(temp)],folder/"export.log")
                out_lufs,tp,out_range=measure_audio(temp)
                opening=opening_review(temp)
                audit=review_sleep_master(temp,SR)
                local_repairs.append({"shorts_body_balance":balance_attempt+1,"body_gain_db":body_gain,"lufs":out_lufs,"peak_dbtp":tp,"opening":opening["status"],"after_events":audit["events"]})
                print(f"Shorts body balance {balance_attempt+1}: {out_lufs:.1f} LUFS, {tp:.1f} dBTP, opening {opening['status']}",flush=True)
                if opening["status"]=="passed" and loud_min<=out_lufs<=loud_max and tp<=true_peak_limit and out_range<=8 and not audit["events"]:
                    accepted=True
                    break
                if tp>true_peak_limit:codec_padding_db=encoded_peak_padding(codec_padding_db,tp,true_peak_limit)
            repaired.unlink(missing_ok=True)
        if tp>true_peak_limit:raise RuntimeError(f"Encoded audio exceeds true-peak ceiling after bounded post-limiter retries: {tp:.1f} dBTP (limit {true_peak_limit:.1f}); lossless source retained")
        normalization={"target_lufs":target_lufs,"input_lufs":source_lufs,"input_true_peak_dbtp":source_peak,"input_range_lu":source_range,"applied_gain_db":gain,"pre_encode_true_peak_budget_dbtp":pre_peak-codec_padding_db,"post_limiter_padding_db":codec_padding_db,"peak_constrained":gain<(target_lufs-adjusted_lufs)-0.05,"verified_true_peak_dbtp":tp,"limiter_oversampling":4,"encoding_attempts":sum(x["encoding_attempts"] for x in dynamics),"dynamics_revisions":dynamics,"local_repairs":local_repairs,"dynamics_gate_passed":accepted}
        # Retain lossless source until final release succeeds, for diagnosis/resume.
    # Verify the encoded audio by decoding it in bounded blocks; never load an hour into RAM.
    decoded_frames=0; decoded_peak=0.0; decoded_energy=0.0; quiet_run=0; longest_quiet=0
    # Compact one-second spectral fingerprints, for screening repeated rendered passages.
    # Use only analysis copies; never resample or alter the master audio.
    fingerprints=[]
    bands=np.geomspace(60,16000,33)
    frequencies=np.fft.rfftfreq(SR,1/SR)
    band_edges=np.searchsorted(frequencies,bands)
    window=np.hanning(SR).astype(np.float32)
    # Stream AAC decoding directly into validation to avoid a huge PCM scratch file.
    @contextmanager
    def decoded_audio():
        if a.format!="m4a":
            with sf.SoundFile(temp) as check:
                if check.samplerate!=SR or check.channels!=2:raise RuntimeError("Incorrect export sample rate or channels")
                if a.format in ("flac","wav") and check.subtype!="PCM_24":raise RuntimeError("Incorrect lossless export precision")
                yield check.blocks(blocksize=SR,dtype="float32",always_2d=True)
            return
        info=json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","a:0","-show_entries","stream=codec_name,sample_rate,channels","-of","json",str(temp)]))["streams"][0]
        if info["codec_name"]!="aac" or int(info["sample_rate"])!=SR or info["channels"]!=2:raise RuntimeError("Incorrect AAC export format")
        with (folder/"export.log").open("ab") as log:
            proc=subprocess.Popen(["ffmpeg","-v","error","-i",str(temp),"-map","0:a:0","-f","f32le","-c:a","pcm_f32le","pipe:1"],stdout=subprocess.PIPE,stderr=log)
            def blocks():
                while True:
                    raw=proc.stdout.read(SR*8)
                    if not raw:break
                    if len(raw)%8:raise RuntimeError("Truncated PCM frame")
                    yield np.frombuffer(raw,dtype="<f4").reshape(-1,2)
            try:
                yield blocks()
                if proc.wait()!=0:raise RuntimeError("AAC decoding failed")
            finally:
                if proc.poll() is None:proc.kill();proc.wait()
                proc.stdout.close()
    with decoded_audio() as blocks:
        for block in blocks:
            if not np.isfinite(block).all():raise RuntimeError("Non-finite decoded samples")
            decoded_frames+=len(block)
            energy=float(np.sum(block*block,dtype=np.float64))
            decoded_energy+=energy
            if len(block)==SR:
                mono=block.mean(axis=1)
                spectrum=np.abs(np.fft.rfft(mono*window))**2
                features=np.array([np.log1p(spectrum[l:r].sum()) for l,r in zip(band_edges[:-1],band_edges[1:])],dtype=np.float32)
                fingerprints.append(features)
            decoded_peak=max(decoded_peak,float(np.max(np.abs(block))))
            if energy/max(1,block.size)<1e-8:
                quiet_run+=len(block);longest_quiet=max(longest_quiet,quiet_run)
            else:quiet_run=0
    tolerance=SR//10 if a.format in ("mp3","m4a") else 0
    if abs(decoded_frames-total)>tolerance:raise RuntimeError("Encoded duration does not match request")
    rms=math.sqrt(decoded_energy/max(1,decoded_frames*2))
    if rms<1e-5 or decoded_peak<1e-5:raise RuntimeError("Export is effectively silent")
    if decoded_peak>=.999:raise RuntimeError("Export reaches digital clipping threshold")
    quality={"status":"technical_checks_passed","decoded_seconds":decoded_frames/SR,"sample_rate":SR,"channels":2,"checkpoint_bits":24 if mood else None,"rms_dbfs":20*math.log10(max(rms,1e-12)),"sample_peak_dbfs":20*math.log10(max(decoded_peak,1e-12)),"longest_very_quiet_seconds":longest_quiet/SR,"warnings":[]}
    # Measure the actual encoded output with FFmpeg's EBU R128 implementation.
    # No gain changes or additional lossy encoding are applied in this pass.
    if normalize_master:
        # The final accepted encoded file was already measured, and has not
        # been modified since. Reuse its actual decoded EBU R128 measurements.
        quality["loudness"]={"method":"FFmpeg EBU R128 decoded output (final mastering pass)","integrated_lufs":out_lufs,"range_lu":out_range,"true_peak_dbtp":tp,"status":"measured" if all(math.isfinite(z) for z in (out_lufs,out_range,tp)) else "unavailable"}
        if quality["loudness"]["status"]!="measured":quality["warnings"].append("Integrated loudness or true peak could not be measured.")
        elif tp>-1:quality["warnings"].append("Decoded true peak exceeds -1 dBTP; review before publishing.")
        print("PERF reused final encoded loudness verification",flush=True)
    else:
        measurement=subprocess.run(["ffmpeg","-hide_banner","-nostats","-v","info","-i",str(temp),"-af","ebur128=peak=true:framelog=verbose","-f","null","-"],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
        import re
        summary=measurement.stderr.rsplit("Summary:",1)[-1]
        def metric(pattern):
            match=re.search(pattern,summary)
            if not match:return None
            value=float(match.group(1))
            return value if math.isfinite(value) else None
        quality["loudness"]={"method":"FFmpeg EBU R128 decoded output","integrated_lufs":metric(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS"),"range_lu":metric(r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU"),"true_peak_dbtp":metric(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS"),"status":"measured" if measurement.returncode==0 else "unavailable"}
        if measurement.returncode!=0 or quality["loudness"]["integrated_lufs"] is None or quality["loudness"]["true_peak_dbtp"] is None:
            quality["loudness"]["status"]="unavailable"
            quality["warnings"].append("Integrated loudness or true peak could not be measured.")
        elif quality["loudness"]["true_peak_dbtp"]>-1:
            quality["warnings"].append("Decoded true peak exceeds -1 dBTP; review before publishing.")
    # Compare 12-second spectral-change sequences at least 24 seconds apart.
    # Centring each band reduces false matches from constant instrumentation.
    # Report a heuristic signal only; repeating nature, chords and timbre can be intentional.
    matches=[]; comparisons=0; max_similarity=None; stride=6
    if len(fingerprints)>=36:
        features=np.asarray(fingerprints,dtype=np.float32)
        changes=np.diff(features,axis=0)
        windows=[]; times=[]
        stride=max(6,6*math.ceil(len(changes)/3600))
        for start in range(0,len(changes)-11,stride):
            vector=changes[start:start+12].reshape(-1)
            norm=float(np.linalg.norm(vector))
            if norm>.1:
                windows.append(vector/norm);times.append(start)
        if windows:
            matrix=np.asarray(windows,dtype=np.float32)
            times=np.asarray(times)
            for start in range(0,len(matrix),128):
                scores=matrix[start:start+128]@matrix.T
                eligible=times[None,:]>=times[start:start+128,None]+24
                comparisons+=int(eligible.sum())
                if not eligible.any():continue
                scores[~eligible]=-2
                best=np.argmax(scores,axis=1)
                for i,j in enumerate(best):
                    score=float(scores[i,j])
                    if score< -1:continue
                    max_similarity=score if max_similarity is None else max(max_similarity,score)
                    if score>=.92:matches.append((score,int(times[start+i]),int(times[j])))
    matches.sort(reverse=True)
    quality["audio_repetition"]={"method":"12-second log-spectral change cosine similarity","scan_stride_seconds":stride,"comparisons":comparisons,"max_similarity":max_similarity,"candidate_matches":len(matches),"examples":[{"first_seconds":a,"second_seconds":b,"similarity":round(score,4)} for score,a,b in matches[:5]],"scope":"Heuristic on final decoded audio; longer tracks use wider scan intervals, which can miss repetitions. Not proof of duplicate passages or artistic quality."}
    if matches and mood and a.composition=="independent":quality["warnings"].append("Audio analysis found similar spectral-change passages; listen at the reported timestamps.")
    quality["instrument_coverage"]={name:sum(int(x.get("instrument_events",{}).get(name,0)>0) for k,x in state["sections"].items() if k.startswith(f"{v}:")) for name in (instruments.split(",") if instruments else [])}
    quality["opening_arrangement"]=state["sections"].get(f"{v}:0",{}).get("opening",{})
    quality["render_review"]={k:x.get("audio_review",{}) for k,x in state["sections"].items() if k.startswith(f"{v}:")}
    if any(x.get("status")=="review_required" for x in quality["render_review"].values()):
        quality["warnings"].append("Automated render review found remaining musical concerns; audition before publication.")
    quality["individual_track_diagnostics"]={k:x.get("track_quality",{}) for k,x in state["sections"].items() if k.startswith(f"{v}:")}
    quality["recorded_layers"]={"bansuri":"original-pitch recorded excerpts; repetition possible" if instruments and "bansuri" in instruments.split(",") else None,"nature":"crossfaded real recordings with varied starting phase; no synthetic amplitude modulation" if layers else None}
    quality["tuning"]={"mode":a.tuning,"pitch_ratio":pitch_ratio,"nominal_a4_hz":440*pitch_ratio if mood else None,"nominal_c5_hz":440*2**(3/12)*pitch_ratio if mood else None,"scope":"Instrument mix only; recorded sources may deviate from concert pitch. Nature sounds unchanged."}
    quality["export"]={"format":a.format,"codec":"AAC-LC" if a.format=="m4a" else a.format.upper(),"encoding_mode":("vbr" if a.aac_mode=="vbr" else "target_bitrate") if a.format=="m4a" else "standard","vbr_quality":1.5 if a.format=="m4a" and a.aac_mode=="vbr" else None,"target_kbps":(192 if a.aac_mode=="balanced" else 256) if a.format=="m4a" and a.aac_mode!="vbr" else 320 if a.format=="mp3" else None,"file_bytes":temp.stat().st_size,"average_file_kbps":temp.stat().st_size*8/(a.seconds*1000)}
    if eq_enabled:
        for index,label in enumerate(("input_band_energy","output_band_energy")):
            eq_report[label]={"band_hz":[200,500],"estimated_fraction":float(diagnostic_energy[index,0]/max(diagnostic_energy[index,1],1e-12))}
        if eq_report["output_band_energy"]["estimated_fraction"]>.65:
            quality["warnings"].append("Persistent low-mid tonal concentration: audition individual instruments; not proof of noise.")
        eq_report["bands"]=[{k:b[k] for k in ("name","hz","max_cut_db","max_applied_cut_db")} for b in eq_bands]
    quality["progressive_audio_review"]=progressive_report
    if reference_master:quality["reference_acoustic_targets"]={"warmth_band_hz":[60,250],"warmth_fraction_target":.35,"stereo_correlation_target":.29,"channel_imbalance_target_db":.03,"opening":"gentle first minute, original melody, smooth gain progression","scope":"Guidance, not hard gates; actual decoded stereo and tonal measurements required"}
    quality["equalisation"]=eq_report
    quality["mastering"]={"profile":a.mastering,"gain_db":master_gain,"sample_ceiling_dbfs":peak_ceiling,"fade_in_seconds":fade_in,"fade_out_seconds":fade_out,"scope":"Gain, soft sample peak shaping and fades; YouTube additionally uses peak-constrained constant-gain normalization; YouTube uses 4x oversampled limiting and decoded peak verification."}
    if normalization is not None:
        quality["normalization"]=normalization
        if normalization["peak_constrained"]:quality["warnings"].append("Loudness target limited by peak headroom or maximum gain; dynamics preserved.")
    quality["seed_variation"]=musical_v
    quality["composition_seed"]=creative_seed if a.engine in ("fast","studio","trained") else None
    quality["stems"]={"available":[p.name for p in sorted(folder.glob("stem_*.flac"))],"scope":"Individual instrument and nature tracks before shared mastering. Nature tracks include their original layer gain and timing."}
    quality["nature_layers_db"]=layers
    quality["nature_recordings"]=json.loads(os.environ.get("AURALUNA_NATURE_SELECTION","{}"))
    quality["nature_mix_normalization"]=layer_scale
    quality["nature_automix"]=nature_mixer.report() if auto_nature else {"enabled":False}
    quality["production_polish"]={"enabled":os.environ.get("AURALUNA_ACOUSTIC_ENHANCER","auto")=="auto","nature_processing":"DC removal, optional 20 Hz rumble filter and seamless loop; no speech noise gate","final_mix_processing":"Existing profile-specific mastering and decoded peak verification; no blanket speech enhancement"}
    if longest_quiet>20*SR:quality["warnings"].append("Extended quiet passage; listen to verify it is intentional.")
    if stats["limited_samples"]>stats["samples"]*.01:quality["warnings"].append("Frequent peak limiting; review dynamics.")
    similarities=[x["similarity"] for k,x in state["sections"].items() if k.startswith(f"{v}:") and x.get("similarity") is not None]
    quality["composition_analysis"]={"method":"MIDI upper-voice interval 4-gram weighted Jaccard (heuristic)","sections":count,"max_similarity":max(similarities,default=None),"comparisons_available":len(similarities),"scope":"MIDI only; does not measure recorded phrases, nature loops or perceived audio repetition"}
    if a.engine in ("fast","studio","trained") and a.composition=="independent" and any(x>.85 for x in similarities):quality["warnings"].append("Some MIDI sections remain highly similar; audition for repetition.")
    if ai_score is not None:
        quality["ai_composer"]={"score":ai_score,"bpm":a.bpm,"mastering":a.mastering,"tuning":a.tuning,"playback_speed":1.0,"quality_scope":"Technical analysis and peak-constrained mastering; subjective listening not performed."}
        if quality["loudness"]["status"]!="measured" or quality["loudness"]["true_peak_dbtp"]>true_peak_limit:raise RuntimeError("AI master failed decoded loudness or true peak verification")
        if longest_quiet>20*SR:raise RuntimeError("AI master contains extended very quiet passage; revise composition")
        if any(value==0 for value in quality["instrument_coverage"].values()):raise RuntimeError("AI master missing selected instrument")
    # Release gate checks the decoded delivery file, not the unencoded master.
    quality["opening_audio_review"]=opening_review(temp) if calm_opening else {"status":"not_applicable"}
    quality["opening_audio_review"]["correction_db"]=opening_correction_db
    failures=[]
    if quality["opening_audio_review"]["status"]=="review_required":failures.append("opening peak exceeds calm introduction limit")
    if a.engine=="trained" and a.preset=="deep_sleep" and instruments=="steinway_b":
        raw=subprocess.check_output(["ffmpeg","-v","error","-i",str(temp),"-t",str(min(60,a.seconds)),"-ar",str(SR),"-ac","2","-f","f32le","pipe:1"])
        decoded=np.frombuffer(raw,dtype="<f4").reshape(-1,2)
        blocks=decoded[:len(decoded)//4800*4800].reshape(-1,4800,2)
        levels=np.sqrt(np.mean(blocks**2,axis=(1,2)))
        hits=np.flatnonzero(levels>max(float(levels.max())*.04,10**(-55/20))) if len(levels) else []
        onset=float(hits[0])*.1 if len(hits) else None
        quality["opening_audio_review"]["peak_note_corrections_db"]=opening_peak_envelopes
        quality["opening_audio_review"]["decoded_activity_onset_seconds"]=onset
        quality["opening_audio_review"]["first_minute_diagnostics"]={"seconds":len(decoded)/SR,"peak_dbfs":20*math.log10(max(float(np.max(np.abs(decoded))),1e-12)),"rms_dbfs":20*math.log10(max(float(np.sqrt(np.mean(decoded**2,dtype=np.float64))),1e-12)),"scope":"Decoded opening peak and RMS, not listening approval"}
        if onset is None or onset>2.0:failures.append("delayed decoded piano opening")
    if a.engine=="trained" and a.preset=="deep_sleep":
        from sleep_audio_review import inspect as inspect_sleep_audio
        sleep_review=inspect_sleep_audio(temp,SR)
        quality["sleep_audio_review"]=sleep_review
        if abs(sleep_review["seconds"]-a.seconds)>.25:
            failures.append("decoded sleep duration mismatch")
        if sleep_review["events"]:
            kinds=sorted({e["type"] for e in sleep_review["events"]})
            failures.append("sleep audio review: "+", ".join(kinds))
        if not 56<=(a.bpm or 60)<=64:
            failures.append("wind-down tempo outside 56–64 BPM reference policy")
        if a.seconds>=3600 and temp.stat().st_size>=100_000_000:
            failures.append("one-hour delivery exceeds 100 MB target")
    loud=quality["loudness"]
    if loud["status"]!="measured":failures.append("decoded loudness unavailable")
    elif loud["true_peak_dbtp"]>true_peak_limit:failures.append("true peak exceeds delivery limit")
    if longest_quiet>20*SR:failures.append("extended near-silence")
    if any(value==0 for value in quality["instrument_coverage"].values()):failures.append("missing instrument")
    for key,review in quality["render_review"].items():
        if review.get("status")!="heuristic_checks_passed":failures.append("section "+key+": "+("; ".join(review.get("concerns",[])) or "missing successful review"))
    if mood and len(quality["render_review"])!=count:failures.append("missing section review")
    if stats["limited_samples"]>stats["samples"]*.01:failures.append("frequent peak limiting")
    if a.mastering=="sleep" and loud["status"]=="measured":
        if not loud_min<=loud["integrated_lufs"]<=loud_max:failures.append(f"master loudness outside delivery tolerance: {loud['integrated_lufs']:.1f} LUFS (expected {loud_min} to {loud_max})")
        if reference_master:
            quality["reference_mastering"]={"target_lufs":-16.0,"true_peak_ceiling_dbtp":-1.2,"target_range_lu":6.4,"measured_lufs":loud["integrated_lufs"],"measured_true_peak_dbtp":loud["true_peak_dbtp"],"measured_range_lu":loud.get("range_lu"),"scope":"Reference targets; natural dynamics take priority over artificially forcing LRA or peak"}
            if loud.get("range_lu") is not None and abs(loud["range_lu"]-preferred_range)>.5:quality["warnings"].append("Reference LRA differs from 6.4 LU; natural dynamics preserved.")
        if loud.get("range_lu") is None:failures.append("loudness range unavailable")
        elif a.seconds>=30 and loud["range_lu"]>14:failures.append("excessive sleep loudness range")
        elif a.seconds>=30 and loud["range_lu"]>8:quality["warnings"].append("Sleep loudness range exceeds preferred 8 LU target after bounded mastering revisions")
    if ai_score is not None and isinstance(ai_score.get("promptConstraints"),dict):
        constraints=ai_score["promptConstraints"]
        actual=set(quality["instrument_coverage"])|set(layers)
        missing=sorted(set(constraints.get("required",[]))-actual)
        forbidden=sorted(set(constraints.get("excluded",[]))&actual)
        tempo_ok=constraints.get("exactBpm") is None or constraints["exactBpm"]==a.bpm
        requested_range=constraints.get("bpmRange")
        if requested_range is not None:
            tempo_ok=tempo_ok and isinstance(requested_range,list) and len(requested_range)==2 and a.bpm is not None and requested_range[0]<=a.bpm<=requested_range[1]

        quality["prompt_compliance"]={"status":"passed" if not missing and not forbidden and tempo_ok else "failed","required":constraints.get("required",[]),"excluded":constraints.get("excluded",[]),"rendered_sources":sorted(actual),"missing":missing,"forbidden":forbidden,"planned_bpm":a.bpm,"tempo_constraint_met":tempo_ok,"requested_bpm_range":requested_range,"scope":"Literal prompt constraints checked against renderer manifest and configured tempo, not acoustic recognition"}
        if missing or forbidden or not tempo_ok:failures.append("explicit prompt constraints not met")
    elif ai_score is not None:
        quality["prompt_compliance"]={"status":"not_available","scope":"Worker did not provide explicit prompt constraints"}
    quality["release_verification"]={"status":"rejected" if failures else "verified","checks":"decoded duration, loudness, true peak, silence, source licence policy, instrument coverage and render review","failures":failures,"artistic_listening":"not performed","policy_revision":2}
    if failures:
        (folder/"quality_rejected.json").write_text(json.dumps(quality,indent=2))
        temp.unlink(missing_ok=True)
        raise RuntimeError("Quality release rejected: "+"; ".join(failures))
    os.replace(temp,final)
    intermediate.unlink(missing_ok=True)
    (folder/"licences.json").write_text(json.dumps(approved_licences,indent=2))
    quality["source_licence_policy"]={"status":"passed","policy":"CC0 or public domain only","scope":"Declared source records; not independent copyright or model-rights clearance"}
    done.write_text(json.dumps({"engine":a.engine if mood else "nature","composition":a.composition if mood and a.engine in ("fast","studio","trained") else None,"seconds":a.seconds,"sample_rate":SR,"file":final.name,"quality":quality,"licence_note":"Selected source records passed CC0/public-domain policy; model output rights and copyright claims are not guaranteed."},indent=2))
    for section in folder.glob("section_*.flac"):section.unlink()
    print(f"PERF final mix and export: {time.monotonic()-export_started:.1f}s",flush=True)
    print("COMPLETE:",final,flush=True)
print("ALL VARIATIONS COMPLETE",flush=True)
