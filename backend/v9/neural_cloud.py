"""Isolated cloud entry point for the trained solo sleep beta."""
import hashlib, json, os, shutil, subprocess, sys
from pathlib import Path
from ctypes.util import find_library
from request import normalize, command

def main():
    r=normalize(json.loads(Path(sys.argv[1]).read_text()))
    if r["engine"]!="trained": raise ValueError("Expected trained engine")
    inputs=Path("/kaggle/input")
    weights=[p for p in inputs.rglob("model.safetensors") if "auraluna-trained-model-v1" in p.parts and (p.parent/"config.json").is_file()]
    assets=[p.parent for p in inputs.rglob("expansion-index.json") if "auraluna-premium-acoustic-assets-v2" in p.parts]
    if len(weights)!=1 or len(assets)!=1: raise RuntimeError("Expected unique private trained model and acoustic expansion mounts")
    weight=weights[0]
    manifest=json.loads((weight.parent/"manifest.json").read_text())
    entries=manifest["files"]
    row=next(x for x in entries if x["name"]==weight.name)
    digest=hashlib.sha256()
    with weight.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""): digest.update(block)
    if digest.hexdigest()!=row["sha256"]: raise RuntimeError("Model checksum mismatch")
    root=Path("/kaggle/temp/auraluna-neural")
    for n in ("models","instruments","nature","licenses","jobs","productions","logs"): (root/n).mkdir(parents=True,exist_ok=True)
    source=Path("/kaggle/temp/skytnt-source")
    if not source.exists(): subprocess.run(["git","clone","https://github.com/SkyTNT/midi-model.git",str(source)],check=True)
    subprocess.run(["git","-C",str(source),"checkout","--detach","f504d5cb58f769ab0f2909c679238f6621034573"],check=True)
    if not find_library("fluidsynth") or not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        subprocess.run(["apt-get","update","-qq"],check=True)
        subprocess.run(["apt-get","install","-y","-qq","fluidsynth","libfluidsynth-dev","ffmpeg"],check=True)
    subprocess.run([sys.executable,"-m","pip","install","-q","transformers==4.46.3","peft==0.13.2","gradio==5.9.1","huggingface_hub==0.36.2","pyfluidsynth","pretty_midi","soundfile","scipy","safetensors","tqdm"],check=True)
    env=dict(os.environ,AURALUNA_ROOT=str(root),AURALUNA_EXPANSION=str(assets[0]),AURALUNA_ACOUSTIC_V2=str(assets[0]),AURALUNA_SKYTNT_SOURCE=str(source),AURALUNA_SKYTNT_WEIGHTS=str(weight))
    subprocess.run([sys.executable,"-c","import sys;sys.path.insert(0,sys.argv[1]);import app,pretty_midi,fluidsynth",str(source)],env=env,check=True)
    # Optional private checkpoint in the existing acoustic dataset mount.
    # Never enable unreviewed model files automatically.
    soft_candidates=[p for p in inputs.rglob("manifest.json") if "auraluna-soft-pianist-v1" in p.parts]
    if len(soft_candidates)>1:raise RuntimeError("Multiple private soft pianist manifests")
    soft=soft_candidates[0] if soft_candidates else assets[0]/"soft_pianist"/"manifest.json"
    if soft.is_file() and r.get("preset")=="deep_sleep" and r.get("instruments")==["steinway_b"]:
        data=json.loads(soft.read_text())
        if data.get("experimental_activation") is True and r["seconds"]<=min(60,int(data.get("maximum_test_seconds",60))):
            from piano_provider import configuration
            provider=Path(__file__).resolve().with_name("soft_piano_adapter.py")
            configuration(provider,soft,"deep_sleep")
            env["AURALUNA_PIANIST_PROVIDER"]=str(provider)
            env["AURALUNA_PIANIST_MANIFEST"]=str(soft)
            print("AURALUNA STAGE: opt-in experimental soft pianist",flush=True)
    print("AURALUNA STAGE: neural composition and acoustic rendering",flush=True)
    subprocess.run(command(r,70),env=env,check=True)
    folder=root/"jobs"/r["job"]/"variation_1"
    report=json.loads((folder/"completed.json").read_text())
    if report["quality"]["release_verification"]["status"]!="verified": raise RuntimeError("Technical release rejected")
    output=Path("/kaggle/working/results")
    output.mkdir(parents=True,exist_ok=True)
    for name in ("music."+r["format"],"completed.json","licences.json"):
        shutil.copy2(folder/name,output/("variation_1_"+name))
    print("AURALUNA COMPLETE",flush=True)
if __name__=="__main__": main()
