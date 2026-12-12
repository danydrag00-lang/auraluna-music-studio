"""Local subscription composer. Codex returns data, never executable music code."""
import os, json, shutil, subprocess, tempfile, math
from pathlib import Path

def melodic_identity(notes):
    """Transposition-invariant upper-line fingerprint; independent of render tone."""
    from collections import Counter
    groups=[]
    for n in sorted((n for n in notes if n.pitch>=60),key=lambda n:(n.start,-n.pitch)):
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    line=[max(g,key=lambda n:n.pitch) for g in groups]
    intervals=[b.pitch-a.pitch for a,b in zip(line,line[1:])]
    gaps=[max(.001,b.start-a.start) for a,b in zip(line,line[1:])]
    rhythm=[-1 if b/a<.72 else (1 if b/a>1.4 else 0) for a,b in zip(gaps,gaps[1:])]
    shape=[0 if d==0 else (1 if d>0 else -1)*(1 if abs(d)<=2 else 2) for d in intervals]
    gestures=Counter(tuple(zip(shape[i:i+6],rhythm[i:i+6])) for i in range(max(0,len(rhythm)-5)))
    return {"opening":[n.pitch for n in line[:12]],"intervals":intervals,"shape":shape,"rhythm":rhythm,"gestures":gestures,
            "grams":Counter(tuple(intervals[i:i+5]) for i in range(max(0,len(intervals)-4)))}

def melody_similarity(a,b):
    # Multiset overlap plus opening similarity, to catch transposed copies
    # and repeated themes even if accompaniment or overall tempo changes.
    from difflib import SequenceMatcher
    ga,gb=a["grams"],b["grams"]
    overlap=sum((ga&gb).values())
    coverage=overlap/max(1,min(sum(ga.values()),sum(gb.values())))
    ia,ib=a["intervals"],b["intervals"]
    opening=SequenceMatcher(None,ia[:16],ib[:16],autojunk=False).ratio() if min(len(ia),len(ib))>=10 else 0.
    sa,sb=a["shape"],b["shape"]
    contour=SequenceMatcher(None,sa[:16],sb[:16],autojunk=False).ratio() if min(len(sa),len(sb))>=12 else 0.
    ra,rb=a["rhythm"],b["rhythm"]
    rhythm=SequenceMatcher(None,ra[:15],rb[:15],autojunk=False).ratio() if min(len(ra),len(rb))>=12 else 0.
    ca,cb=a["gestures"],b["gestures"]
    gesture=sum((ca&cb).values())/max(1,min(sum(ca.values()),sum(cb.values())))
    # Require joint evidence; shared gentle stepwise contour alone is normal.
    same_phrase=min(len(ia),len(ib))>=12 and contour>=.85 and rhythm>=.80 and (coverage>=.25 or gesture>=.40)
    return {"motif_coverage":coverage,"opening_similarity":opening,"opening_contour":contour,"opening_rhythm":rhythm,"gesture_coverage":gesture,
            "duplicate":bool((min(len(ia),len(ib))>=10 and coverage>=.65) or (min(len(ia),len(ib))>=12 and opening>=.90 and coverage>=.35) or same_phrase or (min(len(ia),len(ib))>=16 and gesture>=.65))}

def recent_melodies(target,limit=80):
    import pretty_midi
    paths=sorted((p for p in target.parent.parent.glob("*/chatgpt_score.mid") if p!=target),key=lambda p:p.stat().st_mtime,reverse=True)
    history=[]
    for path in paths[:limit]:
        try:
            score=pretty_midi.PrettyMIDI(str(path))
            identity=melodic_identity([n for t in score.instruments if not t.is_drum for n in t.notes])
            if len(identity["intervals"])>=10:history.append((path.parent.name,identity))
        except (OSError,ValueError,EOFError,IndexError):continue
    return history

def creative_direction(job,attempt,history):
    import hashlib,random
    rng=random.Random(int(hashlib.sha256(f"{job}:{attempt}".encode()).hexdigest()[:16],16))
    key=rng.choice(("C major","D major","F major","G major","A minor","D minor","E minor","G Mixolydian","D Dorian","F Lydian"))
    contour=rng.choice(("slow rising question then descending answer","descending opening with a gently rising response","arch-shaped lyrical phrase","sustained opening tone followed by small moving steps","two related asymmetrical phrases"))
    harmony=rng.choice(("common-tone chord movement","gentle plagal movement","slow relative-major/minor colour changes","modal suspended and added-sixth harmonies","stepwise bass with common upper tones"))
    opening=rng.choice(("single singing note with a delayed bass response","two soft melody notes over a sustained bass","quiet broken fifth leading into a legato line","melody enters over a held inner voice"))
    phrasing=rng.choice(("long held opening, short connected answer, spacious landing","short gentle pickup, expanding note lengths, held arrival","two unequal-length lyrical gestures joined by a common tone","slow opening descent, delayed answering rise, longer closing tone","alternating sustained and moving tones with an unhurried final descent"))
    avoid=[{"pitches":h["opening"],"intervals":h["intervals"][:16],"rhythm_changes":h["rhythm"][:15]} for _,h in history[:12]]
    return f"New original song identity (creative seed {job}:{attempt}). Suggested tonal centre: {key}. Phrase contour: {contour}. Harmony approach: {harmony}. Opening texture: {opening}. Melodic rhythm and phrase architecture: {phrasing}. Treat these as creative directions, not rigid templates; explicit user musical preferences take precedence. Do not reproduce, transpose, or lightly paraphrase these earlier melodic openings: {avoid}. Start with a distinct melodic idea before choosing the chords. Develop a new interval sequence, new note-length pattern and different phrase landing tones. A different key, bass, instrument tone or tempo is not a new melody. Keep the new line lyrical and internally coherent, not random."

