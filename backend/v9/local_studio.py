"""Local CPU neural studio. No cloud compute, shell input or public listener."""
import hashlib, json, os, secrets, subprocess, sys, threading, uuid, webbrowser, time, re, math, shutil, tempfile
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit
from request import normalize, command

HOME=Path.home()/".auraluna"
ROOT=HOME/"production"
ENGINE=Path(__file__).resolve().parent
TOKEN=secrets.token_urlsafe(32)
LOCK=threading.Lock()
STATE={"state":"IDLE"}
PROCESS=None
PORT=8765
ORIGIN=f"http://127.0.0.1:{PORT}"
def setup():
    config=json.loads((HOME/"config.json").read_text())
    weights=Path(config["weights"]).expanduser().resolve()
    assets=Path(config["assets"]).expanduser().resolve()
    source=HOME/"skytnt-source"
    assert (source/"app.py").is_file(), "SkyTNT source missing"
    assert weights.is_file() and (weights.parent/"config.json").is_file(), "Model missing"
    assert (assets/"expansion-index.json").is_file(), "Acoustic expansion missing"
    manifest=json.loads((weights.parent/"manifest.json").read_text())
    row=next(x for x in manifest["files"] if x["name"]==weights.name)
    with weights.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=row["sha256"]:raise RuntimeError("Model checksum mismatch")
    for n in ("models","instruments","nature","licenses","jobs","productions","logs"):
        (ROOT/n).mkdir(parents=True,exist_ok=True)
    return dict(os.environ,AURALUNA_ROOT=str(ROOT),AURALUNA_EXPANSION=str(assets),AURALUNA_ACOUSTIC_V2=str(assets),AURALUNA_SKYTNT_SOURCE=str(source),AURALUNA_SKYTNT_WEIGHTS=str(weights),CUDA_VISIBLE_DEVICES="",OMP_NUM_THREADS="4",AURALUNA_LOCAL_REUSE="1",AURALUNA_SAMPLE_CACHE=str(ROOT/"sample-cache-v1"),PYTHONUNBUFFERED="1")
ENV=None
def job_folder():
    return ROOT/"jobs"/STATE["job"]/"variation_1"
def library_entry(job):
    if not re.fullmatch(r"[A-Za-z0-9]{1,48}",job):return None
    folder=ROOT/"jobs"/job/"variation_1"
    audio=folder/"music.m4a"
    try:
        report=json.loads((folder/"completed.json").read_text())
        if report["quality"]["release_verification"]["status"]!="verified" or not audio.is_file() or not audio.stat().st_size:return None
        item=dict(job=job,seconds=report["seconds"],created=audio.stat().st_mtime,bytes=audio.stat().st_size,revision=report.get("quality",{}).get("quality_revision"),nature_layers=report.get("quality",{}).get("nature_layers_db",{}))
        try:
            meta=json.loads((folder/"local_metadata.json").read_text())
            item.update(prompt=meta.get("prompt",""),elapsed=meta.get("elapsed"))
        except (OSError,ValueError):pass
        return item
    except (OSError,ValueError,KeyError,TypeError):return None

def library():
    return sorted((item for folder in (ROOT/"jobs").iterdir() if folder.is_dir() and (item:=library_entry(folder.name)) is not None),key=lambda x:x["created"],reverse=True)

NATURE_RECORDINGS={
    "rain":"e521a313e4cd15c363a7da705bb90adb608179be7234166125952c65261fee72",
    "ocean":"2b9667a0a5e5145ad01f96d6f20c44363df248c956393777c4794793fa346eae",
    "river":"faef986a4de5fe6f234b61a5565da3d08268562b5c7da3c9a5ae88dae2eac3f5",
    "forest":"700202f721d9e4b85e345a8a6334d72708d4b092a260f469e75cc5ce1f167fc6",
}

def validate_nature_layers(layers):
    if not isinstance(layers,dict) or any(k not in NATURE_RECORDINGS or type(v) not in (int,float) or not math.isfinite(v) or not -30<=v<=6 for k,v in layers.items()):
        raise ValueError("Invalid nature sound selection or volume (-30 to +6 dB)")
    return dict(layers)

def install_nature_layers(layers,repo=None,root=None):
    """Install checked-in, rights-screened source recordings without network or paid API."""
    layers=validate_nature_layers(layers)
    if not layers:return {}
    repo=Path(repo) if repo is not None else ENGINE.parents[1]
    root=Path(root) if root is not None else ROOT
    catalogue={item["id"]:item for item in json.loads((repo/"catalog"/"index.json").read_text())}
    selected={}
    for name in layers:
        identity=NATURE_RECORDINGS[name]
        item=catalogue.get(identity)
        relative="audio/"+identity+".wav"
        if not item or item.get("instrument")!=name or item.get("path")!=relative or item.get("rights_verified") is not True or item.get("technical_verified") is not True or item.get("license") not in ("CC0-1.0","Public domain") or not item.get("source"):
            raise RuntimeError("Nature recording licence or identity unavailable: "+name)
        source=repo/relative
        folder=root/"nature"/name
        folder.mkdir(parents=True,exist_ok=True)
        dest=folder/(identity+".wav")
        def matches(path):
            if not path.is_file():return False
            with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()==identity
        if not matches(dest):
            if not matches(source):raise RuntimeError("Verified local nature recording missing or invalid: "+name+". Pull the complete repository before generating.")
            with tempfile.NamedTemporaryFile(dir=folder,suffix=".tmp",delete=False) as f:
                tmp=Path(f.name)
                try:
                    with source.open("rb") as src:shutil.copyfileobj(src,f)
                    f.flush()
                    if not matches(tmp):raise RuntimeError("Nature recording copy checksum failed")
                    os.replace(tmp,dest)
                finally:tmp.unlink(missing_ok=True)
        licenses=root/"licenses"
        licenses.mkdir(parents=True,exist_ok=True)
        record=dict(item,category="nature/"+name,file=str(dest.relative_to(root)),commercial_use=True,attribution_required=False)
        license_path=licenses/(identity+".json")
        tmp=license_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record,indent=2))
        os.replace(tmp,license_path)
        selected[name]=identity
    return selected

DEFAULT_BRIEF="Warm acoustic Steinway piano for deep sleep; coherent melody, gentle consonant harmony, natural decay, soft dynamics and connected phrases."

def compile_prompt(prompt):
    if not isinstance(prompt,str) or not 1<=len(prompt.strip())<=2000:
        raise ValueError("Enter a prompt")
    if not re.search(r"sleep|bedtime|piano",prompt,re.I):
        raise ValueError("Local beta supports acoustic sleep piano")
    # Negated instrumentation is permitted; positive unsupported requests are not.
    cleaned=re.sub(r"\b(?:no|without|avoid|exclude)\b[^.!;\n]*","",prompt,flags=re.I)
    if re.search(r"\b(harp|flute|cello|guitar|bansuri|drums|vocals|singing)\b",cleaned,re.I):
        raise ValueError("Local studio supports acoustic sleep piano with optional recorded nature sounds")
    explicit=re.search(r"\b(\d{2,3})\s*bpm\b",prompt,re.I)
    soft=bool(re.search(r"\b(?:soft piano|soft acoustic piano|very soft|felt(?:-like)? piano|delicate|featherlight|ultra soft)\b",cleaned,re.I))
    bpm=int(explicit.group(1)) if explicit else 60
    if not 56<=bpm<=64:raise ValueError("Reference wind-down piano supports 56–64 BPM")
    touch="gentle"
    return {"brief":DEFAULT_BRIEF,"bpm":bpm,"touch":touch,"scope":"Local keyword controls; not a language model"}

