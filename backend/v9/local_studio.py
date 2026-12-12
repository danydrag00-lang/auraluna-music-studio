"""Local CPU neural studio. No cloud compute, shell input or public listener."""
import hashlib, json, os, secrets, subprocess, sys, threading, uuid, webbrowser, time, re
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

def elapsed_state(state):
    if "started" not in state:return 0.
    return max(0.,state.get("elapsedBase",0.)+state.get("finished",time.monotonic())-state["started"])

def persist_active():
    """Persist the last recoverable job locally, not its auth token."""
    if not STATE.get("job"):return
    keys=("state","job","seconds","profile","request","prompt","resumable","resume","error","phase")
    record={k:STATE[k] for k in keys if k in STATE}
    record["elapsed"]=round(elapsed_state(STATE),1)
    path=ROOT/"active_job.json"
    temp=path.with_suffix(".tmp")
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,"w") as f:
        json.dump(record,f,allow_nan=False);f.flush();os.fsync(f.fileno())
    os.replace(temp,path)

def restore_active():
    path=ROOT/"active_job.json"
    try:
        saved=json.loads(path.read_text())
        if not re.fullmatch(r"[A-Za-z0-9]{1,48}",saved["job"]) or saved["request"]["job"]!=saved["job"]:raise ValueError("Invalid saved job")
        normalize(saved["request"])
        if saved.get("state") not in ("RUNNING","STOPPING","FAILED","CANCELLED","COMPLETE"):raise ValueError("Invalid saved state")
        if saved["state"] in ("RUNNING","STOPPING"):
            saved.update(state="CANCELLED",phase="interrupted",error="Local studio restarted; resume the last accepted checkpoint")
        if saved["state"]=="COMPLETE" and not library_entry(saved["job"]):
            saved.update(state="FAILED",phase="failed",error="Saved delivery verification unavailable")
        now=time.monotonic()
        elapsed=max(0.,float(saved.pop("elapsed",0.)))
        saved.update(started=now,finished=now,elapsedBase=elapsed)
        STATE.clear();STATE.update(saved)
    except FileNotFoundError:pass
    except (OSError,ValueError,TypeError,KeyError) as exc:
        print("Saved job recovery unavailable:",exc,flush=True)

def wait_child(proc):
    """Bound cancellation for both composer and renderer process groups."""
    deadline=None
    while proc.poll() is None:
        with LOCK:stopping=STATE["state"]=="STOPPING"
        if stopping:
            import signal
            if deadline is None:deadline=time.monotonic()+5
            if time.monotonic()>=deadline:
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
        time.sleep(.25)
    return proc.returncode
def library_entry(job):
    if not re.fullmatch(r"[A-Za-z0-9]{1,48}",job):return None
    folder=ROOT/"jobs"/job/"variation_1"
    audio=folder/"music.m4a"
    try:
        report=json.loads((folder/"completed.json").read_text())
        if report["quality"]["release_verification"]["status"]!="verified" or not audio.is_file() or not audio.stat().st_size:return None
        item=dict(job=job,seconds=report["seconds"],created=audio.stat().st_mtime,bytes=audio.stat().st_size,revision=report.get("quality",{}).get("quality_revision"))
        try:
            meta=json.loads((folder/"local_metadata.json").read_text())
            item.update(prompt=meta.get("prompt",""),elapsed=meta.get("elapsed"))
        except (OSError,ValueError):pass
        return item
    except (OSError,ValueError,KeyError,TypeError):return None

def library():
    return sorted((item for folder in (ROOT/"jobs").iterdir() if folder.is_dir() and (item:=library_entry(folder.name)) is not None),key=lambda x:x["created"],reverse=True)

DEFAULT_BRIEF="Warm acoustic Steinway piano for deep sleep; coherent melody, gentle consonant harmony, natural decay, soft dynamics and connected phrases."