def codex_command(prompt,seconds,bpm,work,feedback="",previous=None):
    exe=shutil.which("codex") or next((str(p) for p in [Path("/opt/homebrew/bin/codex"),Path("/usr/local/bin/codex")] if p.is_file()),None)
    if not exe:raise RuntimeError("Install Codex CLI and run codex login with ChatGPT first")
    env={k:v for k,v in os.environ.items() if k not in ("OPENAI_API_KEY","CODEX_API_KEY","OPENAI_BASE_URL")}
    home=Path.home()/".auraluna"/"codex"
    if not home.is_dir():raise RuntimeError("Set up dedicated Auraluna Codex login first")
    env["CODEX_HOME"]=str(home)
    status=subprocess.run([exe,"login","status"],env=env,capture_output=True,text=True,timeout=30)
    if status.returncode or "chatgpt" not in (status.stdout+status.stderr).lower():raise RuntimeError("Codex must be signed in using ChatGPT, not an API key")
    schema={"type":"object","properties":{"notes":{"type":"array","items":{"type":"object","properties":{"pitch":{"type":"integer"},"start":{"type":"number"},"end":{"type":"number"},"velocity":{"type":"integer"}},"required":["pitch","start","end","velocity"],"additionalProperties":False}}},"required":["notes"],"additionalProperties":False}
    if previous is not None:
        schema={"type":"object","properties":{"edits":{"type":"array","items":{"type":"object","properties":{"index":{"type":"integer"},"pitch":{"type":"integer"}},"required":["index","pitch"],"additionalProperties":False}}},"required":["edits"],"additionalProperties":False}
    (work/"schema.json").write_text(json.dumps(schema))
    brief=f"""Compose original solo acoustic piano JSON note data only. Binding reference profile: wind-down piano, from Designing Instrumental Piano Music for Deep Sleep sections 5–8 and Designing Music for Deep Sleep sections 4–6 (2026-12-11). Duration {seconds} seconds; tempo {bpm} BPM (56–64). MELODY FIRST: before emitting notes, silently compose a complete singable instrumental upper line and its phrase map, then harmonise that line, then shape the performance. For a 60-second piece, think of roughly four to six linked musical sentences, not independent clips; for 30 seconds use two or three linked sentences. Each sentence has a recognisable opening gesture, a small developing contour and a gentle landing. Carry one or two characteristic interval shapes into the next sentence through rhythmic or pitch variation; never simply repeat the same four pitches. Let the next sentence feel like a consequence of the preceding one. Use a consistent tonal centre and a slowly unfolding harmonic journey, with common tones connecting neighbouring harmonies. Choose phrase endings and their subsequent entrances together. Avoid arbitrary zigzags, sequences of isolated chord strikes and scale exercises. Allow a softly sustained melodic note to lead into a moving inner voice, and let the accompaniment answer rather than compete. Maintain continuity across every bar and through the final phrase. Plan two independent hands before emitting notes. Think in musical sentences, not a stream of valid notes: establish a quiet question, let a contrasting answer grow out of its final tone, and allow the harmony to breathe. Let a few longer notes carry across harmonic changes. Use gentle local shaping within each phrase: softer beginnings, a subtle expressive centre, relaxed release. Prefer a beautifully shaped line over either excessive activity or arbitrary sparsity; sustain important tones and let them connect. Do not manufacture random timing or velocity variation. Choose each note for its relationship to the preceding note and the currently sounding harmony. Before finalising, inspect every consecutive pair of upper melody attacks: when the gap from the previous release is less than two seconds, never exceed seven semitones. Prefer intervals of one to four semitones, including at phrase transitions. Aim for 1.3–1.7 distinct onset groups per second in wind-down, never above 2 on average; allow slower breathing spaces between phrases. Use natural interleaving of a singing right-hand line and gentle left-hand or inner-voice responses, not simultaneous block chords on every beat. A sustained bass foundation can support a softly moving inner voice and a longer melody note. Make each phrase have a musically meaningful arrival and release, not a repeated mechanical pattern. Let the melody lead; avoid filling space merely to meet a note count. Keep varied spacing and no clear beat accents. Keep the background melody in MIDI 60–72 (C4–C5), phrase range about a sixth, legato only, no staccato, ornaments, accents or sudden register changes. Bass MIDI 36–48 (C2–C3), single notes or open fifths; no close simultaneous intervals below C3. Inner voice may sit between bass and melody. Keep pp–mp with a gentle expressive arc, not uniformly flat velocity. Shape related melody notes with small deliberate differences in touch and place the accompaniment behind the melody. No climaxes, sudden accents or long crescendos. One chord per 2–4 bars (8–16 beats), diatonic/modal/pentatonic, open fifths/add2/6/9; avoid dense low chords or strong V–I closure. Allow an occasional natural return of a short 4–5-note theme in a new context. Avoid three nonoverlapping occurrences of the same short theme within 45 seconds, and avoid copying a 6–8-note phrase with nearly identical attack spacing within 45 seconds. Never loop a phrase or repeat chord patterns mechanically. Develop returning ideas through meaningful variation rather than altering pitches merely to pass a rule. The upper line should be gently singable and emotionally coherent without a prominent repetitive hook. Prefer gradually evolving broken-chord texture and moving inner voice. Aim for 2–4 seconds true silence per minute, distributed naturally; do not fill gaps with pads. OPENING PRIORITY: start the upper melody within 0.25–0.6 seconds. Make the first 8–12 seconds a distinctive lyrical sentence, with a soft but clearly audible first note, a connected answer and a natural resting tone. Prefer a single melody note or a softly supported two-note sonority, never a heavy simultaneous bass chord. Introduce bass quietly underneath the line, not as an isolated loud opening. For the TRUE opening of the whole work only (not continuation checkpoints), make the first full minute especially unhurried: approximately 0.6–1.1 total distinct onset groups per second and 0.3–0.7 upper melody onsets per second, with several held upper tones lasting 2–4 seconds. Begin with one quiet singing tone, let a soft bass answer enter later, and avoid a rapid succession of chords or dense arpeggios. First 15 seconds pp, then a subtle gradual increase in activity over the next 45 seconds; no accented, hammered or isolated high notes in the entire first minute. Prefer a warm central-register tune (roughly MIDI 60–69 initially), connected steps and thirds, held singing tones, and soft resolving answers. Do not mistake louder notes for emotional expression; keep each adjacent attack close in touch. Let melody, harmony and note duration provide the expression; keep the requested BPM and let longer note values create the slower feeling. Aim for melody velocity 26–34 initially with accompaniment still softer. Preserve phrase breathing and natural resonance, not an artificially silent introduction. The first three or four melody notes should establish a new musical identity; choose their intervals and lengths intentionally, with no mechanical repeated attack or long empty introduction. The opening should already sound like the same continuous piece that follows, not a separate intro. Let the first phrase lead naturally into the next through a common tone or gentle step. Do not use the same introductory formula across all songs. Final note ends within 5 seconds of duration, leave harmony suspended or open and let the sound decay. No abrupt loudness or texture changes. MIDI pitches and velocities integers, start/end absolute seconds, velocities 25–48. For re-struck keys release the first note at least 10 ms before the next attack; different keys may overlap for legato. Before returning, check for mechanical motif recurrence: revise persistent short hooks and copied longer phrases; preserve occasional natural thematic returns. No tools, shell commands, file changes or network calls. Return schema data only. User musical preferences subordinate to binding reference: {prompt}"""
    internal="internal continuation; no new introduction or final resolution" in prompt
    final_continuation="continuation and actual ending" in prompt
    opening_only="opening only; no final resolution" in prompt
    linked=internal or final_continuation or opening_only
    if linked:
        # Explicit passage role outranks generic standalone composition directions.
        start=brief.index("OPENING PRIORITY:")
        end=brief.index("MIDI pitches and velocities integers",start)
        if internal or final_continuation:
            brief=brief[:start]+("Continue the existing melody and sounding harmony without a new opening. Keep the established touch and pacing. ")+brief[end:]
        elif opening_only:
            brief=brief.replace("Final note ends within 5 seconds of duration, leave harmony suspended or open and let the sound decay.","Carry the musical thought to the next passage without a final cadence or fade.")
        brief+=f"\nLINKED PASSAGE: Output only the complete {seconds}-second current passage, with local note times between zero and {seconds}. Do not output the whole master work. Maintain the same tonal identity, natural connected phrases and harmonic motion. Cover the passage through its last five seconds. "
        brief+=("Only at the actual end of the master work, allow a natural gentle ending." if final_continuation else "No final cadence, silence fade or restart at this internal boundary.")
    elif seconds>60:
        brief+=f"""
LONG FORM: compose ONE continuous score of {seconds} seconds on a single absolute timeline. Plan a tonal and melodic narrative of approximately 30-second periods with related but varied musical sentences, not a sequence of self-contained short songs. Each period continues the preceding harmonic and melodic thought. Do not restart, repeat a block verbatim, insert a separate fade, or cadence at internal boundaries. Sustain important notes across internal transitions where musically appropriate. Keep the same acoustic piano, tempo, dynamic character and tonal centre throughout. Develop earlier interval shapes with varied pitches and timing; use gentle modulation only when it supports the melody. Cover the full duration through the last five seconds. The output must contain all note rows for the entire piece in one JSON object. Use no more than 2 distinct attacks per second on average. Keep this compact enough to return complete valid JSON; never truncate or substitute an abbreviated example."""
    if previous is not None:
        brief=f"""You are revising an original piano score, not composing a replacement. The complete indexed note data follows. Only edit upper melody pitches in the flagged passage: for repeated motifs develop the later occurrence; for a connected leap revise one or both endpoints in context, considering the preceding and following notes. Prefer steps and thirds, preserve the harmonic function. Do not move the problem to an adjacent interval. Preserve bass, note timing, velocities and all unaffected notes. Choose consonant pitches consistent with the simultaneously sounding harmony and neighbouring melody; no octave shifts, no new notes, no deletions. Check the entire resulting upper line for persistent short hooks, nearby copied longer phrases with matching rhythm, and connected leaps. Preserve isolated natural motif returns. Return only JSON edits, each index referring to its zero-based original note row. Treat each repair as an artistic phrase revision: retain its contour, direction, arrival tone and relationship with the preceding phrase where possible. Use as few edits as possible, maximum eight. Reference rules and the master musical direction remain binding. Musical direction: {prompt}\nRejection: {feedback}
Original score: {json.dumps(previous["notes"],separators=(",",":"))}"""
    elif feedback:brief+="\nPrevious score was rejected: "+feedback+"\nCompose a fresh corrected score. Keep bass and melody independent; vary both note sequences and rhythmic spacing, and avoid large upper-hand leaps."
    return [exe,"exec","--skip-git-repo-check","--sandbox","read-only","-c",'model_provider="openai"',"-m","gpt-6.2-sol","--output-schema",str(work/"schema.json"),"--output-last-message",str(work/"score.json"),brief],env