def failure_reason(job,code):
    folder=ROOT/"jobs"/job/"variation_1"
    reports=sorted(folder.glob("section_*_rejected.json"),key=lambda p:p.stat().st_mtime,reverse=True)
    for path in [folder/"quality_rejected.json",*reports]:
        try:
            report=json.loads(path.read_text())
            reasons=report.get("release_verification",{}).get("failures") or report.get("concerns")
            if reasons:return "; ".join(map(str,reasons))[:1000]
        except (OSError,ValueError,TypeError):pass
    try:
        with (ROOT/"logs"/(job+".log")).open("rb") as f:
            f.seek(max(0,f.seek(0,2)-16000))
            lines=f.read().decode(errors="replace").splitlines()
        for line in reversed(lines):
            if line.startswith(("RuntimeError:","ValueError:","FileNotFoundError:","ModuleNotFoundError:")):
                return line[:1000]
    except OSError:pass
    return f"Neural renderer exited ({code}). See production log."

def section_progress(log):
    latest=None
    try:
        with log.open(errors="replace") as stream:
            for line in stream:
                m=re.search(r"Variation 1: section (\d+)/(\d+) saved",line)
                if m:latest=tuple(map(int,m.groups()))
    except OSError:pass
    return latest

def production_progress(log):
    """Separate master score composition from audio rendering; never report synthetic completion."""
    score=render=None
    try:
        with log.open(errors="replace") as stream:
            for line in stream:
                m=re.search(r"Master score: continuation (\d+)/(\d+) saved",line)
                if m:score=tuple(map(int,m.groups()))
                m=re.search(r"Variation 1: section (\d+)/(\d+) saved",line)
                if m:render=tuple(map(int,m.groups()))
    except OSError:pass
    if render:
        done,total=render
        return dict(phase="mastering" if done>=total else "rendering",completedSections=done,totalSections=total,progress=min(95,60+35*done/max(1,total)))
    if score:
        done,total=score
        return dict(phase="preparing audio" if done>=total else "composing",completedSections=done,totalSections=total,progress=min(60,60*done/max(1,total)))
    return dict(phase="initialising",progress=0)

MASTER_PLAN_FIELDS=("tonal_centre","harmonic_vocabulary","melodic_identity","phrase_and_rhythm","expression_and_articulation","dynamic_arc","ending")
PASSAGE_FIELDS=("role","harmonic_path","melodic_development","texture_and_dynamics","transition_in","transition_out")

def validate_master_plan(plan,spans):
    """Reject incomplete, malformed or incorrectly timed planning output."""
    if not isinstance(plan,dict) or set(plan)!=set(MASTER_PLAN_FIELDS)|{"passages"}:
        raise ValueError("Invalid master plan fields")
    def valid_text(value):
        return isinstance(value,str) and 0<len(value.strip())<=1500
    if not all(valid_text(plan[k]) for k in MASTER_PLAN_FIELDS):
        raise ValueError("Incomplete master musical identity")
    passages=plan["passages"]
    if not isinstance(passages,list) or len(passages)!=len(spans):
        raise ValueError("Master plan must cover every passage")
    start=0
    for row,span in zip(passages,spans):
        if not isinstance(row,dict) or set(row)!=set(PASSAGE_FIELDS)|{"start","end"}:
            raise ValueError("Invalid master plan passage")
        if type(row["start"]) is not int or type(row["end"]) is not int or row["start"]!=start or row["end"]!=start+span:
            raise ValueError("Master plan timeline must be contiguous")
        if not all(valid_text(row[k]) for k in PASSAGE_FIELDS):
            raise ValueError("Incomplete master plan passage")
        start+=span
    return plan

def master_planning_timeout(attempt,passage_count):
    """Bound the planning call, allowing more time for longer works and one retry."""
    return min(900,420+30*passage_count+240*(attempt-1))

