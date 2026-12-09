"""Experimental inference for the Vienna-trained GRU. No learned pedal control."""
import json, sys
from pathlib import Path
import numpy as np
import pretty_midi as pm
import torch
from train import Pianist, features

def main():
    req=json.loads(Path(sys.argv[1]).read_text())
    midi=pm.PrettyMIDI(req["source"])
    if any(t.is_drum or t.program!=0 for t in midi.instruments):
        raise ValueError("Solo piano required")
    notes=sorted([n for t in midi.instruments for n in t.notes],key=lambda n:(n.start,n.pitch))
    if not notes:raise ValueError("Empty composition")
    seconds=float(req["seconds"])
    bpm=float(midi.estimate_tempo()) if len(notes)>2 else 60.
    bpm=float(np.clip(bpm,30,140))
    beat=60/bpm
    raw=np.array([[n.start/beat,n.end/beat,n.pitch] for n in notes])
    # Quantize only the score representation; retain the input note durations.
    score=raw.copy()
    score[:,0]=np.round(score[:,0]*16)/16
    score[:,1]=np.maximum(score[:,0]+1/16,np.round(score[:,1]*16)/16)
    model=Pianist()
    model.load_state_dict(torch.load(req["checkpoint"],map_location="cpu",weights_only=True))
    model.eval();torch.set_num_threads(2)
    with torch.inference_mode():
        y=model(torch.from_numpy(features(score))[None])[0].numpy()
    if not np.isfinite(y).all():raise ValueError("Invalid model prediction")
    groups,ix=np.unique(score[:,0],return_inverse=True)
    tempo=np.array([np.median(y[ix==i,0]) for i in range(len(groups))])
    intervals=np.diff(groups)*beat*np.exp(np.clip(tempo[1:],-.45,.45))
    timeline=np.r_[groups[0]*beat,groups[0]*beat+np.cumsum(intervals)]
    starts=timeline[ix]+np.clip(y[:,1],-.12,.12)*beat
    durations=(raw[:,1]-raw[:,0])*beat*np.exp(np.clip(y[:,2],-1.2,1.2))
    ends=starts+durations
    # Fit the requested section, without discarding any notes.
    scale=min(1.,(seconds-.02)/max(float(ends.max()),.02))
    starts=np.clip(starts*scale,0,seconds-.02)
    ends=np.minimum(seconds,np.maximum(starts+.01,ends*scale))
    out=pm.PrettyMIDI()
    for tr in midi.instruments:
        new=pm.Instrument(0)
        for i,n in enumerate(notes):
            if n not in tr.notes:continue
            new.notes.append(pm.Note(int(np.clip(round(y[i,3]*127),1,127)),n.pitch,float(starts[i]),float(ends[i])))
        # Preserve source pedal controls, but do not claim they were learned.
        for c in tr.control_changes:
            if c.number==64:
                mapped=float(np.interp(c.time/beat,groups,timeline))*scale
                new.control_changes.append(pm.ControlChange(64,c.value,float(np.clip(mapped,0,seconds))))
        if new.notes:out.instruments.append(new)
    out.write(req["output"])
if __name__=="__main__":main()
