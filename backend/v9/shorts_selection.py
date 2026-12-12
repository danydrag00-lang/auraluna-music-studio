"""Independent Shorts candidate ranking. Scores are symbolic proxies, not listening approval."""
import json, math, os, statistics
from pathlib import Path

WEIGHTS={"opening_hook":25,"melodic_beauty":25,"emotional_connection":20,"human_performance":10,"acoustic_quality":10,"continuity":5,"seamless_loop":5}

def rank_score(notes, seconds):
    groups=[]
    for n in sorted(notes,key=lambda n:(n.start,-n.pitch)):
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    lead=[max(g,key=lambda n:n.pitch) for g in groups if max(n.pitch for n in g)>=60]
    if len(lead)<4:raise ValueError("Too few upper melody events")
    intervals=[abs(b.pitch-a.pitch) for a,b in zip(lead,lead[1:])]
    gaps=[b.start-a.end for a,b in zip(lead,lead[1:])]
    clamp=lambda x:max(0.,min(1.,x))
    first=lead[0].start
    opening=[n for n in lead if n.start<5]
    spread=max(n.velocity for n in lead)-min(n.velocity for n in lead)
    proxies={
        "opening_hook":round(25*(.6*clamp(1-first/2)+.4*min(1,len(opening)/3)),2),
        "melodic_beauty":round(25*(.7*sum(0<d<=5 for d in intervals)/len(intervals)+.3*min(1,len(set(intervals))/4)),2),
        "human_performance":round(10*(.5*clamp(spread/10)+.5*min(1,len({round(n.end-n.start,1) for n in lead})/5)),2),
        "continuity":round(5*sum(g<=1.5 for g in gaps)/len(gaps),2)}
    return {"symbolic_points":round(sum(proxies.values()),2),"symbolic_max":65,"proxies":proxies,
            "unassessed":{"emotional_connection":20,"acoustic_quality":10,"seamless_loop":5},
            "scope":"MIDI-based heuristics only; no claim of perceived beauty or acoustic quality"}

def select_candidates(rows, target, seconds, bpm, history):
    import pretty_midi
    from subscription_composer import write_score, melodic_identity, melody_similarity
    if not isinstance(rows,list) or len(rows)!=10:raise ValueError("Expected exactly ten candidate scores")
    folder=target.parent/"shorts_candidates";folder.mkdir(exist_ok=True)
    results=[];accepted=[]
    for index,candidate in enumerate(rows,1):
        path=folder/f"candidate_{index:02d}.mid"
        try:
            write_score(candidate,path,seconds,bpm,history=history)
            midi=pretty_midi.PrettyMIDI(str(path))
            notes=[n for t in midi.instruments for n in t.notes]
            identity=melodic_identity(notes)
            if any(melody_similarity(identity,old)["duplicate"] or identity["intervals"]==old["intervals"] for old in accepted):
                raise ValueError("Duplicate candidate melody")
            score=rank_score(notes,seconds)
            accepted.append(identity)
            results.append({"candidate":index,"status":"eligible",**score})
        except (ValueError,KeyError,TypeError,IndexError,AttributeError) as exc:
            path.unlink(missing_ok=True)
            results.append({"candidate":index,"status":"rejected","reason":str(exc)[:500]})
    eligible=[r for r in results if r["status"]=="eligible"]
    winner=max(eligible,key=lambda r:(r["symbolic_points"],-r["candidate"])) if eligible else None
    report={"requested":10,"evaluated":len(results),"eligible":len(eligible),"winner":winner,"candidates":results,"artistic_approval":False}
    (folder/"selection.json").write_text(json.dumps(report,indent=2))
    if not winner:raise ValueError("No Shorts candidate passed symbolic validation")
    import shutil
    source=folder/f"candidate_{winner['candidate']:02d}.mid"
    tmp=target.with_suffix(".select.mid");shutil.copyfile(source,tmp);os.replace(tmp,target)
    shutil.copyfile(source.with_suffix(".expression.json"),target.with_suffix(".expression.json"))
    return report

