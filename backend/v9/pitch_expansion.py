"""Map staged expansion samples using independent waveform pitch measurement.
Release recordings remain catalogued but are not pitched sustain candidates.
No listening approval or production activation is implied.
"""
import hashlib,json,math,re,sys
from pathlib import Path
from collections import Counter
import numpy as np
import soundfile as sf
from scipy.signal import correlate,find_peaks,resample_poly

def label(row):
    title=row["title"]
    m=re.search(r"(?:^|_)([A-G])([#b]?)(-?\d+)_(vl\d+|v\d+|mf\d+|f\d+|p\d+)",title)
    if not m:return None
    pitch=12*(int(m[3])+1)+{"C":0,"D":2,"E":4,"F":5,"G":7,"A":9,"B":11}[m[1]]+{"":0,"#":1,"b":-1}[m[2]]
    articulation=row["source"].split("/")[-2]
    return pitch,m[4],articulation

def measure(x,sr,expected):
    x=x[:,int(np.argmax(np.mean(x*x,axis=0)))].astype(np.float64)
    # Measure stable early resonance, avoiding the initial transient.
    x=x[int(.08*sr):int(2.08*sr)]
    if len(x)<.12*sr:return None
    x-=np.mean(x)
    if np.sqrt(np.mean(x*x))<.0005:return None
    ac=correlate(x,x,mode="full",method="fft")[len(x)-1:]
    ac/=max(ac[0],1e-12)
    options=[]
    for key in (expected-12,expected,expected+12):
        if not 21<=key<=108:continue
        lag=sr/(440*2**((key-69)/12))
        lo=max(2,int(lag*.96));hi=min(len(ac)-2,int(lag*1.04)+1)
        if hi<=lo:continue
        for k in find_peaks(ac[lo-1:hi+1])[0]+lo-1:
            if k<lo or k>=hi or ac[k]<.45:continue
            d=ac[k-1]-2*ac[k]+ac[k+1]
            period=k+(.5*(ac[k-1]-ac[k+1])/d if abs(d)>1e-12 else 0)
            midi=69+12*math.log2(sr/period/440)
            if abs(midi-key)<=.45:options.append((key,midi,float(ac[k]),period))
    if not options:return None
    best=max(o[2] for o in options)
    key,midi,confidence,_=min((o for o in options if o[2]>=best*.9),key=lambda o:o[3])
    return dict(midi=key,measured_midi=midi,cents=100*(midi-key),periodicity=confidence,octave_offset=key-expected)

def main(root):
    rows=json.loads((root/"candidate-index.json").read_text())
    mapped=[];rejected=[]
    for row in rows:
        lab=label(row)
        path=root/row["path"]
        if hashlib.sha256(path.read_bytes()).hexdigest()!=row["id"]:raise RuntimeError("Checksum mismatch")
        if "/Rel/" in row["source"]:
            rejected.append({"title":row["title"],"reason":"release_only"});continue
        if not lab:
            rejected.append({"title":row["title"],"reason":"unparsed_label"});continue
        x,sr=sf.read(path,dtype="float32",always_2d=True)
        m=measure(x,sr,lab[0])
        if not m:
            rejected.append({"title":row["title"],"reason":"pitch_not_confirmed"});continue
        mapped.append({**row,**m,"filename_midi":lab[0],"dynamic_label":lab[1],"articulation":lab[2],"pitch_verified":True})
    report={}
    for instrument in sorted({r["instrument"] for r in rows}):
        bank=[r for r in mapped if r["instrument"]==instrument]
        keys=sorted({r["midi"] for r in bank})
        report[instrument]={"mapped":len(bank),"keys":keys,"octave_offsets":dict(Counter(str(r["octave_offset"]) for r in bank)),"articulations":dict(Counter(r["articulation"] for r in bank)),"listening_review":"pending"}
        # Original pitches only; no pitch shifting in audition.
        preferred=[r for r in bank if r["articulation"] in ("NoSus","susNV","susvib","Concert Harp")]
        preferred=preferred or bank
        if not preferred:continue
        unique=sorted({r["midi"] for r in preferred})
        keys_demo=unique[::max(1,len(unique)//8)][:8]
        bus=np.zeros((48000*(3*len(keys_demo)+1),2),np.float32)
        for i,key in enumerate(keys_demo):
            row=next(r for r in preferred if r["midi"]==key)
            x,sr=sf.read(root/row["path"],dtype="float32",always_2d=True)
            g=math.gcd(sr,48000);x=resample_poly(x,48000//g,sr//g,axis=0)
            x=x[:120000].copy()
            if x.shape[1]==1:x=np.repeat(x,2,axis=1)
            k=min(len(x)//2,9600)
            if k:x[-k:]*=np.linspace(1,0,k)[:,None]
            x*=min(4,.2/max(float(np.max(np.abs(x))),1e-8))
            start=i*144000;bus[start:start+len(x)]+=x
        sf.write(root/(instrument+"-audition.wav"),bus,48000,subtype="PCM_24")
    (root/"pitch-map.json").write_text(json.dumps(mapped,indent=2))
    (root/"pitch-review.json").write_text(json.dumps({"instruments":report,"excluded":rejected,"activation":"staged_only"},indent=2))
    print(json.dumps(report,indent=2))
if __name__=="__main__":main(Path(sys.argv[1]))