def can_revise_melody(feedback):
    """Pitch-only corrections are appropriate for motifs and connected leaps."""
    prefix="Melody continuity: "
    if not feedback.startswith(prefix):return False
    return all(part.startswith(("Repeated same-pitch 4–8-note motif","Large connected melody leaps")) for part in feedback[len(prefix):].split("; "))

def apply_melody_edits(previous,result):
    """Apply model-authored pitch edits only; never alter timing or bass."""
    import copy
    rows=copy.deepcopy(previous["notes"])
    edits=result["edits"]
    if not isinstance(edits,list) or not 1<=len(edits)<=8:raise ValueError("Correction requires 1–8 pitch edits")
    seen=set()
    for edit in edits:
        i,p=edit["index"],edit["pitch"]
        if type(i)!=int or not 0<=i<len(rows) or i in seen or type(p)!=int:raise ValueError("Invalid correction index or pitch")
        old=rows[i]["pitch"]
        if not 60<=old<=72 or not 60<=p<=72 or not 0<abs(p-old)<=4:raise ValueError("Correction must be a small upper-melody pitch change")
        seen.add(i)
        rows[i]["pitch"]=p
    return {"notes":rows}

def mechanical_motif_repeats(line):
    """Detect persistent short hooks and copied longer phrases, not isolated returns.

    Each result is (earlier index, later index, motif length). A short motif
    needs three nonoverlapping occurrences within 45 seconds. A longer
    6–8-note phrase needs two nearby occurrences with similar attack spacing.
    Consecutive voicing loops are independently checked by local_sleep_flow.
    """
    from collections import defaultdict, deque
    found=[]
    for k in range(4,9):
        occurrences=defaultdict(deque)
        for i in range(len(line)-k+1):
            signature=tuple(n.pitch for n in line[i:i+k])
            recent=occurrences[signature]
            while recent and line[i].start-line[recent[0]].start>45:
                recent.popleft()
            if recent and i<recent[-1]+k:continue
            if k<=5:
                if len(recent)>=2:found.append((recent[0],i,k))
            else:
                gaps=[line[j+1].start-line[j].start for j in range(i,i+k-1)]
                for earlier in recent:
                    old=[line[j+1].start-line[j].start for j in range(earlier,earlier+k-1)]
                    if all(abs(a-b)<=max(.12,.2*max(a,b)) for a,b in zip(gaps,old)):
                        found.append((earlier,i,k))
                        break
            recent.append(i)
    return found

