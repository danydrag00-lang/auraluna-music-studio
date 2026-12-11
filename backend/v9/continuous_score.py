"""Master score ownership for long local piano productions.
Only the composition stage generates notes. Render views never compose.
"""
import os
import json
from pathlib import Path

def append_phrase(master, phrase, offset, duration):
    import pretty_midi as pm
    source=pm.PrettyMIDI(str(phrase))
    if any(t.is_drum or t.program!=0 for t in source.instruments):
        raise ValueError("Continuous score requires solo piano")
    if not master.instruments:master.instruments.append(pm.Instrument(0))
    track=master.instruments[0]
    notes=[n for t in source.instruments for n in t.notes]
    if not notes:raise ValueError("Empty continuation")
    for n in notes:
        if 0<=n.start<min(n.end,duration):
            track.notes.append(pm.Note(n.velocity,n.pitch,offset+n.start,offset+min(n.end,duration)))
    for t in source.instruments:
        track.control_changes.extend(pm.ControlChange(cc.number,cc.value,offset+cc.time) for cc in t.control_changes if 0<=cc.time<duration)
    return master

def render_view(master,start,duration,output):
    import pretty_midi as pm
    view=pm.PrettyMIDI(initial_tempo=44,resolution=480)
    track=pm.Instrument(0)
    for t in master.instruments:
        for n in t.notes:
            if n.end>start and n.start<start+duration:
                lo=max(0.,n.start-start);hi=min(duration,n.end-start)
                if hi>lo:track.notes.append(pm.Note(n.velocity,n.pitch,lo,hi))
    # Carry actual pedal state across render boundaries; do not synthesize pedal gestures.
    for t in master.instruments:
        controls=sorted((cc for cc in t.control_changes if cc.number==64),key=lambda cc:cc.time)
        prior=[cc for cc in controls if cc.time<start]
        if prior:track.control_changes.append(pm.ControlChange(64,prior[-1].value,0.))
        track.control_changes.extend(pm.ControlChange(64,cc.value,cc.time-start) for cc in controls if start<=cc.time<start+duration)
    if not track.notes:raise ValueError("Empty render window")
    view.instruments.append(track)
    view.write(str(output))

def build_master(folder,seconds,phrase_seconds,request,provider,seed_for_phrase):
    import pretty_midi as pm
    from producer_brain import produce
    folder=Path(folder)
    final=folder/"master_score.mid"
    if final.exists():
        score=pm.PrettyMIDI(str(final))
        if score.get_end_time()<seconds-2:raise RuntimeError("Incomplete master score")
        return score
    score=pm.PrettyMIDI(initial_tempo=request["bpm"],resolution=480)
    first=None
    # Equal-size continuation spans avoid an undersized final neural request.
    import math
    count=math.ceil(seconds/phrase_seconds)
    span=seconds/count
    for i in range(count):
        phrase=folder/f"score_phrase_{i:04d}.mid"
        if not phrase.exists():
            previous=folder/"score_context.mid"
            if i:score.write(str(previous))
            for attempt in range(4):
                candidate=phrase.with_suffix(".candidate.mid")
                candidate.unlink(missing_ok=True)
                try:
                    review=produce(dict(request,seconds=span,continuous_music=True,compare_candidates=True,
                                 previous_midi=str(previous) if i else None,
                                 reference_midi=str(first) if first else None,
                                 seed=seed_for_phrase(i,attempt),retry=attempt),
                            candidate,provider,candidates=2)
                    audit=phrase.with_suffix('.review.json')
                    temporary=audit.with_suffix('.tmp')
                    temporary.write_text(json.dumps(review,indent=2))
                    os.replace(temporary,audit)
                    os.replace(candidate,phrase)
                    break
                except (ValueError,RuntimeError) as exc:
                    print(f"Score continuation {i+1}: {exc}",flush=True)
                    if attempt==3:raise
        if first is None:first=phrase
        append_phrase(score,phrase,i*span,span)
        print(f"Master score: continuation {i+1}/{count} saved",flush=True)
    if score.get_end_time()<seconds-2:raise RuntimeError("Incomplete master score")
    temp=folder/"master_score.part.mid"
    score.write(str(temp));os.replace(temp,final)
    return score
