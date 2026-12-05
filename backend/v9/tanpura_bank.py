"""Prepare a user-supplied CC0 Tanpura original, preserving its recorded tuning."""
import argparse, hashlib, json, subprocess
from pathlib import Path
import numpy as np
import soundfile as sf

SOURCE="https://freesound.org/people/iluppai/sounds/148850/"
def install(source,root):
    source,root=Path(source),Path(root)
    info=sf.info(source)
    if info.channels!=2 or not 22.6<=info.duration<=22.9 or info.samplerate!=44100:
        raise ValueError("Expected original Tanpura in E stereo WAV, 44.1 kHz, 22.764 seconds")
    dest=root/"instruments/tanpura"
    dest.mkdir(parents=True,exist_ok=True)
    target=dest/"tanpura_e.wav"
    subprocess.run(["ffmpeg","-n","-v","error","-i",str(source),"-ar","48000","-c:a","pcm_s24le",str(target)],check=True)
    x,sr=sf.read(target,dtype="float32",always_2d=True)
    if not np.isfinite(x).all() or np.sqrt(np.mean(x*x))<.0005 or np.max(np.abs(x))>=.99999:
        target.unlink()
        raise ValueError("Invalid, silent or clipped recording")
    licences=root/"licenses";licences.mkdir(exist_ok=True)
    (licences/"tanpura.json").write_text(json.dumps(dict(category="instruments/tanpura",creator="iluppai",source=SOURCE,license="CC0-1.0",license_url="https://creativecommons.org/publicdomain/zero/1.0/",commercial_use=True,source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),tonic="E",listening_review="pending",provenance="Operator must supply the original downloaded file; metadata alone does not establish identity."),indent=2))
    return target

def render(recording,frames,sr=48000):
    """Constant-sum crossfades maintain the recorded pitch and natural plucking."""
    x=np.asarray(recording,dtype=np.float32)
    if x.ndim!=2 or x.shape[1]!=2 or len(x)<sr*4 or frames<=0 or not np.isfinite(x).all():
        raise ValueError("Invalid Tanpura recording")
    fade=min(sr*2,len(x)//4)
    out=np.zeros((frames,2),np.float32)
    n=min(frames,len(x));out[:n]=x[:n]
    ramp=np.linspace(0,1,fade,dtype=np.float32)[:,None]
    while n<frames:
        out[n-fade:n]=out[n-fade:n]*(1-ramp)+x[:fade]*ramp
        count=min(len(x)-fade,frames-n)
        out[n:n+count]=x[fade:fade+count];n+=count
    edge=min(sr,frames//2)
    if edge:
        out[:edge]*=np.linspace(0,1,edge,dtype=np.float32)[:,None]
        out[-edge:]*=np.linspace(1,0,edge,dtype=np.float32)[:,None]
    return out

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("root",type=Path)
    a=p.parse_args();print(install(a.source,a.root))