def review_continuity(notes):
    """Separate the right hand from bass; reject actual repeated attacks,
    not overlapping windows or normal accompaniment alternation."""
    from producer_brain import local_sleep_flow
    from collections import defaultdict
    melody=sorted((n for n in notes if n.pitch>=60),key=lambda n:(n.start,-n.pitch))
    groups=[]
    for n in melody:
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    tops=[max(g,key=lambda n:n.pitch) for g in groups]
    if len(tops)<4:return ["Insufficient independent upper melody"]
    flow=local_sleep_flow(tops)
    whole=local_sleep_flow(notes)
    concerns=list(flow["concerns"])
    if whole["loops"]:concerns.append("Repeated complete piano voicings at "+str(whole["loops"][:8]))
    found=[(k,round(tops[a].start,2),round(tops[b].start,2),tuple(n.pitch for n in tops[b:b+k]))
           for a,b,k in mechanical_motif_repeats(tops)]
    if found:concerns.append("Repeated same-pitch 4–8-note motif (mechanical recurrence; length, first time, repeat time, pitches): "+str(found[:5]))
    if flow["jumps"]:concerns.append("Upper melody register/touch changes at "+str(flow["jumps"][:8]))
    # Isolated large jumps inside a connected upper-hand phrase remain invalid.
    leaps=[(round(a.start,2),a.pitch,round(b.start,2),b.pitch,abs(b.pitch-a.pitch)) for a,b in zip(tops,tops[1:]) if b.start-a.end<2 and abs(b.pitch-a.pitch)>7]
    if leaps:concerns.append("Large connected melody leaps (from time, pitch, to time, pitch, semitones): "+str(leaps[:8]))
    # Assess the low register independently of the upper-hand line.
    low=sorted((n for n in notes if n.pitch<48),key=lambda n:n.start)
    muddy=[]
    for i,n in enumerate(low):
        for m in low[i+1:]:
            if m.start>=n.end:break
            if 0<abs(n.pitch-m.pitch)<7 and min(n.end,m.end)-m.start>.2:
                muddy.append(round(m.start,2))
    if muddy:concerns.append("Close overlapping bass intervals below C3 at "+str(muddy[:8]))
    return concerns