def compile_prompt(prompt):
    if not isinstance(prompt,str) or not 1<=len(prompt.strip())<=2000:
        raise ValueError("Enter a prompt")
    if not re.search(r"sleep|bedtime|piano",prompt,re.I):
        raise ValueError("Local beta supports acoustic sleep piano")
    # Negated instrumentation is permitted; positive unsupported requests are not.
    cleaned=re.sub(r"\b(?:no|without|avoid|exclude)\b[^.!;\n]*","",prompt,flags=re.I)
    if re.search(r"\b(harp|flute|cello|guitar|rain|ocean|forest|bansuri|drums|vocals|singing)\b",cleaned,re.I):
        raise ValueError("Local beta supports solo acoustic sleep piano only")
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
    phase=None
    authenticated=False
    try:
        with log.open(errors="replace") as stream:
            for line in stream:
                if "Subscription authenticated;" in line:authenticated=True
                if "Master composition planning" in line:phase="master composition planning"
                if "Composing continuation" in line:phase="composing"
                if "Correcting continuation" in line:phase="correcting composition"
                if "Continuous acoustic rendering:" in line:phase="continuous acoustic rendering"
                if "Quality verification:" in line:phase="quality verification"
                m=re.search(r"Master score: continuation (\d+)/(\d+) saved",line)
                if m:score=tuple(map(int,m.groups()))
                m=re.search(r"Variation 1: section (\d+)/(\d+) saved",line)
                if m:render=tuple(map(int,m.groups()))
    except OSError:pass
    if render:
        done,total=render
        return dict(phase="quality verification" if phase=="quality verification" else ("mastering" if done>=total else "rendering"),completedSections=done,totalSections=total,progress=min(95,60+35*done/max(1,total)),subscriptionAuthenticated=authenticated)
    if score:
        done,total=score
        return dict(phase=(phase if phase else ("preparing audio" if done>=total else "composing")),completedSections=done,totalSections=total,progress=min(60,60*done/max(1,total)),subscriptionAuthenticated=authenticated)
    return dict(phase=phase or "initialising",progress=0,subscriptionAuthenticated=authenticated)

