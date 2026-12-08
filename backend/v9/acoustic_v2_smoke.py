"""Render independent original acoustic V2 audition clips using the mounted dataset."""
import argparse,json,hashlib
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import soundfile as sf
from acoustic_v2_render import index,render,COUNTS,SR

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("/kaggle/input"))
    p.add_argument("--out",type=Path,default=Path("/kaggle/working/acoustic-v2-test"))
    a=p.parse_args()
    roots=[f.parent for f in a.root.rglob("instrument_sample_map.json") if all((f.parent/b).is_dir() for b in COUNTS)]
    if len(roots)!=1:raise RuntimeError("Expected one mounted Acoustic V2 dataset")
    root=roots[0];a.out.mkdir(parents=True,exist_ok=True)
    report={}
    for bank in COUNTS:
        mapping=index(bank,str(root))
        for records in mapping.values():
            for r in records:
                path=root/bank/r["file"]
                if hashlib.sha256(path.read_bytes()).hexdigest()!=r["sha256"]:raise RuntimeError("Checksum mismatch: "+path.name)
        notes=[]
        for i,pitch in enumerate([48,55,60,64,67,64,62,60,53,57,60,65,64,60,55,48]):
            start=.4+i*.82
            notes.append(SimpleNamespace(pitch=pitch,start=start,end=start+.72,velocity=35+i%4*7))
        audio=render(root,bank,notes,SR*16,np.random.default_rng(42))
        peak=float(np.max(np.abs(audio)));rms=float(np.sqrt(np.mean(audio**2)))
        if not np.isfinite(audio).all() or peak<1e-5 or rms<1e-6:raise RuntimeError("Silent or invalid audition: "+bank)
        audio*=min(8.,.5/peak)
        sf.write(a.out/(bank+".wav"),audio,SR,subtype="PCM_24")
        report[bank]={"status":"technical_render_passed","samples":COUNTS[bank],"peak_before_gain":peak,"rms_before_gain":rms,"listening_review":"pending"}
    (a.out/"report.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
if __name__=="__main__":main()