def musical_expression_review(notes,seconds):
    """Measure score-level musical expression; not an artistic listening verdict.
    Keep independent hands and assess only connected upper-line intervals."""
    import statistics
    from producer_brain import reference_wind_down
    ordered=sorted(notes,key=lambda n:(n.start,-n.pitch))
    groups=[]
    for n in ordered:
        if not groups or n.start-groups[-1][0].start>.08:groups.append([])
        groups[-1].append(n)
    upper=[max(g,key=lambda n:n.pitch) for g in groups if max(n.pitch for n in g)>=60]
    lower=[n for n in notes if n.pitch<60]
    pairs=[(a,b) for a,b in zip(upper,upper[1:]) if b.start-a.end<2]
    steps=[abs(b.pitch-a.pitch) for a,b in pairs]
    connected=sum(b.start-a.end<=.15 for a,b in pairs)/max(1,len(pairs))
    small=sum(0<d<=4 for d in steps)/max(1,len(steps))
    short=sum(n.end-n.start<.22 for n in upper)/max(1,len(upper))
    # Persistent minor seconds and tritones may be harsh; brief passing
    # dissonance and consonant open accompaniment are allowed.
    overlap=harsh=0.
    for i,n in enumerate(ordered):
        for m in ordered[i+1:]:
            if m.start>=n.end:break
            duration=min(n.end,m.end)-m.start
            if duration<.35:continue
            overlap+=duration
            if abs(n.pitch-m.pitch) in (1,6,13):harsh+=duration
    dissonance=harsh/max(overlap,1e-9)
    velocity_spread=max((n.velocity for n in upper),default=0)-min((n.velocity for n in upper),default=0)
    accents=[round(b.start,2) for a,b in pairs if b.velocity-a.velocity>14]
    ref=reference_wind_down(upper,seconds)
    concerns=[]
    if len(steps)>=8 and small<.55:concerns.append("Upper melody lacks stepwise or third-based movement")
    if len(pairs)>=8 and connected<.35:concerns.append("Upper melody sounds detached; use longer legato connections within phrases")
    if len(upper)>=8 and short>.20:concerns.append("Too many short upper notes; sustain the melody")
    if overlap>=5 and dissonance>.28:concerns.append("Persistent harsh harmonic intervals")
    if len(accents)>=3:concerns.append("Repeated abrupt melody accents at "+str(accents[:8]))
    return {"connected_fraction":connected,"small_interval_fraction":small,
            "short_note_fraction":short,"persistent_dissonance_fraction":dissonance,
            "upper_velocity_spread":velocity_spread,"accent_times":accents,
            "upper_mean_velocity":statistics.mean(n.velocity for n in upper) if upper else None,
            "lower_mean_velocity":statistics.mean(n.velocity for n in lower) if lower else None,
            "reference_phrase_review":ref["melody_rules"],"concerns":concerns,
            "scope":"Symbolic expression proxies; actual acoustic and human listening verification required"}

def resolve_key_releases(notes,bpm):
    """Release a key just before its next attack; do not change pitches or attacks.
    Reject simultaneous duplicate attacks and impossibly short re-strikes.
    Leave overlapping *different* keys untouched to preserve legato."""
    previous={}
    corrected=0
    # Leave at least two MIDI ticks between release and re-strike.
    gap=max(.005,2*60/(bpm*480))
    for note in sorted(notes,key=lambda n:(n.start,n.pitch)):
        prior=previous.get(note.pitch)
        if prior is not None:
            if note.start-prior.start<.04:
                raise ValueError(f"Simultaneous or excessively rapid repeated key {note.pitch} at {note.start:.3f}s")
            if prior.end>note.start-gap:
                release=note.start-gap
                if release-prior.start<.03:
                    raise ValueError(f"Unplayable same-key re-strike {note.pitch} at {note.start:.3f}s")
                prior.end=release
                corrected+=1
        previous[note.pitch]=note
    return corrected

