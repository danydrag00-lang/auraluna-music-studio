"""Install pinned SkyTNT source and compact pretrained weights for Kaggle."""
import os,sys,shutil,subprocess
from pathlib import Path

def install(root):
    root=Path(root)/"models"/"skytnt"
    root.mkdir(parents=True,exist_ok=True)
    source=root/"source"
    revision="f504d5cb58f769ab0f2909c679238f6621034573"
    if shutil.disk_usage(root).free<2*1024**3 and not (root/"weights"/"model.safetensors").exists():
        raise RuntimeError("Need at least 2 GiB free for trained composer setup")
    if not (source/".git").exists():
        subprocess.run(["git","clone","https://github.com/SkyTNT/midi-model.git",str(source)],check=True)
    subprocess.run(["git","-C",str(source),"checkout","--detach",revision],check=True)
    subprocess.run([sys.executable,"-m","pip","install","--no-cache-dir","transformers==4.46.3","peft==0.13.2","gradio==5.9.1","safetensors","tqdm","huggingface_hub==0.36.2","pretty_midi","pyfluidsynth"],check=True)
    from huggingface_hub import hf_hub_download
    weights=root/"weights"
    for name in ("config.json","model.safetensors"):
        hf_hub_download("skytnt/midi-model-tv2o-medium",filename=name,revision="0f8f265",local_dir=str(weights))
    os.environ["AURALUNA_SKYTNT_SOURCE"]=str(source)
    os.environ["AURALUNA_SKYTNT_WEIGHTS"]=str(weights/"model.safetensors")
    import torch
    print("Trained composer device:", "cuda" if torch.cuda.is_available() else "cpu", flush=True)
    print("Trained model files installed; inference not yet verified",flush=True)
