"""Experimental soft touch provider. No learned timing, pedal or composition claims."""
import json, sys
from pathlib import Path
import numpy as np
import pretty_midi as pm


def main(request):
    r=json.loads(Path(request).read_text())
    checkpoint=json.loads(Path(r['checkpoint']).read_text())
    m,report=checkpoint['model'],checkpoint['report']
    if m['architecture']!='9-10-4 tanh MLP' or report['license']!='CC-BY-4.0':
        raise ValueError('Unexpected checkpoint')
    if r['style']!='deep_sleep':raise ValueError('Soft sleep only')
    if not all(report['trained_test_mae'][i]<report['baseline_test_mae'][i] for i in (0,1)):
        raise ValueError('Soft touch or articulation failed baseline')
    midi=pm.PrettyMIDI(r['source'])
    if any(t.is_drum or t.program!=0 for t in midi.instruments):raise ValueError('Solo piano only')
    notes=sorted((n for t in midi.instruments for n in t.notes),key=lambda n:(n.start,n.pitch))
    if not notes or any(not 21<=n.pitch<=108 for n in notes):raise ValueError('Invalid piano score')
    bpm=float(midi.get_tempo_changes()[1][0]); beat=60/bpm
    groups=[]
    for n in notes:
        if not groups or n.start-groups[-1][0].start>.04:groups.append([])
        groups[-1].append(n)
    tops=[max(n.pitch for n in g) for g in groups]
    w1,b1,w2,b2,base,scale=(np.asarray(m[k],dtype=float) for k in ('w1','b1','w2','b2','baseline','scales'))
    for i,g in enumerate(groups):
        onset=round(g[0].start/beat*16)/16
        gap=max(0,onset-round(groups[i-1][0].start/beat*16)/16) if i else 0
        top=tops[i];prev=tops[max(0,i-1)];nxt=tops[min(len(tops)-1,i+1)]
        for n in g:
            dur=n.end-n.start
            x=np.array([(n.pitch-60)/24,np.clip(np.log(max(.01,dur/beat)),-3,3),np.log1p(gap),len(g)/8,(n.pitch-top)/24,np.sin(2*np.pi*onset),np.cos(2*np.pi*onset),(top-prev)/24,(nxt-top)/24])
            y=(w2@np.tanh(w1@x+b1)+b2)*scale+base
            if not np.isfinite(y).all():raise ValueError('Nonfinite model output')
            # Conservative blend; do not change onset, pitch or pedal.
            n.velocity=int(np.clip(round(.5*n.velocity+.5*127*y[0]),18,55))
            n.end=min(float(r['seconds']),n.start+dur*float(np.clip(.5+.5*np.exp(np.clip(y[1],-2,2)),.65,1.25)))
    for pitch in set(n.pitch for n in notes):
        seq=[n for n in notes if n.pitch==pitch]
        for a,b in zip(seq,seq[1:]):
            if b.start<=a.start+.005:raise ValueError('Duplicate key onset')
            a.end=min(a.end,b.start)
    midi.write(r['output'])

if __name__=='__main__':main(sys.argv[1])