def repair_repeated_melody(notes,seconds,bpm):
    """Bounded, deterministic harmonic variation of later repeated phrases.
    Never modify accompaniment, timing or velocity; only accept improvements.
    Restore the original pitches if a fully validated repair cannot be found."""
    import time
    from collections import Counter
    original=[n.pitch for n in notes]
    deadline=time.monotonic()+8
    def upper():
        groups=[]
        for n in sorted((n for n in notes if n.pitch>=60),key=lambda n:(n.start,-n.pitch)):
            if not groups or n.start-groups[-1][0].start>.08:groups.append([])
            groups[-1].append(n)
        return [max(g,key=lambda n:n.pitch) for g in groups]
    def duplicates(line):
        return mechanical_motif_repeats(line)
    def leaps(line):
        return [i for i in range(len(line)-1) if line[i+1].start-line[i].end<2 and abs(line[i+1].pitch-line[i].pitch)>7]
    def repairable(issue):
        return issue.startswith(("Repeated same-pitch","Large connected melody leaps"))
    def consonant(n,p):
        # Use only pitch classes already sounding in the accompaniment,
        # or supported consonant thirds/fifths/sixths above its bass.
        active=[m for m in notes if m is not n and m.pitch<60 and min(n.end,m.end)-max(n.start,m.start)>.20]
        if not active:return False
        bass=min(active,key=lambda m:m.pitch)
        if (p-bass.pitch)%12 not in (0,3,4,7,8,9):return False
        if any(abs(p-m.pitch) in (1,6,13) for m in active):return False
        if any(m is not n and m.pitch==p and min(n.end,m.end)-max(n.start,m.start)>.001 for m in notes):return False
        return True
    # Infer compatible pitch vocabulary from the whole score, not random notes.
    counts=Counter(n.pitch%12 for n in notes)
    vocabulary=set(counts)
    edits=[]
    for _ in range(12):
        line=upper()
        repeated=duplicates(line)
        jumps=leaps(line)
        if not repeated and not jumps:
            if not review_continuity(notes) and not musical_expression_review(notes,seconds)["concerns"]:
                return edits
            break
        if time.monotonic()>deadline:break
        targets=Counter(i for _,later,length in repeated for i in range(later,later+length))
        for j in jumps:
            targets[j]+=2
            targets[j+1]+=2
        best=None
        for i,_coverage in targets.most_common(20):
            n=line[i];old=n.pitch
            # A displaced note may require more than four semitones of correction.
            radius=12 if any(i in (j,j+1) for j in jumps) else 4
            for p in range(max(60,old-radius),min(72,old+radius)+1):
                if time.monotonic()>deadline:break
                if p==old or p%12 not in vocabulary or not consonant(n,p):continue
                # Avoid changing which note is the top of a simultaneous chord.
                if any(m is not n and abs(m.start-n.start)<=.08 and m.pitch>=p for m in notes):continue
                neighbors=line[max(0,i-1):i]+line[i+1:i+2]
                if any(abs(p-m.pitch)>7 for m in neighbors):continue
                n.pitch=p
                try:
                    revised=upper()
                    remaining=len(duplicates(revised))+len(leaps(revised))
                    if remaining>=len(repeated)+len(jumps):continue
                    issues=review_continuity(notes)
                    if any(not repairable(x) for x in issues):continue
                    expression=musical_expression_review(notes,seconds)
                    if expression["concerns"]:continue
                    cost=(remaining, sum(max(0,abs(p-m.pitch)-4) for m in neighbors),abs(p-old),-counts[p%12])
                    if best is None or cost<best[0]:best=(cost,n,old,p)
                finally:n.pitch=old
        if best is None:break
        _,n,old,p=best;n.pitch=p
        edits.append({"seconds":round(n.start,3),"from_pitch":old,"to_pitch":p})
    for n,p in zip(notes,original):n.pitch=p
    return []

def shape_opening_touch(notes,seconds):
    """Gentle first-minute performance, preserving melody, timing and phrasing."""
    # Cap unusually firm attacks with a slow, continuous rise in touch.
    # Never boost soft notes or quantise the pianist's timing.
    end=min(60.,float(seconds))
    if end<=0:return 0
    count=0
    previous={}
    for note in sorted(notes,key=lambda n:(n.start,-n.pitch)):
        if note.start>=end:continue
        x=max(0.,min(1.,note.start/end))
        eased=x*x*(3.-2.*x)
        voice="melody" if note.pitch>=60 else "support"
        # Keep the whole minute soft, with very modest development of touch.
        start_cap,end_cap=(34,45) if voice=="melody" else (30,38)
        cap=round(start_cap+(end_cap-start_cap)*eased)
        if note.pitch>=70:cap-=3
        prior=previous.get(voice)
        if prior and note.start-prior[0]<=12.:
            cap=min(cap,prior[1]+5)
        if note.velocity>cap:
            note.velocity=cap
            count+=1
        previous[voice]=(note.start,note.velocity)
    return count

