"""Extract aligned note-level performance targets. CC BY 4.0 source; retain attribution."""
import argparse, hashlib, json, re
from pathlib import Path
import numpy as np

REVISION="1033ade0899bfd03a89f370c9ad5d8443ddccd3e"
SOURCE="https://github.com/CPJKU/vienna4x22"
PATTERN=re.compile(r"^snote\(.*?,(-?\d+\.\d+),(-?\d+\.\d+),\[[^\]]*\]\)-note\([^,]+,(\d+),(\d+),(\d+),(\d+),[^)]*\)\.$")

def extract(path):
    raw=path.read_text(encoding="utf-8",errors="replace")
    rows=[]
    units=float(re.search(r"info\(midiClockUnits,(\d+)\)",raw)[1])
    rate=float(re.search(r"info\(midiClockRate,(\d+)\)",raw)[1])
    tick=rate/units/1e6
    for line in raw.splitlines():
        m=PATTERN.fullmatch(line)
        if m:
            a,b,p,on,off,v=map(float,m.groups())
            if b>a and off>on and 21<=p<=108 and 1<=v<=127:
                rows.append((a,b,p,on*tick,off*tick,v))
    if len(rows)<30:raise ValueError("Insufficient aligned notes: "+path.name)
    x=np.asarray(sorted(rows,key=lambda n:(n[0],n[2])),dtype=np.float64)
    return x

def main():
    p=argparse.ArgumentParser()
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    paths=sorted((a.source/"match").glob("*.match"))
    if len(paths)!=88:raise ValueError("Expected 88 source alignments")
    a.output.mkdir(parents=True,exist_ok=True)
    records=[]
    for path in paths:
        x=extract(path)
        piece,performer=path.stem.rsplit("_",1)
        target=a.output/(path.stem+".npz")
        np.savez_compressed(target,notes=x)
        records.append({"file":target.name,"piece":piece,"performer":performer,"notes":len(x),"source_sha256":hashlib.sha256(path.read_bytes()).hexdigest()})
    (a.output/"inventory.json").write_text(json.dumps({"source":SOURCE,"revision":REVISION,"license":"CC-BY-4.0","attribution":"Vienna 4x22 Piano Corpus, Department of Computational Perception, Johannes Kepler University Linz; https://doi.org/10.21939/4X22","columns":["score_onset_beats","score_offset_beats","pitch","performed_onset_seconds","performed_offset_seconds","velocity"],"records":records,"pedal_targets":False},indent=2))
    print("Prepared",len(records),"performances;",sum(r["notes"] for r in records),"aligned notes")

if __name__=="__main__":main()
