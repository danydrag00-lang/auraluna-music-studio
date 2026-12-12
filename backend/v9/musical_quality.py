"""Conservative note-level musical quality diagnostics for the original score.

Only clearly local faults are eligible for automatic edits. Metrics describing
beauty, phrasing or harmonic character are proxies, not artistic approval.
"""
from statistics import mean, median

def upper_line(rows):
    groups=[]
    for i,n in sorted(enumerate(rows),key=lambda q:(q[1]["start"],-q[1]["pitch"])):
        if n["pitch"]<60:continue
        if not groups or n["start"]-groups[-1][1]["start"]>.08:
            groups.append((i,n))
    return groups

def inspect(rows, editable_from=0):
    line=upper_line(rows)
    issues=[]
    def flag(kind,ids,fields,detail):
        eligible=[i for i in ids if i>=editable_from]
        if eligible:
            issues.append({"kind":kind,"indices":eligible,"fields":fields,"detail":detail})
    intervals=[]
    phrases=[]
    for i,n in line:
        if not phrases or n["start"]-phrases[-1][-1][1]["end"]>=2:
            phrases.append([])
        phrases[-1].append((i,n))
    for phrase in phrases:
        for (i,a),(j,b) in zip(phrase,phrase[1:]):
            d=abs(b["pitch"]-a["pitch"])
            intervals.append(d)
            if d>7:
                flag("connected_leap",[i,j],["pitch"],
                     {"seconds":b["start"],"semitones":d})
    # Bass masking at coincident attacks; do not penalize ordinary independent
    # left-hand movement or infer dissonance from accompaniment alone.
    ordered=sorted(enumerate(rows),key=lambda q:q[1]["start"])
    active=[]
    for i,n in ordered:
        t=n["start"]
        active=[(j,a) for j,a in active if a["end"]>t]
        for j,a in active:
            low,high=(a,n) if a["pitch"]<n["pitch"] else (n,a)
            li,hi=(j,i) if a["pitch"]<n["pitch"] else (i,j)
            overlap=min(a["end"],n["end"])-t
            if low["pitch"]<=48 and high["pitch"]>=60 and abs(low["start"]-high["start"])<=.12:
                if low["velocity"]>=high["velocity"]+5 and low["velocity"]>25:
                    flag("bass_masks_melody",[li],["velocity"],
                         {"seconds":t,"bass":low["velocity"],"melody":high["velocity"]})
            # Flag only a sustained close minor-second collision in the middle
            # or melody register. Brief passing notes/suspensions are permitted.
            if low["pitch"]>=49 and high["pitch"]>=60 and high["pitch"]-low["pitch"]==1 and overlap>=1.5:
                flag("sustained_close_semitone",[hi],["pitch"],
                     {"seconds":t,"overlap_seconds":round(overlap,2),
                      "pitches":[low["pitch"],high["pitch"]]})
        active.append((i,n))
    # De-duplicate issues from overlapping voices.
    unique={}
    for item in issues:
        key=(item["kind"],tuple(item["indices"]))
        unique[key]=item
    gaps=[max(0.,b["start"]-a["end"]) for (_,a),(_,b) in zip(line,line[1:])]
    melody_vel=[n["velocity"] for _,n in line]
    bass_vel=[n["velocity"] for n in rows if n["pitch"]<=48]
    rhythmic=[b["start"]-a["start"] for (_,a),(_,b) in zip(line,line[1:])]
    return {"issues":list(unique.values()),"metrics":{
        "melody_notes":len(line),
        "phrase_count":len(phrases),
        "phrase_lengths_seconds":[round(p[-1][1]["end"]-p[0][1]["start"],2) for p in phrases],
        "small_interval_fraction":sum(d<=4 for d in intervals)/len(intervals) if intervals else None,
        "median_melody_gap_seconds":median(gaps) if gaps else None,
        "distinct_onset_spacings":len(set(round(x,1) for x in rhythmic)),
        "mean_melody_velocity":mean(melody_vel) if melody_vel else None,
        "mean_bass_velocity":mean(bass_vel) if bass_vel else None,
        "melody_velocity_range":max(melody_vel)-min(melody_vel) if melody_vel else None,
        "bass_notes":len(bass_vel)},
        "scope":"Score-based expressive and local-harmony proxies; not a listening or artistic assessment.",
        "artistic_approval":False}

def apply_edits(rows, edits, issues):
    allowed={}
    for issue in issues:
        for i in issue["indices"]:
            allowed.setdefault(i,set()).update(issue["fields"])
    if not isinstance(edits,list) or not 1<=len(edits)<=8:
        raise ValueError("Expected 1–8 local musical edits")
    result=[dict(n) for n in rows]
    seen=set()
    for edit in edits:
        i,field,value=edit["index"],edit["field"],edit["value"]
        if type(i) is not int or i not in allowed or field not in allowed[i] or (i,field) in seen or type(value) is not int:
            raise ValueError("Edit outside diagnosed musical fault")
        old=result[i][field]
        if field=="pitch":
            if not 60<=old<=72 or not 60<=value<=72 or not 0<abs(value-old)<=4:
                raise ValueError("Invalid upper-voice pitch correction")
        elif field=="velocity":
            if not 25<=value<old or old-value>12:
                raise ValueError("Invalid bass-velocity correction")
        else:
            raise ValueError("Unsupported local edit")
        result[i][field]=value
        seen.add((i,field))
    return result
