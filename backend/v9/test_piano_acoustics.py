"""Controlled acoustic diagnostic, not a neural composition or artistic approval."""
import argparse
from pathlib import Path
import numpy as np
import soundfile as sf
import pretty_midi as pm
from expansion_render import index, bank_directory, dynamic, read, render, SR

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--expansion",required=True)
    p.add_argument("--output",required=True)
    a=p.parse_args()
    out=Path(a.output)
    out.mkdir(parents=True,exist_ok=True)
    rows=index(a.expansion,"steinway_b")
    # Use an actual recorded pitch in the middle register.
    r=min(rows,key=lambda r:(abs(r["midi"]-60),abs(dynamic(r)-45),r["id"]))
    pitch=r["midi"]
    velocity=dynamic(r)
    raw=read(str(bank_directory(a.expansion,"steinway_b")/r["path"]),r["id"])
    n=pm.Note(velocity,pitch,0.,3.)
    rendered=render(a.expansion,"steinway_b",[n],SR*5,np.random.default_rng(42),solo_sleep=True)
    # Equal peak level for listening, no mastering or room effect.
    for name,x in (("01_source_recording",raw),("02_rendered_single_note",rendered)):
        x=x*(.25/max(float(np.max(np.abs(x))),1e-9))
        sf.write(out/(name+".wav"),x,SR,subtype="PCM_24")
    # Original diagnostic chord, no reference melody or trained output.
    notes=[pm.Note(38,p,0.,2.5) for p in (48,55,64)]
    notes += [pm.Note(46,67,1.0,2.5)]
    notes += [pm.Note(38,p,3.,5.5) for p in (50,57,65)]
    notes += [pm.Note(45,69,4.,5.5)]
    chord=render(a.expansion,"steinway_b",notes,SR*8,np.random.default_rng(42),solo_sleep=True)
    sf.write(out/"03_rendered_chords.wav",chord*(.25/max(float(np.max(np.abs(chord))),1e-9)),SR,subtype="PCM_24")
    print("Diagnostic pitch:",pitch,"velocity:",velocity)
    print("Acoustic diagnostic files:",out)
if __name__=="__main__":
    main()