def opening_score_review(notes,seconds):
    """Report pacing proxies without inventing a listening verdict."""
    window=min(60.,float(seconds))
    starts=[]
    upper=[]
    for n in sorted((n for n in notes if n.start<window),key=lambda n:(n.start,-n.pitch)):
        if not starts or n.start-starts[-1]>.08:starts.append(n.start)
        if n.pitch>=60 and (not upper or n.start-upper[-1].start>.08):upper.append(n)
    gaps=[b.start-a.start for a,b in zip(upper,upper[1:])]
    import statistics
    first=upper[0].start if upper else None
    return {"seconds":window,"onset_groups_per_second":len(starts)/max(.01,window),
            "upper_onsets_per_second":len(upper)/max(.01,window),
            "median_upper_spacing_seconds":statistics.median(gaps) if gaps else None,
            "first_melody_seconds":first,
            "scope":"Symbolic pacing metrics; not listening approval"}

def write_score(data,path,seconds,bpm,history=None):
    import pretty_midi as pm
    rows=data["notes"]
    if not isinstance(rows,list) or not 1<=len(rows)<=seconds*3.5:raise ValueError("Invalid composition note count")
    midi=pm.PrettyMIDI(initial_tempo=bpm,resolution=480)
    track=pm.Instrument(0)
    for row in sorted(rows,key=lambda r:(r["start"],r["pitch"])):
        p,v,t,e=(row[k] for k in ("pitch","velocity","start","end"))
        if type(p)!=int or type(v)!=int or not 36<=p<=72 or not 22<=v<=55 or not all(math.isfinite(x) for x in (t,e)) or not 0<=t<e<=seconds:raise ValueError("Composition note outside reference limits")
        track.notes.append(pm.Note(v,p,t,e))
    corrected=resolve_key_releases(track.notes,bpm)
    if corrected:print(f"PIANO PERFORMANCE: corrected {corrected} overlapping key releases",flush=True)
    if min(n.start for n in track.notes)>1.5 or max(n.end for n in track.notes)<seconds-5:raise ValueError("Composition does not cover requested duration")
    groups=[]
    for n in sorted(track.notes,key=lambda n:n.start):
        if not groups or n.start-groups[-1]>.08:groups.append(n.start)
    if len(groups)/seconds>2:raise ValueError(f"Wind-down onset rate {len(groups)/seconds:.2f}/s exceeds reference 2/s; use fewer distinct attacks")
    concerns=review_continuity(track.notes)
    repairs=[]
    if concerns and all(c.startswith(("Repeated same-pitch","Large connected melody leaps")) for c in concerns):
        repairs=repair_repeated_melody(track.notes,seconds,bpm)
        if repairs:
            print("LOCAL MUSICAL REPAIR: "+json.dumps(repairs),flush=True)
            concerns=review_continuity(track.notes)
    if concerns:raise ValueError("Melody continuity: "+"; ".join(concerns))
    opening_adjustments=shape_opening_touch(track.notes,seconds) if history is not None else 0
    expression=musical_expression_review(track.notes,seconds)
    if history is not None:expression["opening_pacing"]={**opening_score_review(track.notes,seconds),"softened_attacks":opening_adjustments}
    if expression["concerns"]:raise ValueError("Musical expression: "+"; ".join(expression["concerns"]))
    if history is not None:
        identity=melodic_identity(track.notes)
        comparisons=[dict(job=job,**melody_similarity(identity,old)) for job,old in history]
        duplicates=[x for x in comparisons if x["duplicate"]]
        if duplicates:
            closest=max(duplicates,key=lambda x:x["motif_coverage"])
            raise ValueError(f"Cross-song similarity: previous song {closest['job']} has similar melodic identity (interval motifs {closest['motif_coverage']:.0%}, opening contour {closest['opening_contour']:.0%}, opening rhythm {closest['opening_rhythm']:.0%}, joint gestures {closest['gesture_coverage']:.0%}); invent a new melodic theme and rhythmic phrasing, not a transposition")
        expression["cross_song_review"]={"compared":len(comparisons),"maximum_motif_coverage":max((x["motif_coverage"] for x in comparisons),default=0.),"status":"passed","scope":"Symbolic interval fingerprints; not proof of perceptual uniqueness"}
    midi.instruments.append(track)
    tmp=path.with_suffix(".tmp.mid");midi.write(str(tmp));os.replace(tmp,path)
    expression["local_motif_repairs"]=repairs
    expression["local_melody_repairs"]=repairs
    path.with_suffix(".expression.json").write_text(json.dumps(expression,indent=2))


