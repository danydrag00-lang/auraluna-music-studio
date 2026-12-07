"""Stage pinned CC0 acoustic WAV archives for private Auraluna asset storage.
Never overwrites existing instrument banks or enables unreviewed recordings.
"""
import argparse, hashlib, json, shutil, tempfile, urllib.request, zipfile
from pathlib import Path
import soundfile as sf
import numpy as np
BASE="https://github.com/facebookincubator/Meta-open-sound/releases/download/"
BANKS={
 "meta_piano":("meta-piano","0536f29ea2342fe63571d3031e9c8edde2558f6abf7f31ebc866dee3a635bf60",352,752311261),
 "meta_nylon_guitar":("meta-nylon-guitar","e7fa168b97a72ecc1257917f85cb524fe7c2e1f098dfdcaf8f5c0e29cabe768e",348,423127309),
 "meta_steel_guitar":("meta-steel-guitar","caaa8a9c07217f4a82d1dfd9f5657c286155464b66bf4dd27797811c2558a909",375,663385210),
}
def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()
def install(name,root,archive=None):
    slug,digest,count,size=BANKS[name]
    root=Path(root)
    dest=root/"acoustic_v2"/name
    if dest.exists():raise RuntimeError("Bank already exists; inspect or remove explicitly before reinstalling")
    dest.parent.mkdir(parents=True,exist_ok=True)
    url=BASE+slug+"-v1.0.0/meta-open-sound-"+slug+"-wav.zip"
    if shutil.disk_usage(dest.parent).free<size*3+128*1024**2:raise RuntimeError("Insufficient free storage for staging")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        tmp=Path(tmp);source=Path(archive) if archive else tmp/"source.zip"
        if archive is None:
            with urllib.request.urlopen(url,timeout=120) as response,source.open("wb") as f:
                copied=0
                for block in iter(lambda:response.read(1024*1024),b""):
                    copied+=len(block)
                    if copied>size:raise RuntimeError("Archive exceeds expected release size")
                    f.write(block)
        if source.stat().st_size!=size or sha(source)!=digest:raise RuntimeError("Source release checksum mismatch")
        stage=tmp/"bank";stage.mkdir()
        records=[]
        with zipfile.ZipFile(source) as z:
            entries=[i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".wav") and "__MACOSX" not in i.filename]
            if len(entries)!=count or sum(i.file_size for i in entries)>size*3:raise RuntimeError("Unexpected release inventory")
            for entry in entries:
                filename=Path(entry.filename).name
                target=stage/filename
                if target.exists():raise RuntimeError("Duplicate sample name")
                with z.open(entry) as src,target.open("wb") as dst:shutil.copyfileobj(src,dst)
                info=sf.info(target)
                if info.samplerate!=48000 or info.subtype!="PCM_24" or info.channels not in (1,2) or info.duration<=0:raise RuntimeError("Unexpected WAV format: "+filename)
                peak=0.;energy=0.;n=0
                for x in sf.blocks(target,blocksize=65536,dtype="float32",always_2d=True):
                    if not np.isfinite(x).all():raise RuntimeError("Invalid samples: "+filename)
                    peak=max(peak,float(np.max(np.abs(x))));energy+=float(np.sum(x*x,dtype=np.float64));n+=x.size
                rms=(energy/max(n,1))**.5
                records.append(dict(file=filename,sha256=sha(target),seconds=info.duration,channels=info.channels,peak=peak,rms=rms,review_required=bool(peak>=.99999 or rms<1e-5)))
        manifest=dict(bank=name,release="v1.0.0",source=url,source_sha256=digest,creator="Meta Creative Audio",license="CC0-1.0",license_url="https://creativecommons.org/publicdomain/zero/1.0/",commercial_use=True,attribution_required=False,activation="staged_only",listening_review="pending",samples=records)
        (stage/"manifest.json").write_text(json.dumps(manifest,indent=2))
        stage.rename(dest)
    print("STAGED",dest,"samples",count,"flagged",sum(r["review_required"] for r in records))
    return dest
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("bank",choices=BANKS);p.add_argument("--root",type=Path,required=True);p.add_argument("--archive",type=Path)
    a=p.parse_args();install(a.bank,a.root,a.archive)