def save_feedback(root, job, video_id, metrics):
    """Store explicitly supplied metrics, not inferred or fetched analytics."""
    import re, sqlite3
    if not re.fullmatch(r"[A-Za-z0-9]{1,48}",job) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",video_id):raise ValueError("Invalid job or video ID")
    if not (Path(root)/"jobs"/job/"variation_1"/"completed.json").is_file():raise ValueError("Unknown completed job")
    allowed={"stayed_to_watch","retention","replays","shares"}
    if not isinstance(metrics,dict) or not metrics or set(metrics)-allowed:raise ValueError("Invalid feedback fields")
    for k,v in metrics.items():
        if type(v) not in (int,float) or not math.isfinite(v) or v<0 or (k=="stayed_to_watch" and v>100) or (k in ("replays","shares") and type(v)!=int):raise ValueError("Invalid metric")
    with sqlite3.connect(Path(root)/"shorts_feedback.sqlite3") as db:
        db.execute("CREATE TABLE IF NOT EXISTS feedback (job TEXT, video_id TEXT, recorded_at TEXT DEFAULT CURRENT_TIMESTAMP, metrics TEXT, source TEXT)")
        db.execute("INSERT INTO feedback(job,video_id,metrics,source) VALUES(?,?,?,?)",(job,video_id,json.dumps(metrics),"manual_user_supplied"))

def choose_hooks(candidates):
    """Rank ten compact lead phrases without rendering ten full scores."""
    from types import SimpleNamespace
    if not isinstance(candidates,list) or len(candidates)!=10:raise ValueError("Expected ten short hooks")
    ranked=[];seen=set()
    for i,candidate in enumerate(candidates,1):
        try:
            rows=candidate["notes"]
            if not isinstance(rows,list) or not 4<=len(rows)<=8:raise ValueError("Hook requires 4–8 lead notes")
            for row in rows:
                p,v,t,e=(row[k] for k in ("pitch","velocity","start","end"))
                if type(p)!=int or type(v)!=int or not 60<=p<=72 or not 22<=v<=45 or not all(math.isfinite(x) for x in (t,e)) or not 0<=t<e<=5:raise ValueError("Invalid hook note")
            rows=sorted(rows,key=lambda n:n["start"])
            if rows[0]["start"]>.6 or rows[-1]["end"]<2 or any(b["start"]<a["end"]-.08 for a,b in zip(rows,rows[1:])):raise ValueError("Invalid hook phrasing")
            intervals=tuple(b["pitch"]-a["pitch"] for a,b in zip(rows,rows[1:]))
            if max(map(abs,intervals))>7 or intervals in seen:raise ValueError("Repeated or unsuitable hook")
            seen.add(intervals)
            score=rank_score([SimpleNamespace(**n) for n in rows],5)
            ranked.append({"candidate":i,"notes":rows,**score})
        except (ValueError,KeyError,TypeError,AttributeError):continue
    if not ranked:raise ValueError("No Shorts candidate hook passed validation")
    ranked.sort(key=lambda r:(-r["symbolic_points"],r["candidate"]))
    return {"requested":10,"eligible":len(ranked),"shortlist":ranked[:3],"winner":ranked[0],"artistic_approval":False}

def verify_hook_development(candidate,hook):
    """Ensure the selected lead phrase survives in the full original score."""
    rows=sorted((n for n in candidate["notes"] if n["pitch"]>=60),key=lambda n:(n["start"],-n["pitch"]))
    lead=[]
    for n in rows:
        if not lead or n["start"]-lead[-1]["start"]>.08:lead.append(n)
    expected=hook["notes"]
    if len(lead)<len(expected) or any(a["pitch"]!=b["pitch"] or abs(a["start"]-b["start"])>.18 for a,b in zip(lead,expected)):
        raise ValueError("Selected opening hook not preserved; retain its pitches and attack timing")