def continuation_context(paths,offset,total):
    """Provide the established theme and exact preceding musical context."""
    import pretty_midi as pm
    from collections import Counter
    if not paths:return f"Full work duration {total}s. Establish the tonal centre and theme; this is the opening of a longer work, not a complete standalone song."
    first=pm.PrettyMIDI(str(paths[0]))
    last=pm.PrettyMIDI(str(paths[-1]))
    notes=[n for t in last.instruments for n in t.notes]
    end=max(n.end for n in notes)
    opening=melodic_identity([n for t in first.instruments for n in t.notes])["opening"]
    palette=Counter(n.pitch%12 for t in first.instruments for n in t.notes)
    tail=[{"pitch":n.pitch,"start_relative_to_boundary":round(n.start-(offset-(len(paths)-1)*300),3),"end_relative_to_boundary":round(n.end-(offset-(len(paths)-1)*300),3),"velocity":n.velocity} for n in notes if n.end>=end-24]
    return ("CONTINUATION overrides standalone opening and ending instructions. This is the next passage of ONE "+str(total)+" second work, at absolute time "+str(offset)+" seconds. Output local times starting at zero. Do not restart the introduction or cadence at this boundary. Continue the last sounding harmony and melody naturally, including a gentle nearby first upper pitch. Maintain the established tonal palette and develop the original theme with new interval and duration patterns, not an identical repeat. Only resolve the whole piece at its actual end. Original opening pitches: "+str(opening)+"; tonal pitch-class counts: "+str(dict(palette))+"; exact preceding tail notes relative to boundary: "+json.dumps(tail,separators=(",",":")))

def assemble_continuous_score(paths,target,total,bpm):
    """One MIDI timeline; no concatenated audio, repeated clips or intermediate fades."""
    import pretty_midi as pm
    midi=pm.PrettyMIDI(initial_tempo=bpm,resolution=480)
    track=pm.Instrument(0)
    offset=0
    for path in paths:
        part=pm.PrettyMIDI(str(path))
        notes=[n for t in part.instruments if not t.is_drum for n in t.notes]
        if not notes:raise ValueError("Empty continuation")
        span=min(300,total-offset)
        for n in notes:
            if n.start<span and n.end<=span+.005:
                track.notes.append(pm.Note(n.velocity,n.pitch,n.start+offset,min(total,n.end+offset)))
        offset+=span
    if offset!=total or not track.notes or max(n.end for n in track.notes)<total-5:raise ValueError("Incomplete long-form master")
    resolve_key_releases(track.notes,bpm)
    midi.instruments.append(track)
    tmp=target.with_suffix(".tmp.mid")
    midi.write(str(tmp));os.replace(tmp,target)

def validate_continuation(path,previous,span):
    import pretty_midi as pm
    new=[n for t in pm.PrettyMIDI(str(path)).instruments for n in t.notes]
    old=[n for t in pm.PrettyMIDI(str(previous)).instruments for n in t.notes]
    a=sorted((n for n in old if n.pitch>=60),key=lambda n:n.start)
    b=sorted((n for n in new if n.pitch>=60),key=lambda n:n.start)
    if not a or not b:raise ValueError("Continuation lacks melody")
    if abs(a[-1].pitch-b[0].pitch)>7:raise ValueError("Continuation boundary: choose a nearby first melody note")
    if span-a[-1].end+b[0].start>5:raise ValueError("Continuation boundary: avoid extended melodic silence")
    if melody_similarity(melodic_identity(old),melodic_identity(new))["duplicate"]:raise ValueError("Continuation duplicates earlier passage; develop new material")

def shorts_command(prompt,seconds,bpm,work,hook,feedback="",simplified=False):
    """Compact short-form score contract, independent of long-form prompting."""
    cmd,env=codex_command("",seconds,bpm,work)
    schema={"type":"object","properties":{"notes":{"type":"array","items":{"type":"array","items":{"type":"integer"},"minItems":4,"maxItems":4}}},"required":["notes"],"additionalProperties":False}
    (work/"schema.json").write_text(json.dumps(schema))
    # Integer centiseconds save tokens and preserve expressive timing.
    opening=[[n["pitch"],round(n["start"]*100),round(n["end"]*100),n["velocity"]] for n in hook["notes"]]
    cmd[-1:-1]=["-c",'model_reasoning_effort="low"']
    cmd[-1]=f"""Compose one original {seconds}s solo acoustic sleep piano short at {bpm} BPM. Return JSON notes as arrays [MIDI pitch,start centiseconds,end centiseconds,velocity]. Preserve this opening lead exactly: {json.dumps(opening,separators=(",",":"))}. Continue with two or three connected lyrical phrases, gentle stepwise melody, consonant slowly evolving harmony, sparse soft bass and natural legato decay. First melody within 0.6s. Pitch 36–72, velocity 22–48, upper melody 60–72, no connected leap above 7 semitones, no identical repeated phrases or overlapping same keys. Accompaniment softer than melody; no heavy opening chord, accents or busy runs. At most two attack groups per second, final note ends within five seconds of requested duration. No tools. Output only complete schema data. Request: {prompt[:600]}. Correction: {feedback[:400]}."""
    if simplified:cmd[-1]+=" Use fewer notes and a simpler two-hand texture, retaining the exact selected opening and complete duration."
    return cmd,env

def decode_shorts_score(data):
    rows=data["notes"]
    if not isinstance(rows,list):raise ValueError("Invalid compact score")
    out=[]
    for row in rows:
        if not isinstance(row,list) or len(row)!=4 or any(type(x)!=int for x in row):raise ValueError("Expected four integer note fields")
        p,t,e,v=row
        out.append({"pitch":p,"start":t/100,"end":e/100,"velocity":v})
    return {"notes":out}