def run_job(r,prompt="",profile=None,resume=0):
    global PROCESS
    try:
        log=ROOT/"logs"/(r["job"]+".log")
        with log.open("a" if resume else "w") as f:
            if r.get("continuous_subscription"):
                from long_subscription import DURATIONS
                if r["seconds"] not in DURATIONS:raise ValueError("Unsupported continuous duration")
                target=ROOT/"jobs"/r["job"]/"chatgpt_score.mid"
                with LOCK:
                    if STATE["state"]=="STOPPING":
                        STATE.update(state="CANCELLED",phase="cancelled");return
                    STATE.update(phase="master composition planning",progress=2)
                    PROCESS=subprocess.Popen([sys.executable,str(ENGINE/"long_subscription.py"),
                        "--folder",str(target.parent),"--seconds",str(r["seconds"]),
                        "--bpm",str(r["bpm"]),"--prompt",prompt],
                        env=ENV,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
                code=wait_child(PROCESS)
                with LOCK:
                    PROCESS=None
                    if STATE["state"]=="STOPPING":
                        STATE.update(state="CANCELLED",phase="cancelled");return
                if code or not target.is_file() or not (target.parent/"composition_report.json").is_file():
                    raise RuntimeError(failure_reason(r["job"],code))
                r["chatgpt_score"]=True
                with LOCK:STATE.update(phase="master score accepted; preparing acoustic timeline",progress=60)
            elif r.get("subscription_composer"):
                from subscription_composer import codex_command,write_score,apply_melody_edits
                import tempfile
                target=ROOT/"jobs"/r["job"]/"chatgpt_score.mid"
                target.parent.mkdir(parents=True,exist_ok=True)
                if not target.exists():
                    feedback=""
                    previous=None
                    for attempt in range(1,4):
                        with LOCK:
                            if STATE["state"]=="STOPPING":
                                STATE["state"]="CANCELLED";return
                            STATE.update(phase="checking ChatGPT login",composeAttempt=attempt,composeAttempts=3,progress=3)
                        with tempfile.TemporaryDirectory(prefix="auraluna-compose-") as scratch:
                            work=Path(scratch)
                            cmd,env=codex_command(prompt,r["seconds"],r["bpm"],work,feedback=feedback,previous=previous)
                            with LOCK:
                                if STATE["state"]=="STOPPING":
                                    STATE["state"]="CANCELLED";return
                                STATE.update(phase="composing" if attempt==1 else "correcting composition",progress=10)
                                print(f"Subscription composition attempt {attempt}/3",file=f,flush=True)
                                offset=log.stat().st_size
                                PROCESS=subprocess.Popen(cmd,cwd=work,env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
                            deadline=time.monotonic()+300
                            try:
                                while PROCESS.poll() is None:
                                    if time.monotonic()>=deadline:raise RuntimeError("Codex composition timed out after 5 minutes; no API fallback")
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
                                candidate=apply_melody_edits(previous,result) if previous is not None else result
                                write_score(candidate,target,r["seconds"],r["bpm"])
                            except (ValueError,KeyError,TypeError) as exc:
                                feedback=str(exc)[:1200]
                                # Only repair a structurally valid score whose sole
                                # remaining objection is a repeated melodic motif.
                                if candidate is not None and feedback.startswith("Melody continuity: Repeated same-pitch") and ";" not in feedback:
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
                r["chatgpt_score"]=True
            with LOCK:
                if STATE["state"]=="STOPPING":
                    STATE["state"]="CANCELLED";return
                STATE.update(phase="rendering",progress=45 if r.get("subscription_composer") else 0)
                PROCESS=subprocess.Popen(command(r,70),env=dict(ENV,AURALUNA_RESUME_ATTEMPT=str(resume),AURALUNA_CHATGPT_SCORE="1" if r.get("chatgpt_score") else "0",AURALUNA_CONTINUOUS_SUBSCRIPTION="1" if r.get("continuous_subscription") else "0",AURALUNA_SLEEP_TOUCH=(profile or {}).get("touch","gentle"),AURALUNA_SLEEP_DENOISE=(profile or {}).get("denoise","off"),AURALUNA_SLEEP_REVERB=(profile or {}).get("reverb","off")),stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
            code=wait_child(PROCESS)
        with LOCK:
            if STATE["state"]=="STOPPING":STATE["state"]="CANCELLED"
            elif code:STATE.update(state="FAILED",phase="failed",error=failure_reason(r["job"],code))
            else:
                folder=job_folder()
                report=json.loads((folder/"completed.json").read_text())
                if report["quality"]["release_verification"]["status"]!="verified" or not (folder/"music.m4a").is_file():raise RuntimeError("Release verification failed")
                try:
                    (folder/"local_metadata.json").write_text(json.dumps(dict(prompt=prompt,profile=profile,elapsed=round(elapsed_state(STATE),1))))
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
            try:persist_active()
            except (OSError,ValueError,TypeError) as exc:print("Job checkpoint metadata error:",exc,flush=True)
def launch_job(request,prompt,profile,resume=0):
    try:
        persist_active()
        threading.Thread(target=run_job,args=(request,prompt,profile,resume),daemon=True).start()
    except Exception as exc:
        STATE.update(state="FAILED",phase="failed",error=f"Cannot start production: {exc}",finished=time.monotonic())
        raise

HTML="""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Auraluna Local Studio</title><style>
body{background:#101014;color:#eee;font:16px system-ui;max-width:720px;margin:60px auto;padding:20px}textarea,select,button{font:inherit;border:1px solid #555;border-radius:9px;padding:12px;color:#eee;background:#202025}textarea{width:95%;min-height:100px}button{background:#a51e40;cursor:pointer;margin:12px 8px 12px 0}button:disabled{opacity:.45}pre{white-space:pre-wrap;color:#aaa;font-size:12px;max-height:220px;overflow:auto}a{color:#ff8eab}audio{width:100%}
</style><h1>Auraluna Music Studio</h1><p>Local studio · Reference wind-down piano · no paid API</p><p>Experimental solo Steinway deep sleep. Prompts must describe quiet piano sleep music; other instruments and ambience are not supported in this release.</p><textarea id=p>Soft acoustic wind-down piano at 60 BPM, sparse legato notes, warm middle register, no repeating melodic hooks or metallic ringing</textarea><p><label>Duration <select id=d><option value=30>30-second test</option><option value=60>1 minute</option><option value=300>5 minutes</option><option value=900>15 minutes</option><option value=1800>30 minutes (experimental)</option><option value=3600>60 minutes (experimental)</option></select></label></p><p><label>Piano touch <select id=touch><option value=auto>Automatic from prompt</option><option value=gentle>Soft acoustic piano</option><option value=expressive>Natural expressive piano</option></select></label></p><p><label>Noise reduction <select id=nr><option value=off>Off (natural piano)</option><option value=gentle>Gentle</option></select></label></p><p><label>Reverb <select id=rv><option value=off>Natural dry piano</option><option value=soft>Soft room</option><option value=warm>Warm room</option></select></label></p><h2>Composer</h2><p><label>Composition source <select id=source><option value=neural>Existing trained composer</option><option value=subscription>ChatGPT Plus — automatic (Codex)</option><option value=chatgpt>Import existing MIDI</option></select></label></p><section id=subscription hidden><p>Automatic composition and local rendering. Initial Codex CLI installation and ChatGPT sign-in required. Continuous subscription composer supports 30-second, 1-minute and 5–60-minute experimental productions, pending local validation. Uses natural dry piano only. No paid API fallback.</p><p>Subscription-only preference saved: no paid API fallback. Keep paid credit balance at zero and automatic credit reload disabled in your ChatGPT account. Billing settings are not independently verified by Auraluna.</p></section><section id=chatgpt hidden><p>Compose in your existing ChatGPT conversation, then upload its original MIDI score. No API key or additional OpenAI charges. This is a manual transfer, not a connection to your subscription.</p><button id=brief type=button>Copy ChatGPT composition request</button><p><input id=score type=file accept=".mid,.midi,audio/midi"></p><p id=score-status></p></section><button id=g>Generate Music</button><button id=c>Stop</button><button id=resume disabled>Resume saved production</button><p id=s>Ready</p><p id=profile></p><p id=timing aria-live="polite">Elapsed: —</p><progress id=progress max=100 value=0 style="width:100%"></progress><div id=o></div><pre id=l></pre><hr><h2>My Music Library</h2><button id=refresh>Refresh library</button><p id=library-status>Loading saved music…</p><div id=library></div><script>
const token="__TOKEN__",q=id=>document.getElementById(id);
async function api(path,body){let r=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json','X-Auraluna-Token':token},...(body===undefined?{}:{body:JSON.stringify(body)})});let j=await r.json();if(!r.ok)throw Error(r.status===403?'Session expired. Refresh this page to reconnect.':j.error||'Request failed');return j}
let last='';
async function loadLibrary(){try{const j=await api('/library');q('library-status').textContent=j.items.length+' verified saved productions';const rows=j.items.map(t=>{const row=document.createElement('section');row.style.cssText='border-bottom:1px solid #444;padding:16px 0';const h=document.createElement('strong');h.textContent='Deep Sleep Piano · '+fmt(t.seconds);const detail=document.createElement('p');detail.textContent=new Date(t.created*1000).toLocaleString()+' · '+(t.bytes/1e6).toFixed(1)+' MB'+(typeof t.elapsed==='number'?' · Generated in '+fmt(t.elapsed):'');const desc=document.createElement('p');desc.textContent=(t.prompt||'Previously generated music')+' · ID '+t.job;const a=document.createElement('audio');a.controls=true;a.preload='none';a.src='/audio/'+t.job;const b=document.createElement('a');b.href=a.src;b.download='auraluna-'+t.job+'.m4a';b.textContent='Download music';row.append(h,detail,desc,a,b);return row});q('library').replaceChildren(...rows)}catch(e){q('library-status').textContent=e.message}}
q('refresh').onclick=loadLibrary;
const fmt=n=>{n=Math.max(0,Math.floor(n));return [Math.floor(n/3600),Math.floor(n%3600/60),n%60].map(x=>String(x).padStart(2,'0')).join(':')};
async function poll(){try{let j=await api('/status');q('s').textContent=j.state+(j.error?' · '+j.error:'')+(j.job?' · ID '+j.job:'');q('g').disabled=['RUNNING','STOPPING'].includes(j.state);q('c').disabled=j.state!=='RUNNING';q('resume').disabled=!j.resumable||!['FAILED','CANCELLED'].includes(j.state);q('resume').textContent=j.state==='FAILED'?'Retry from checkpoint':'Resume saved production';q('l').textContent=j.log||'';q('profile').textContent=j.profile?'Applied profile: '+j.profile.bpm+' BPM · '+j.profile.touch+' touch · noise reduction: '+j.profile.denoise+' · reverb: '+j.profile.reverb+' · '+j.profile.brief:'';q('timing').textContent='Elapsed: '+(j.elapsed==null?'—':fmt(j.elapsed))+(j.phase?' · '+j.phase:'')+(j.totalSections?' · '+j.completedSections+'/'+j.totalSections:'')+(j.subscriptionAuthenticated?' · ChatGPT authenticated for last request':'')+(j.composedSeconds!=null?' · Score '+fmt(j.composedSeconds)+' / '+fmt(j.seconds):'')+(j.composeAttempt?' · Composition attempt '+j.composeAttempt+'/'+j.composeAttempts:'')+(j.revisionFeedback?' · '+j.revisionFeedback:'');q('progress').value=j.state==='COMPLETE'?100:(j.progress||0);if(j.state==='COMPLETE'&&last!==j.job){last=j.job;let a=document.createElement('audio');a.controls=true;a.src='/audio/'+j.job;let b=document.createElement('a');b.href=a.src;b.download='auraluna-'+j.job+'.m4a';b.textContent='Download music';q('o').replaceChildren(a,b);await loadLibrary();}}catch(e){q('s').textContent=e.message}}
q('source').onchange=()=>{q('chatgpt').hidden=q('source').value!=='chatgpt';q('subscription').hidden=q('source').value!=='subscription'};
q('brief').onclick=async()=>{const brief='Create an original solo acoustic piano MIDI file for Auraluna, '+q('d').value+' seconds, 60 BPM. Follow my uploaded deep sleep piano reference: C4–C5 melodic register, C2–C3 open bass, pentatonic/modal harmony, gentle legato, slowly changing chords, soft dynamics, no repeated hooks or abrupt pitch changes, natural phrasing with breathing spaces, no strong final cadence. Keep the entire piece continuous and original, not looped. Provide a downloadable .mid file, not code alone. My musical request: '+q('p').value;try{await navigator.clipboard.writeText(brief);q('score-status').textContent='Request copied. Paste into ChatGPT.'}catch(e){q('score-status').textContent=brief}};
q('g').onclick=async()=>{q('g').disabled=true;try{const data={prompt:q('p').value,seconds:Number(q('d').value),denoise:q('nr').value,reverb:q('rv').value,touch:q('touch').value,source:q('source').value};if(data.source==='chatgpt'){const f=q('score').files[0];if(!f||f.size>1048576)throw Error('Select a MIDI file under 1 MB');const bytes=new Uint8Array(await f.arrayBuffer());let raw='';for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192));data.midi=btoa(raw)}await api('/generate',data);q('o').replaceChildren();await poll()}catch(e){q('s').textContent=e.message;q('g').disabled=false}};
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
            with LOCK:
                if STATE.get("state") in ("RUNNING","STOPPING"):
                    try:persist_active()
                    except (OSError,ValueError,TypeError):pass
                result={k:v for k,v in STATE.items() if k not in ("request","prompt")}
            if result.get("job"):
                log=ROOT/"logs"/(result["job"]+".log")
                if log.exists():
                    with log.open("rb") as f:f.seek(max(0,log.stat().st_size-6000));result["log"]=f.read().decode(errors="replace")
            if "started" in result:
                result["elapsed"]=round(elapsed_state(result),1)
                progress=production_progress(log)
                if result.get("state")=="RUNNING" and progress.get("phase")!="initialising":result.update(progress)
                elif "phase" not in result:result.update(progress)
            if result.get("job"):
                try:
                    cp=json.loads((ROOT/"jobs"/result["job"]/"long_composition.json").read_text())
                    from long_subscription import spans
                    intervals=spans(cp["spec"]["seconds"])
                    result["composedSeconds"]=intervals[cp["accepted"]-1][1] if cp["accepted"] else 0
                except (OSError,ValueError,KeyError,IndexError,TypeError):pass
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
                if self.path=="/stop":
                    if STATE["state"]=="RUNNING":
                        STATE["state"]="STOPPING"
                        if PROCESS:
                            import signal
                            try:os.killpg(PROCESS.pid,signal.SIGTERM)
                            except ProcessLookupError:pass
                    return self.send_json(dict(STATE))
                if self.path=="/resume":
                    if PROCESS is not None or STATE["state"] not in ("FAILED","CANCELLED"):return self.send_json({"error":"No stopped production to resume"},409)
                    saved=STATE.get("request")
                    if not saved:return self.send_json({"error":"No resumable request"},409)
                    profile=STATE["profile"];prompt=STATE["prompt"];resume=STATE.get("resume",0)+1
                    previous_elapsed=elapsed_state(STATE)
                    STATE.pop("finished",None);STATE.pop("error",None)
                    STATE.update(state="RUNNING",started=time.monotonic(),elapsedBase=previous_elapsed,resume=resume)
                    launch_job(saved,prompt,profile,resume)
                    return self.send_json({"state":"RUNNING"},202)
                if self.path!="/generate":return self.send_json({"error":"Not found"},404)
                if PROCESS is not None or STATE["state"] in ("RUNNING","STOPPING"):return self.send_json({"error":"Production active"},409)
                prompt=data.get("prompt","")
                profile=compile_prompt(prompt)
                touch=data.get("touch","auto")
                if touch not in ("auto","gentle","expressive"):raise ValueError("Invalid piano touch")
                if touch!="auto":profile["touch"]=touch
                if touch=="gentle" and not re.search(r"\b\d{2,3}\s*bpm\b",prompt,re.I):profile["bpm"]=60
                profile.update(denoise=data.get("denoise","off"),reverb=data.get("reverb","off"))
                if profile["denoise"] not in ("gentle","off") or profile["reverb"] not in ("off","soft","warm"):raise ValueError("Invalid audio effect setting")
                r=normalize(dict(engine="trained",preset="deep_sleep",bpm=profile["bpm"],instruments=["steinway_b"],nature="none",seconds=data["seconds"],format="m4a",aac_mode="balanced",mastering="sleep",variations=1,job=uuid.uuid4().hex,prompt=prompt))
                source=data.get("source","neural")
                if source not in ("neural","chatgpt","subscription"):raise ValueError("Invalid composition source")
                if source=="subscription":
                    from long_subscription import DURATIONS
                    if r["seconds"] not in DURATIONS:raise ValueError("Unsupported automatic subscription duration")
                    if profile["denoise"]!="off" or profile["reverb"]!="off":raise ValueError("Long-form subscription beta requires dry piano and noise reduction off")
                    r["subscription_composer"]=True
                    r["continuous_subscription"]=True
                    profile["brief"]="Continuous Codex subscription composer; local acoustic rendering"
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
                    folder=ROOT/"jobs"/r["job"];folder.mkdir(parents=True,exist_ok=False)
                    (folder/"chatgpt_score.mid").write_bytes(raw)
                    r["chatgpt_score"]=True
                    profile["brief"]="Imported ChatGPT MIDI; original note performance preserved; local acoustic rendering"
                STATE.clear();STATE.update(state="RUNNING",job=r["job"],started=time.monotonic(),seconds=r["seconds"],profile=profile,request=r,prompt=prompt,resumable=True,resume=0)
                launch_job(r,prompt,profile)
                return self.send_json(dict(STATE),202)
        except Exception as e:self.send_json({"error":str(e)},400)
if __name__=="__main__":
    ENV=setup()
    restore_active()
    server=ThreadingHTTPServer(("127.0.0.1",PORT),Handler)
    print(ORIGIN,flush=True)
    if "--no-browser" not in sys.argv:webbrowser.open(ORIGIN)
    server.serve_forever()