def prepare_master_plan(target,r,prompt,spans,history,log_stream):
    """Use the authenticated subscription CLI to plan, before requesting notes."""
    global PROCESS
    from subscription_composer import codex_command,creative_direction,continuation_context
    import tempfile,signal
    plan_path=target.parent/"master_plan.json"
    if plan_path.exists():
        return validate_master_plan(json.loads(plan_path.read_text()),spans)
    direction=creative_direction(r["job"],1,history)
    # Legacy checkpoints may predate the planning feature. Preserve their notes
    # and explicitly ask the planner to accommodate their established identity.
    old_parts=[]
    for i in range(len(spans)):
        part=target.parent/f"continuation_{i:03d}.mid"
        if not part.exists():break
        old_parts.append(part)
    inherited=continuation_context(old_parts,300*len(old_parts),r["seconds"]) if old_parts else ""
    if old_parts:print("Master plan: adapting to existing legacy checkpoints",file=log_stream,flush=True)
    with LOCK:
        if STATE["state"]=="STOPPING":raise RuntimeError("Planning cancelled")
        STATE.update(phase="planning complete musical work",progress=2)
    fields={k:{"type":"string"} for k in MASTER_PLAN_FIELDS}
    passage_fields={k:{"type":"string"} for k in PASSAGE_FIELDS}
    passage_fields.update(start={"type":"integer"},end={"type":"integer"})
    fields["passages"]={"type":"array","items":{"type":"object","properties":passage_fields,"required":list(passage_fields),"additionalProperties":False}}
    schema={"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}
    boundaries=[{"start":sum(spans[:i]),"end":sum(spans[:i+1])} for i in range(len(spans))]
    feedback=""
    for attempt in range(1,3):
        timeout=master_planning_timeout(attempt,len(spans))
        with LOCK:
            if STATE["state"]=="STOPPING":raise RuntimeError("Planning cancelled")
            STATE.update(phase="planning complete musical work" if attempt==1 else "retrying master musical plan",planAttempt=attempt,planAttempts=2,planTimeout=timeout)
        print(f"Master planning attempt {attempt}/2; {len(spans)} passages; timeout {timeout}s",file=log_stream,flush=True)
        with tempfile.TemporaryDirectory(prefix="auraluna-plan-") as scratch:
            work=Path(scratch)
            cmd,env=codex_command(prompt,min(300,r["seconds"]),r["bpm"],work)
            (work/"schema.json").write_text(json.dumps(schema))
            # Planning is a compact outline, not note-level composition.
            # Do not change the reasoning configuration of the note composer.
            cmd[-1:-1]=["-c",'model_reasoning_effort="low"']
            cmd[-1]=f"""Act as an experienced acoustic piano composer. Create the MASTER MUSICAL PLAN before any individual notes are generated. Return only the structured plan, no MIDI events, tools or commands.
Original solo Steinway wind-down piano, total {r['seconds']} seconds, {r['bpm']} BPM. Binding reference: lyrical upper melody, gentle common-tone harmonies, 60–72 melody register, 36–48 bass, pp–mp, soft opening, natural phrase breathing, no strong climaxes or repetitive chord loops. User preference: {prompt}
Creation format: {"standalone short; establish a distinct gentle musical idea promptly, develop it within the available time, and reserve the final seconds for natural decay. Do not use a full-minute introduction or extract a clip from a longer piece." if r.get("creation_mode")=="short" else "continuous long-form work"}
Initial creative direction: {direction}
Established context from older checkpoints, if any: {inherited}
Plan one evolving musical identity, a recognisable original theme described as contour and rhythm (not copied music), tonal centre and harmonic vocabulary, long-range harmonic journey, register, rhythm, expression, dynamics and natural final release.
Create one entry for every exact time window: {json.dumps(boundaries)}. These are composition checkpoints, NOT independent songs. Give each entry a distinct musical function, harmonic path, motif development, touch and texture, and explicit entry and exit transition. Link each exit to the following entry with compatible harmony and melody. Only the actual final passage may resolve and decay; no internal fade, restart or standalone cadence. Prefer a long lyrical thought over a series of unrelated chords. Preserve a soothing sound throughout. Plan a particularly slow, sparse first minute: single soft singing tone, delayed gentle bass, held 2–4 second notes, no heavy opening chords or fast arpeggios; increase activity only gradually. Do not repeat this introductory gesture at later checkpoints. Use concise, concrete musical phrases, approximately 8–18 words per field; no explanation, no repeated descriptions, no note rows. Prior attempt feedback: {feedback or "none"}."""
            with LOCK:
                if STATE["state"]=="STOPPING":raise RuntimeError("Planning cancelled")
                PROCESS=subprocess.Popen(cmd,cwd=work,env=env,stdout=log_stream,stderr=subprocess.STDOUT,start_new_session=True)
                proc=PROCESS
            timed_out=False
            deadline=time.monotonic()+timeout
            try:
                while proc.poll() is None:
                    if time.monotonic()>=deadline:
                        timed_out=True
                        break
                    with LOCK:
                        if STATE["state"]=="STOPPING":raise RuntimeError("Planning cancelled")
                    time.sleep(.5)
            finally:
                if proc.poll() is None:
                    try:os.killpg(proc.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                    try:proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        try:os.killpg(proc.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                        proc.wait(timeout=5)
                with LOCK:
                    PROCESS=None
            with LOCK:
                if STATE["state"]=="STOPPING":raise RuntimeError("Planning cancelled")
            if timed_out:
                feedback="The previous planning call timed out. Return a minimal complete outline, not a detailed essay."
                print(f"Master plan timed out ({attempt}/2)",file=log_stream,flush=True)
                if attempt==1:continue
                raise RuntimeError("Master plan timed out after 2 bounded attempts; no paid API fallback. Check the local Codex connection and production log.")
            if proc.returncode or not (work/"score.json").is_file():
                raise RuntimeError("Codex master planning failed; see production log for authentication, allowance or CLI errors; no paid API fallback")
            try:
                plan=validate_master_plan(json.loads((work/"score.json").read_text()),spans)
            except (ValueError,TypeError) as exc:
                feedback=str(exc)
                print(f"Master plan rejected ({attempt}/2): {exc}",file=log_stream,flush=True)
                if attempt==2:raise
                continue
            tmp=plan_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(plan,ensure_ascii=False,indent=2))
            os.replace(tmp,plan_path)
            print(f"Master plan accepted: {len(spans)} linked passages covering {r['seconds']} seconds",file=log_stream,flush=True)
            with LOCK:
                for key in ("planAttempt","planAttempts","planTimeout"):STATE.pop(key,None)
            return plan

def master_passage_direction(plan,index):
    # Keep the whole work visible, with a clear focus on the current time window.
    role=("opening and actual ending" if len(plan["passages"])==1 else
          "opening only; no final resolution" if index==0 else
          "continuation and actual ending" if index==len(plan["passages"])-1 else
          "internal continuation; no new introduction or final resolution")
    return ("BINDING MASTER PLAN: "+json.dumps(plan,ensure_ascii=False,separators=(",",":"))+
            "\nCurrent passage: "+str(index+1)+"/"+str(len(plan["passages"]))+" ("+role+"). "+
            "Use its harmonic path, development and transitions. This plan overrides any generic standalone opening/ending directions except at the actual boundaries of the whole work. "+
            "Output local note times only. The established score tail takes precedence for immediate voice-leading; preserve the global tonal and melodic identity. Do not invent a new theme or key for a retry.")

def reserve_fresh_job(job):
    """Reserve a new private production directory; never overwrite an old job."""
    folder=ROOT/"jobs"/job
    folder.mkdir(parents=True,exist_ok=False)
    return folder

def recovery_diagnosis(error):
    """Classify known failures conservatively; never bypass release gates."""
    error=str(error).lower()
    blocked=("quota","rate limit","usage limit","allowance","no space left","permission denied","not signed in","login","api key","missing","not installed","no such file","checksum","modulenotfound","unauthorized")
    if any(x in error for x in blocked):return None
    if any(x in error for x in ("true-peak","true peak","mastering","encoded audio","release verification","opening peak","master loudness","delivery tolerance")):
        return "Mastering/encoding failed; retry existing score through normal release checks"
    if any(x in error for x in ("composition rejected","melody continuity","musical expression","no shorts candidate","source midi too short","master plan","composition exceeded")):
        return "Composition validation or planning failed; rebuild unfinished score using saved checkpoints"
    if any(x in error for x in ("timeout","timed out","time limit","exited","overloaded instrument","temporarily unavailable","broken pipe")):
        return "Transient production failure; retry same job with existing checkpoints"
    return None

def rebuild_rejected_composition(r,attempt):
    """Archive only the current failed production; keep all verified music intact."""
    folder=ROOT/"jobs"/r["job"]
    if library_entry(r["job"]):raise RuntimeError("Refusing to rebuild verified music")
    archive=folder/"recovery_archive"/f"attempt_{attempt}_{uuid.uuid4().hex[:8]}"
    archive.mkdir(parents=True,exist_ok=False)
    # Move the failed generation's own checkpoints, not shared assets or library jobs.
    for entry in list(folder.iterdir()):
        if entry.name=="recovery_archive":continue
        shutil.move(str(entry),str(archive/entry.name))
    r.pop("chatgpt_score",None)
    return archive

def run_with_recovery(r,prompt="",profile=None,resume=0):
    try:_recover_job(r,prompt,profile,resume)
    finally:
        with LOCK:STATE["workerActive"]=False

def _recover_job(r,prompt="",profile=None,resume=0):
    """Bounded automatic recovery, within the same explicit job only."""
    for auto_attempt in range(4):
        run_job(r,prompt,profile,resume+auto_attempt)
        with LOCK:
            if STATE.get("job")!=r["job"] or STATE.get("state")!="FAILED":return
            error=STATE.get("error","")
            diagnosis=recovery_diagnosis(error)
            if not diagnosis or auto_attempt==3:
                STATE.update(recoveryStatus="manual attention required",recoveryDiagnosis=diagnosis or "Unclassified or environment-related failure")
                return
            regenerate=auto_attempt>=1 and bool(r.get("subscription_composer")) and diagnosis.startswith(("Mastering/encoding","Composition validation")) and not (r.get("creation_mode")=="short" and "time limit" in str(error).lower())
            if r.get("creation_mode")=="short" and "time limit" in str(error).lower():
                r["recovery_feedback"]="Composition timeout; use a sparse two-hand score and complete compact output promptly."
                diagnosis="Shorts timeout; retain selected hook and retry with simplified composition"
            STATE.update(state="RUNNING",phase="analysing failure and rebuilding",recoveryStatus="automatic recovery",recoveryDiagnosis=diagnosis,recoveryAttempt=auto_attempt+1,resume=resume+auto_attempt+1)
            STATE.pop("finished",None)
            STATE.pop("error",None)
        log=ROOT/"logs"/(r["job"]+".log")
        try:
            with log.open("a") as f:print("AUTO RECOVERY: "+diagnosis,file=f,flush=True)
        except OSError:pass
        with LOCK:
            if STATE.get("state")=="STOPPING":
                STATE.update(state="CANCELLED",finished=time.monotonic(),phase="cancelled")
                return
            if regenerate:
                try:
                    archive=rebuild_rejected_composition(r,resume+auto_attempt+1)
                    STATE.update(phase="regenerating rejected music",recoveryDiagnosis="Previous score failed quality checks; creating a new original score within this job",progress=0)
                    r["recovery_feedback"]=str(error)[:1000]
                except Exception as exc:
                    STATE.update(state="FAILED",error=str(exc),finished=time.monotonic(),recoveryStatus="manual attention required")
                    return

def prepare_shorts_hook(target,r,prompt,history,log_stream):
    """One compact batch, checkpointed before developing a full score."""
    global PROCESS
    from subscription_composer import codex_command,creative_direction
    from shorts_selection import choose_hooks
    import signal
    checkpoint=target.parent/"shorts_hook.json"
    if checkpoint.exists():return json.loads(checkpoint.read_text())
    with tempfile.TemporaryDirectory(prefix="auraluna-hooks-") as scratch:
        work=Path(scratch)
        cmd,env=codex_command(prompt,5,r["bpm"],work)
        schema=json.loads((work/"schema.json").read_text())
        (work/"schema.json").write_text(json.dumps({"type":"object","properties":{"candidates":{"type":"array","items":schema,"minItems":10,"maxItems":10}},"required":["candidates"],"additionalProperties":False}))
        cmd[-1:-1]=["-c",'model_reasoning_effort="low"']
        cmd[-1]=f"""Return exactly ten independently composed original solo piano lead hooks, each 4–8 notes, lasting 2–5 seconds with first attack within 0.6 seconds. Each has a different interval contour and expressive rhythm, not transpositions. MIDI pitch 60–72, velocity 22–45, start/end seconds within 0–5. No overlapping lead notes or leaps over seven semitones. No accompaniment yet. Musical request: {prompt}. {creative_direction(r["job"],1,history)}. Return only schema data; no tools."""
        with LOCK:
            if STATE["state"]=="STOPPING":raise RuntimeError("Hook generation cancelled")
            STATE.update(phase="generating ten compact melodic hooks",progress=4)
            PROCESS=subprocess.Popen(cmd,cwd=work,env=env,stdout=log_stream,stderr=subprocess.STDOUT,start_new_session=True)
            proc=PROCESS
        deadline=time.monotonic()+120
        try:
            while proc.poll() is None:
                with LOCK:
                    if STATE["state"]=="STOPPING":raise RuntimeError("Hook generation cancelled")
                if time.monotonic()>=deadline:raise RuntimeError("Shorts hook generation time limit exceeded")
                time.sleep(.25)
            if proc.returncode:raise RuntimeError("Shorts hook composer exited; inspect local log")
            result=choose_hooks(json.loads((work/"score.json").read_text())["candidates"])
            tmp=checkpoint.with_suffix(".tmp");tmp.write_text(json.dumps(result,indent=2));os.replace(tmp,checkpoint)
            return result
        finally:
            if proc.poll() is None:
                try:os.killpg(proc.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    proc.wait(timeout=5)
            with LOCK:PROCESS=None

def run_job(r,prompt="",profile=None,resume=0):
    global PROCESS
    if r.get("recovery_feedback"):prompt=prompt+"\nPrior rejected production: "+r["recovery_feedback"]+". Compose a fresh original melody with gentler attacks, controlled dynamics and natural phrasing; preserve the requested style and duration."
    try:
        folder=ROOT/"jobs"/r["job"]
        allowed={"chatgpt_score.mid"} if r.get("chatgpt_score") and not r.get("subscription_composer") else set()
        if not folder.is_dir() or (not resume and {p.name for p in folder.iterdir()}!=allowed):
            raise RuntimeError("Fresh generation requires a new unused job directory")
        log=ROOT/"logs"/(r["job"]+".log")
        with log.open("a" if resume else "x") as f:
            if resume:print(f"RECOVER SAME COMPOSITION · {r['job']} · attempt {resume}",file=f,flush=True)
            else:print(f"NEW COMPOSITION · {r['job']} · no previous score or rendered audio reused",file=f,flush=True) if not allowed else print(f"NEW RENDER · {r['job']} · explicitly imported MIDI",file=f,flush=True)
            nature_selection=install_nature_layers(r.get("nature_layers",{}))
            if nature_selection:print("Nature recordings: "+json.dumps(nature_selection),file=f,flush=True)
            if r.get("subscription_composer"):
                from subscription_composer import codex_command,write_score,apply_melody_edits,can_revise_melody,recent_melodies,creative_direction,continuation_context,assemble_continuous_score,validate_continuation
                import tempfile
                target=ROOT/"jobs"/r["job"]/"chatgpt_score.mid"
                target.parent.mkdir(parents=True,exist_ok=True)
                if not target.exists():
                    history=recent_melodies(target)
                    print(f"Musical identity: comparing against {len(history)} earlier local scores",file=f,flush=True)
                    spans=[min(300,r["seconds"]-i) for i in range(0,r["seconds"],300)]
                    short_mode=r.get("creation_mode")=="short"
                    hook=prepare_shorts_hook(target,r,prompt,history,f) if short_mode else None
                    plan=None if short_mode else prepare_master_plan(target,r,prompt,spans,history,f)
                    if hook:
                        with LOCK:STATE.update(shortsSelection={"evaluated":hook["requested"],"eligible":hook["eligible"],"winner":hook["winner"]},phase="developing selected melodic hook",progress=15)
                    accepted_parts=[]
                    for index,span in enumerate(spans):
                        part=target if len(spans)==1 else target.parent/f"continuation_{index:03d}.mid"
                        context=continuation_context(accepted_parts,index*300,r["seconds"]) if len(spans)>1 else ""
                        if part.exists():
                            try:
                                if accepted_parts:validate_continuation(part,accepted_parts[-1],300)
                                accepted_parts.append(part)
                                continue
                            except (ValueError,OSError,EOFError):
                                part.unlink()
                        feedback=""
                        previous=None
                        for attempt in range(1,4):
                            with LOCK:
                                if STATE["state"]=="STOPPING":
                                    STATE["state"]="CANCELLED";return
                                STATE.update(phase="checking ChatGPT login",composeAttempt=attempt,composeAttempts=3,progress=3)
                            with tempfile.TemporaryDirectory(prefix="auraluna-compose-") as scratch:
                                work=Path(scratch)
                                direction=("Develop one complete original short from the selected lead hook. Preserve its first pitches and attack times, then develop related phrases with natural harmony, gentle accompaniment and a natural ending. Selected hook: "+json.dumps(hook["winner"]["notes"]) if short_mode else master_passage_direction(plan,index)+"\n"+context)
                                if r.get("creation_mode")=="short":direction+="\nStandalone original Shorts music: present a quiet distinctive melody immediately, develop a compact musical phrase within the selected duration, and finish with natural decay. Do not make an excerpt or loop. Preserve the selected reference style and its safety/quality limits."
                                if short_mode:
                                    from subscription_composer import shorts_command
                                    cmd,env=shorts_command(prompt,span,r["bpm"],work,hook["winner"],feedback=feedback,simplified=bool(resume or attempt>1))
                                else:
                                    cmd,env=codex_command(prompt+"\n"+direction,span,r["bpm"],work,feedback=feedback,previous=previous)
                                with LOCK:
                                    if STATE["state"]=="STOPPING":
                                        STATE["state"]="CANCELLED";return
                                    STATE.update(phase=f"composing passage {index+1}/{len(spans)}" if attempt==1 else f"revising passage {index+1}/{len(spans)}",progress=5+int(32*index/len(spans)))
                                    print(f"Subscription composition attempt {attempt}/3",file=f,flush=True)
                                    offset=log.stat().st_size
                                    PROCESS=subprocess.Popen(cmd,cwd=work,env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
                                deadline=time.monotonic()+(180 if short_mode else (300 if span<=60 else 600))
                                try:
                                    while PROCESS.poll() is None:
                                        if time.monotonic()>=deadline:raise RuntimeError("Codex composition exceeded its bounded time limit; no API fallback")
                                        with LOCK:
                                            if STATE["state"]=="STOPPING":break
                                        time.sleep(1)
                                    with LOCK:cancelled=STATE["state"]=="STOPPING"
                                finally:
                                    if PROCESS.poll() is None:
                                        import signal
                                        try:os.killpg(PROCESS.pid,signal.SIGTERM)
                                        except ProcessLookupError:pass
                                        try:PROCESS.wait(timeout=5)
                                        except subprocess.TimeoutExpired:
                                            try:os.killpg(PROCESS.pid,signal.SIGKILL)
                                            except ProcessLookupError:pass
                                            PROCESS.wait(timeout=5)
                                code=PROCESS.returncode
                                with LOCK:
                                    PROCESS=None
                                    if STATE["state"]=="STOPPING":
                                        STATE["state"]="CANCELLED";return
                                    STATE.update(phase="validating composition",progress=35)
                                if code or not (work/"score.json").is_file():
                                    with log.open("rb") as reader:
                                        reader.seek(max(offset,log.stat().st_size-12000))
                                        tail=reader.read().decode(errors="replace")
                                    errors=[line.strip() for line in tail.splitlines() if re.search(r"error|rate limit|usage limit|quota|allowance",line,re.I)]
                                    detail=errors[-1][:500] if errors else f"Codex exited with code {code}"
                                    raise RuntimeError("Codex failed: "+detail+"; no paid API fallback")
                                candidate=None
                                try:
                                    result=json.loads((work/"score.json").read_text())
                                    if short_mode:
                                        from subscription_composer import decode_shorts_score
                                        candidate=decode_shorts_score(result)
                                    else:
                                        candidate=apply_melody_edits(previous,result) if previous is not None else result
                                    if short_mode:
                                        from shorts_selection import verify_hook_development
                                        verify_hook_development(candidate,hook["winner"])
                                    write_score(candidate,part,span,r["bpm"],history=history if not accepted_parts else None)
                                    if accepted_parts:validate_continuation(part,accepted_parts[-1],300)
                                except (ValueError,KeyError,TypeError) as exc:
                                    if part.exists():part.unlink()
                                    feedback=str(exc)[:1200]
                                    # Only repair a structurally valid score whose sole
                                    # remaining objections are repairable melodic motifs or leaps.
                                    if not short_mode and candidate is not None and can_revise_melody(feedback):
                                        previous=candidate
                                        (target.parent/"rejected_score.json").write_text(json.dumps(candidate))
                                    else:
                                        previous=None
                                    print(f"Score rejected ({attempt}/3): {feedback}",file=f,flush=True)
                                    with LOCK:STATE.update(phase="composition rejected; revising",revisionFeedback=feedback)
                                    if attempt==3:raise RuntimeError("Composition rejected after 3 attempts: "+feedback) from exc
                                    continue
                                with LOCK:
                                    STATE.pop("revisionFeedback",None)
                                    STATE.update(phase="score accepted; preparing audio",progress=45)
                                break
                        accepted_parts.append(part)
                        print(f"Master score: continuation {index+1}/{len(spans)} saved",file=f,flush=True)
                    if len(spans)>1:assemble_continuous_score(accepted_parts,target,r["seconds"],r["bpm"])
                r["chatgpt_score"]=True
            with LOCK:
                if STATE["state"]=="STOPPING":
                    STATE["state"]="CANCELLED";return
                STATE.update(phase="rendering",progress=45 if r.get("subscription_composer") else 0)
                PROCESS=subprocess.Popen(command(r,70),env=dict(ENV,AURALUNA_NATURE_SELECTION=json.dumps(nature_selection),AURALUNA_NATURE_AUTOMIX="1" if r.get("nature_automix") else "0",AURALUNA_RESUME_ATTEMPT=str(resume),AURALUNA_CHATGPT_SCORE="1" if r.get("chatgpt_score") else "0",AURALUNA_REFERENCE_MASTER="1" if (profile or {}).get("reference_master",False) else "0",AURALUNA_SLEEP_TOUCH=(profile or {}).get("touch","gentle"),AURALUNA_SLEEP_DENOISE=(profile or {}).get("denoise","auto"),AURALUNA_SPEAKER_BALANCE=(profile or {}).get("speaker_balance","auto"),AURALUNA_ACOUSTIC_ENHANCER=(profile or {}).get("enhancer","auto"),AURALUNA_SLEEP_REVERB=(profile or {}).get("reverb","off")),stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
            code=PROCESS.wait()
        with LOCK:
            if STATE["state"]=="STOPPING":STATE["state"]="CANCELLED"
            elif code:STATE.update(state="FAILED",phase="failed",error=failure_reason(r["job"],code))
            else:
                folder=job_folder()
                report=json.loads((folder/"completed.json").read_text())
                if report["quality"]["release_verification"]["status"]!="verified" or not (folder/"music.m4a").is_file():raise RuntimeError("Release verification failed")
                try:
                    (folder/"local_metadata.json").write_text(json.dumps(dict(prompt=prompt,profile=profile,elapsed=round(time.monotonic()-STATE["started"],1))))
                except (OSError,ValueError,TypeError) as exc:print("Library metadata warning:",exc,flush=True)
                STATE.update(state="COMPLETE",phase="complete",progress=100,artisticApproval=False)
    except Exception as e:
        with LOCK:
            if STATE["state"]=="STOPPING":STATE.update(state="CANCELLED",phase="cancelled")
            else:STATE.update(state="FAILED",error=str(e),phase="failed")
    finally:
        with LOCK:
            PROCESS=None
            STATE["finished"]=time.monotonic()
HTML="""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Auraluna Local Studio</title><style>
body{background:#101014;color:#eee;font:16px system-ui;max-width:720px;margin:60px auto;padding:20px}textarea,select,button{font:inherit;border:1px solid #555;border-radius:9px;padding:12px;color:#eee;background:#202025}textarea{width:95%;min-height:100px}button{background:#a51e40;cursor:pointer;margin:12px 8px 12px 0}button:disabled{opacity:.45}pre{white-space:pre-wrap;color:#aaa;font-size:12px;max-height:220px;overflow:auto}a{color:#ff8eab}audio{width:100%}
</style><h1>Auraluna Music Studio</h1><p>Local studio · Reference wind-down piano · no paid API</p><p>Experimental Steinway deep sleep with optional recorded nature ambience. Select nature layers below; the composer writes the piano independently.</p><textarea id=p>Soft acoustic wind-down piano at 60 BPM, sparse legato notes, warm middle register, no repeating melodic hooks or metallic ringing</textarea><h2>Creation mode</h2><p><label>Choose format <select id=mode><option value=long>Long-form music</option><option value=short>Shorts music (30–60 seconds)</option></select></label></p><p id=mode-info>Generate a continuous long-form composition.</p><p><label>Duration <select id=d><option value=300>5 minutes</option><option value=1200>20 minutes (experimental)</option><option value=1800>30 minutes (experimental)</option><option value=3600>60 minutes (experimental)</option></select></label></p><p><label>Piano touch <select id=touch><option value=auto>Automatic from prompt</option><option value=gentle>Soft acoustic piano</option><option value=expressive>Natural expressive piano</option></select></label></p><p><label>Noise reduction <select id=nr><option value=auto>Automatic — preserve music</option><option value=gentle>Gentle</option><option value=off>Off — original recording</option></select></label></p><p><label>Speaker balance <select id=sb><option value=auto>Automatic left/right correction</option><option value=off>Original stereo balance</option></select></label></p><p><label>Audio Polish &amp; Clean <select id=enh><option value=auto>Automatic — clean entire production</option><option value=off>Off — original tone</option></select></label></p><p>Music-safe polishing of instrument tracks and nature ambience before final mastering. Noise reduction is separately configurable.</p><p><label>Reverb <select id=rv><option value=off>Natural dry piano</option><option value=soft>Soft room</option><option value=warm>Warm room</option></select></label></p><h2>Nature sounds</h2><p>Select one or more real nature recordings. Auraluna automatically balances them with the rendered music; leave all unchecked for piano only.</p><div id=nature-controls></div><p style="color:#aaa;font-size:13px">Automatic adaptive mixing is enabled. Manual volume adjustment is optional.</p><h2>Composer</h2><p><label>Mastering <select id=master><option value=sleep selected>Quiet relaxing piano · −25 LUFS / −8 dBTP (recommended)</option><option value=reference>Higher loudness · −16 LUFS / −1.2 dBTP (optional)</option></select></label></p><p><label>Composition source <select id=source><option value=neural>Existing trained composer</option><option value=subscription>ChatGPT Plus — automatic (Codex)</option><option value=chatgpt>Import existing MIDI (render supplied melody)</option></select></label></p><section id=subscription hidden><p>Automatic composition and local rendering. Initial Codex CLI installation and ChatGPT sign-in required. Supports 30, 45 and 60 seconds in Shorts mode, and 5, 20, 30 and 60 minutes in long-form mode. Long-form is experimental; context-aware passages extend one new master score within the current job, never repeated audio loops or saved compositions. Longer requests may use more included Codex allowance. No paid API fallback.</p><p>Subscription-only preference saved: no paid API fallback. Keep paid credit balance at zero and automatic credit reload disabled in your ChatGPT account. Billing settings are not independently verified by Auraluna.</p></section><section id=chatgpt hidden><p>Compose in your existing ChatGPT conversation, then upload its original MIDI score. No API key or additional OpenAI charges. This is a manual transfer, not a connection to your subscription.</p><button id=brief type=button>Copy ChatGPT composition request</button><p><input id=score type=file accept=".mid,.midi,audio/midi"></p><p id=score-status></p></section><button id=g>Generate New Music</button><button id=c>Stop</button><button id=resume disabled>Resume / Retry same generation</button><p>New generations create fresh compositions. Unexpected recoverable failures are analysed and retried automatically (up to three recovery attempts) using the same job checkpoints. Stop pauses production intentionally. Your verified music library is preserved.</p><p id=s>Ready</p><p id=profile></p><p id=timing aria-live="polite">Elapsed: —</p><progress id=progress max=100 value=0 style="width:100%"></progress><div id=o></div><pre id=l></pre><hr><h2>My Music Library</h2><button id=refresh>Refresh library</button><p id=library-status>Loading saved music…</p><div id=library></div><script>
const token="__TOKEN__",q=id=>document.getElementById(id);
const longDurations=q('d').innerHTML;
q('mode').onchange=()=>{const short=q('mode').value==='short';q('d').innerHTML=short?'<option value=30>30 seconds</option><option value=45>45 seconds</option><option value=60>60 seconds</option>':longDurations;q('mode-info').textContent=short?'Compose an original standalone short with a gentle immediate musical opening and natural ending. Audio only.':'Generate a continuous long-form composition.'};
async function api(path,body){let r=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json','X-Auraluna-Token':token},...(body===undefined?{}:{body:JSON.stringify(body)})});let j=await r.json();if(!r.ok)throw Error(r.status===403?'Session expired. Refresh this page to reconnect.':j.error||'Request failed');return j}
const natureOptions={rain:"Gentle rain",ocean:"Ocean waves",river:"Babbling stream",forest:"Woodland birds"};
const natureControls=q('nature-controls');
const manualLabel=document.createElement('label');const manualMix=document.createElement('input');manualMix.type='checkbox';manualMix.id='nature-manual';manualLabel.append(manualMix,' Manual volume override (optional)');natureControls.append(manualLabel);
for(const [key,name] of Object.entries(natureOptions)){
  const row=document.createElement('div');row.style.cssText='display:flex;align-items:center;gap:12px;margin:12px 0;flex-wrap:wrap';
  const label=document.createElement('label');label.style.minWidth='160px';
  const check=document.createElement('input');check.type='checkbox';check.id='nature-'+key;
  label.append(check,' '+name);
  const slider=document.createElement('input');slider.type='range';slider.min=-30;slider.max=6;slider.step=1;slider.value=-3;slider.id='volume-'+key;slider.disabled=true;slider.setAttribute('aria-label',name+' volume');slider.style.flex='1';
  const value=document.createElement('output');value.style.minWidth='48px';value.textContent='−3 dB';
  const refresh=()=>{slider.hidden=!manualMix.checked;value.hidden=!manualMix.checked;slider.disabled=!check.checked||!manualMix.checked};check.onchange=refresh;manualMix.addEventListener('change',refresh);slider.oninput=()=>{value.textContent=(Number(slider.value)>0?'+':'')+slider.value+' dB'};refresh();
  row.append(label,slider,value);natureControls.append(row);
}
function natureLayers(){return Object.fromEntries(Object.keys(natureOptions).filter(k=>q('nature-'+k).checked).map(k=>[k,manualMix.checked?Number(q('volume-'+k).value):0]))}
let last='';
async function loadLibrary(){try{const j=await api('/library');q('library-status').textContent=j.items.length+' verified saved productions';const rows=j.items.map(t=>{const row=document.createElement('section');row.style.cssText='border-bottom:1px solid #444;padding:16px 0';const h=document.createElement('strong');h.textContent=(t.seconds<=60?'Shorts · Deep Sleep Piano':'Deep Sleep Piano')+(Object.keys(t.nature_layers||{}).length?' + '+Object.keys(t.nature_layers).map(k=>natureOptions[k]||k).join(' + '):'')+' · '+fmt(t.seconds);const detail=document.createElement('p');detail.textContent=new Date(t.created*1000).toLocaleString()+' · '+(t.bytes/1e6).toFixed(1)+' MB'+(typeof t.elapsed==='number'?' · Generated in '+fmt(t.elapsed):'');const desc=document.createElement('p');desc.textContent=(t.prompt||'Previously generated music')+' · ID '+t.job;const a=document.createElement('audio');a.controls=true;a.preload='none';a.src='/audio/'+t.job;const b=document.createElement('a');b.href=a.src;b.download='auraluna-'+t.job+'.m4a';b.textContent='Download music';row.append(h,detail,desc,a,b);return row});q('library').replaceChildren(...rows)}catch(e){q('library-status').textContent=e.message}}
q('refresh').onclick=loadLibrary;
const fmt=n=>{n=Math.max(0,Math.floor(n));return [Math.floor(n/3600),Math.floor(n%3600/60),n%60].map(x=>String(x).padStart(2,'0')).join(':')};
async function poll(){try{let j=await api('/status');q('s').textContent=j.state+(j.error?' · '+j.error:'')+(j.job?' · ID '+j.job:'');q('g').disabled=!!j.workerActive||['RUNNING','STOPPING'].includes(j.state);q('c').disabled=j.state!=='RUNNING';q('resume').disabled=!!j.workerActive||!j.resumable||!['FAILED','CANCELLED'].includes(j.state);q('resume').textContent=j.state==='FAILED'?'Retry same generation':'Resume same generation';q('l').textContent=(j.recoveryDiagnosis?'Recovery: '+j.recoveryDiagnosis+'\\n':'')+(j.log||'');q('profile').textContent=j.profile?'Applied profile: '+j.profile.bpm+' BPM · '+j.profile.touch+' touch · noise reduction: '+j.profile.denoise+' · reverb: '+j.profile.reverb+' · nature: '+(Object.keys(j.profile.nature_layers||{}).map(k=>natureOptions[k]||k).join(', ')||'none')+' · '+j.profile.brief:'';q('timing').textContent='Elapsed: '+(j.elapsed==null?'—':fmt(j.elapsed))+(j.phase?' · '+j.phase:'')+(j.totalSections?' · '+j.completedSections+'/'+j.totalSections:'')+(j.composeAttempt?' · Composition attempt '+j.composeAttempt+'/'+j.composeAttempts:'')+(j.revisionFeedback?' · '+j.revisionFeedback:'');q('progress').value=j.state==='COMPLETE'?100:(j.progress||0);if(j.state==='COMPLETE'&&last!==j.job){last=j.job;let a=document.createElement('audio');a.controls=true;a.src='/audio/'+j.job;let b=document.createElement('a');b.href=a.src;b.download='auraluna-'+j.job+'.m4a';b.textContent='Download music';q('o').replaceChildren(a,b);await loadLibrary();}}catch(e){q('s').textContent=e.message}}
q('source').onchange=()=>{q('chatgpt').hidden=q('source').value!=='chatgpt';q('subscription').hidden=q('source').value!=='subscription'};
q('brief').onclick=async()=>{const brief='Create an original solo acoustic piano MIDI file for Auraluna, '+q('d').value+' seconds, 60 BPM. Follow my uploaded deep sleep piano reference: C4–C5 melodic register, C2–C3 open bass, pentatonic/modal harmony, gentle legato, slowly changing chords, soft dynamics, no repeated hooks or abrupt pitch changes, natural phrasing with breathing spaces, no strong final cadence. Keep the entire piece continuous and original, not looped. Provide a downloadable .mid file, not code alone. My musical request: '+q('p').value;try{await navigator.clipboard.writeText(brief);q('score-status').textContent='Request copied. Paste into ChatGPT.'}catch(e){q('score-status').textContent=brief}};
q('g').onclick=async()=>{q('g').disabled=true;try{const data={prompt:q('p').value,seconds:Number(q('d').value),creation_mode:q('mode').value,denoise:q('nr').value,speaker_balance:q('sb').value,enhancer:q('enh').value,reverb:q('rv').value,touch:q('touch').value,mastering:q('master').value,source:q('source').value,nature_layers:natureLayers(),nature_automix:!manualMix.checked};if(data.source==='chatgpt'){const f=q('score').files[0];if(!f||f.size>1048576)throw Error('Select a MIDI file under 1 MB');const bytes=new Uint8Array(await f.arrayBuffer());let raw='';for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192));data.midi=btoa(raw)}await api('/generate',data);q('o').replaceChildren();await poll()}catch(e){q('s').textContent=e.message;q('g').disabled=false}};
q('resume').onclick=async()=>{q('resume').disabled=true;try{await api('/resume',{});await poll()}catch(e){q('s').textContent=e.message}};
q('c').onclick=async()=>{try{await api('/stop',{});await poll()}catch(e){q('s').textContent=e.message}};
setInterval(poll,2500);poll();loadLibrary();
</script>"""
class Handler(BaseHTTPRequestHandler):
    def send_json(self,data,status=200):
        b=json.dumps(data).encode();self.send_response(status);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(b)));self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(b)
    def host_ok(self):return self.headers.get("Host")==f"127.0.0.1:{PORT}"
    def authorized(self):return self.host_ok() and secrets.compare_digest(self.headers.get("X-Auraluna-Token",""),TOKEN)
    def do_GET(self):
        if not self.host_ok():return self.send_json({"error":"Invalid host"},403)
        path=urlsplit(self.path).path
        if path=="/":
            b=HTML.replace("__TOKEN__",TOKEN).encode();self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Cache-Control","no-store");self.send_header("X-Frame-Options","DENY");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b);return
        if path.startswith("/audio/"):
            job=path.removeprefix("/audio/")
            if not library_entry(job):return self.send_json({"error":"Not available"},404)
            f=ROOT/"jobs"/job/"variation_1"/"music.m4a"
            self.send_response(200);self.send_header("Content-Type","audio/mp4");self.send_header("Content-Length",str(f.stat().st_size));self.send_header("Cross-Origin-Resource-Policy","same-origin");self.end_headers()
            import shutil
            with f.open("rb") as stream:shutil.copyfileobj(stream,self.wfile)
            return
        if not self.authorized():return self.send_json({"error":"Unauthorized"},403)
        if path=="/library":return self.send_json({"items":library()})
        if path=="/status":
            with LOCK: result={k:v for k,v in STATE.items() if k not in ("request","prompt")}
            if result.get("job"):
                log=ROOT/"logs"/(result["job"]+".log")
                if log.exists():
                    with log.open("rb") as f:f.seek(max(0,log.stat().st_size-6000));result["log"]=f.read().decode(errors="replace")
            if "started" in result:
                result["elapsed"]=round(max(0,result.get("finished",time.monotonic())-result["started"]),1)
                progress=production_progress(log)
                if result.get("state")=="RUNNING" and progress.get("phase")!="initialising":result.update(progress)
                elif "phase" not in result:result.update(progress)
            return self.send_json(result)
        self.send_json({"error":"Not found"},404)
    def do_POST(self):
        global PROCESS
        if not self.authorized() or self.headers.get("Origin")!=ORIGIN:return self.send_json({"error":"Unauthorized"},403)
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=(1500000 if self.path=="/generate" else 4096):raise ValueError("Invalid request size")
            data=json.loads(self.rfile.read(n))
            with LOCK:
                if self.path=="/shorts-feedback":
                    from shorts_selection import save_feedback
                    job=data.get("job","")
                    entry=library_entry(job)
                    if not entry or entry["seconds"]>60:return self.send_json({"error":"Choose a verified Shorts track"},400)
                    save_feedback(ROOT,job,data.get("video_id",""),data.get("metrics",{}))
                    return self.send_json({"stored":True,"source":"manual_user_supplied"},201)
                if self.path=="/stop":
                    if STATE["state"]=="RUNNING":
                        STATE["state"]="STOPPING"
                        if PROCESS:
                            import signal
                            os.killpg(PROCESS.pid,signal.SIGTERM)
                    return self.send_json(dict(STATE))
                if self.path=="/resume":
                    if STATE.get("workerActive") or PROCESS is not None or STATE["state"] not in ("FAILED","CANCELLED") or "finished" not in STATE:return self.send_json({"error":"No stopped production to resume"},409)
                    saved=STATE.get("request")
                    if not saved or saved.get("job")!=STATE.get("job") or not (ROOT/"jobs"/saved["job"]).is_dir():return self.send_json({"error":"No resumable request"},409)
                    profile=STATE["profile"];prompt=STATE["prompt"];resume=STATE.get("resume",0)+1
                    STATE.pop("finished",None);STATE.pop("error",None)
                    STATE.update(state="RUNNING",started=time.monotonic(),resume=resume,phase="recovering same generation",resumable=True,workerActive=True)
                    threading.Thread(target=run_with_recovery,args=(saved,prompt,profile,resume),daemon=True).start()
                    return self.send_json({"state":"RUNNING","job":saved["job"]},202)
                if self.path!="/generate":return self.send_json({"error":"Not found"},404)
                if STATE.get("workerActive") or PROCESS is not None or STATE["state"] in ("RUNNING","STOPPING"):return self.send_json({"error":"Production active"},409)
                prompt=data.get("prompt","")
                profile=compile_prompt(prompt)
                touch=data.get("touch","auto")
                if touch not in ("auto","gentle","expressive"):raise ValueError("Invalid piano touch")
                if touch!="auto":profile["touch"]=touch
                if touch=="gentle" and not re.search(r"\b\d{2,3}\s*bpm\b",prompt,re.I):profile["bpm"]=60
                profile.update(denoise=data.get("denoise","auto"),speaker_balance=data.get("speaker_balance","auto"),enhancer=data.get("enhancer","auto"),reverb=data.get("reverb","off"))
                if profile["enhancer"] not in ("auto","off") or profile["speaker_balance"] not in ("auto","off") or profile["denoise"] not in ("auto","gentle","off") or profile["reverb"] not in ("off","soft","warm"):raise ValueError("Invalid audio effect setting")
                if profile["touch"]=="gentle":
                    # Gentle sleep mode uses a dry, stable acoustic path.
                    profile["reverb"]="off"
                    # Keep production-wide conservative polishing and noise reduction enabled as selected.
                nature_layers=validate_nature_layers(data.get("nature_layers",{}))
                profile["nature_layers"]=nature_layers
                auto_nature=data.get("nature_automix",True)
                if type(auto_nature) is not bool:raise ValueError("Invalid automatic nature mixer setting")
                profile["nature_automix"]=auto_nature
                r=normalize(dict(engine="trained",preset="deep_sleep",bpm=profile["bpm"],instruments=["steinway_b"],nature="none",nature_layers=nature_layers,seconds=data["seconds"],format="m4a",aac_mode="balanced",mastering="sleep",variations=1,job=uuid.uuid4().hex,prompt=prompt),allow_trained_nature=True)
                mode=data.get("creation_mode","short" if r["seconds"] in (30,45,60) else "long")
                if mode not in ("short","long"):raise ValueError("Invalid creation mode")
                if mode=="short" and r["seconds"] not in (30,45,60):raise ValueError("Shorts duration must be 30, 45 or 60 seconds")
                if mode=="long" and r["seconds"] in (30,45,60):raise ValueError("Choose Shorts mode for 30–60 second music")
                r["creation_mode"]=mode
                r["nature_automix"]=auto_nature
                profile["creation_mode"]=mode
                source=data.get("source","neural")
                if source not in ("neural","chatgpt","subscription"):raise ValueError("Invalid composition source")
                mastering=data.get("mastering","sleep")
                if mastering not in ("reference","sleep"):raise ValueError("Invalid mastering profile")
                profile["reference_master"]=source in ("subscription","chatgpt") and mastering=="reference"
                if source=="subscription":
                    if r["seconds"] not in (30,45,60,300,1200,1800,3600):raise ValueError("Automatic subscription composer supports 30, 45 or 60 seconds in Shorts mode, or 5, 20, 30 or 60 minutes")
                    r["subscription_composer"]=True
                    profile["brief"]="Codex subscription composer; local acoustic rendering; "+("reference mastering −16 LUFS / −1.2 dBTP" if profile["reference_master"] else "quiet sleep mastering")
                if source=="chatgpt":
                    import base64,io,pretty_midi
                    raw=base64.b64decode(data["midi"],validate=True)
                    if len(raw)>1048576 or not raw.startswith(b"MThd"):raise ValueError("Invalid MIDI file")
                    score=pretty_midi.PrettyMIDI(io.BytesIO(raw))
                    notes=[n for t in score.instruments for n in t.notes]
                    if not notes or any(t.is_drum or t.program!=0 for t in score.instruments):raise ValueError("Upload solo acoustic piano MIDI only")
                    if len(notes)>r["seconds"]*3.5 or any(not 28<=n.pitch<=83 or n.end<=n.start for n in notes):raise ValueError("MIDI violates sleep piano register or density limits")
                    if max(n.end for n in notes)>r["seconds"]+.05 or max(n.end for n in notes)<r["seconds"]-5:raise ValueError("MIDI score must match the selected duration (last note ends within five seconds of finish)")
                    if min(n.start for n in notes)>1.5:raise ValueError("MIDI opening must begin within 1.5 seconds")
                    tempos=score.get_tempo_changes()[1]
                    if any(not 56<=b<=64 for b in tempos):raise ValueError("MIDI tempo must be 56–64 BPM")
                    r["chatgpt_score"]=True
                    profile["brief"]="Imported ChatGPT MIDI; original note performance preserved; local acoustic rendering"
                folder=reserve_fresh_job(r["job"])
                if source=="chatgpt":(folder/"chatgpt_score.mid").write_bytes(raw)
                STATE.clear();STATE.update(state="RUNNING",job=r["job"],started=time.monotonic(),seconds=r["seconds"],profile=profile,request=r,prompt=prompt,resumable=True,resume=0,workerActive=True,phase="starting new composition" if source!="chatgpt" else "starting new imported-score render")
                threading.Thread(target=run_with_recovery,args=(r,prompt,profile),daemon=True).start()
                return self.send_json(dict(STATE),202)
        except Exception as e:self.send_json({"error":str(e)},400)
if __name__=="__main__":
    ENV=setup()
    server=ThreadingHTTPServer(("127.0.0.1",PORT),Handler)
    print(ORIGIN,flush=True)
    if "--no-browser" not in sys.argv:webbrowser.open(ORIGIN)
    server.serve_forever()
