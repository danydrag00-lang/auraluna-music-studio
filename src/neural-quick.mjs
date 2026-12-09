const $=id=>document.getElementById(id);
function refresh(){
 const seconds=Number($("neural-seconds").value);
 const format=$("neural-format").value;
 if(![30,60,120,1800,3600].includes(seconds)||!["m4a","wav","flac"].includes(format))return;
 const long=seconds>120;
 if(long && format!=="m4a"){$("neural-format").value="m4a";return refresh();}
 $("neural-format").disabled=long;
 $("neural-status").textContent=long?"Experimental long neural production. CPU inference may take hours; resume using the same job ID. No repeated audio loop.":"Run in Kaggle with both private datasets attached.";
 const job="neural"+seconds+"sleep"+Date.now().toString(36);
 $("neural-code").value=`import os, sys, base64, subprocess
from pathlib import Path
from kaggle_secrets import UserSecretsClient
from IPython.display import Audio, FileLink, display
repo=Path("/kaggle/working/auraluna-music-studio")
root=Path("/kaggle/working/Auraluna-V9")
source=Path("/kaggle/working/skytnt-source")
weights=Path("/kaggle/input/datasets/dhanushdrag/auraluna-trained-model-v1/model.safetensors")
assets=Path("/kaggle/input/datasets/dhanushdrag/auraluna-premium-acoustic-assets-v2/Acoustic-Archives")
# Verify permanent datasets before downloading anything.
if not weights.is_file():
    raise RuntimeError("Attach private Kaggle dataset auraluna-trained-model-v1; missing "+str(weights))
if not assets.is_dir():
    raise RuntimeError("Attach private Kaggle dataset auraluna-premium-acoustic-assets-v2; missing "+str(assets))
print("PERMANENT DATASETS READY",flush=True)
env=dict(os.environ)
env.update(GIT_CONFIG_COUNT="1",GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",GIT_CONFIG_VALUE_0="Authorization: Basic "+base64.b64encode(("x-access-token:"+UserSecretsClient().get_secret("GITHUB_TOKEN")).encode()).decode())
try:
    if not repo.exists():
        subprocess.run(["git","clone","--branch","main","https://github.com/danydrag00-lang/auraluna-music-studio.git",str(repo)],env=env,check=True)
    else:
        subprocess.run(["git","-C",str(repo),"fetch","origin","main"],env=env,check=True)
        subprocess.run(["git","-C",str(repo),"merge","--ff-only","FETCH_HEAD"],env=env,check=True)
finally:
    del env
if not source.exists():
    subprocess.run(["git","clone","https://github.com/SkyTNT/midi-model.git",str(source)],check=True)
subprocess.run(["git","-C",str(source),"checkout","--detach","f504d5cb58f769ab0f2909c679238f6621034573"],check=True)
import shutil
from ctypes.util import find_library
if not find_library("fluidsynth") or not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
    subprocess.run(["apt-get","update","-qq"],check=True)
    subprocess.run(["apt-get","install","-y","-qq","fluidsynth","libfluidsynth-dev","ffmpeg"],check=True)
probe="import sys,torch,transformers,peft,gradio,huggingface_hub,fluidsynth,pretty_midi,soundfile,scipy,safetensors; assert transformers.__version__=='4.46.3' and peft.__version__=='0.13.2' and gradio.__version__=='5.9.1' and huggingface_hub.__version__=='0.36.2'; sys.path.insert(0, '/kaggle/working/skytnt-source'); import app"
if subprocess.run([sys.executable,"-c",probe]).returncode:
    subprocess.run([sys.executable,"-m","pip","install","-q","transformers==4.46.3","peft==0.13.2","gradio==5.9.1","huggingface_hub==0.36.2","pyfluidsynth","pretty_midi","soundfile","scipy","safetensors","tqdm"],check=True)
subprocess.run([sys.executable,"-c",probe],check=True)
print("NEURAL ENGINE READY",flush=True)
for name in ["models","instruments","nature","licenses","jobs","productions"]:
    (root/name).mkdir(parents=True,exist_ok=True)
os.environ.update(AURALUNA_ROOT=str(root),AURALUNA_EXPANSION=str(assets),AURALUNA_ACOUSTIC_V2=str(assets),AURALUNA_SKYTNT_SOURCE=str(source),AURALUNA_SKYTNT_WEIGHTS=str(weights))
import json
job="${job}"
# Keep this ID unchanged when resuming an interrupted production.
folder=root/"jobs"/job/"variation_1"
print("JOB ID:",job,flush=True)
subprocess.run([sys.executable,str(repo/"backend/v9/produce.py"),"--engine","trained","--preset","deep_sleep","--instruments","steinway_b","--nature","none","--seconds","${seconds}","--format","${format}","--aac-mode","balanced","--mastering","sleep","--max-sections","70","--job",job],check=True)
report=folder/"completed.json"
if not report.exists():
    print("Not complete. Rerun this same cell to resume.")
else:
    data=json.loads(report.read_text())
    assert data["quality"]["release_verification"]["status"]=="verified"
    music=folder/data["file"]
    display(FileLink(str(music)))
    display(FileLink(str(report)))
    if ${seconds}<=120:
        display(Audio(filename=str(music),normalize=False))
`;
}
$("neural-seconds").addEventListener("change",refresh);
$("neural-format").addEventListener("change",refresh);
$("neural-copy").addEventListener("click",async()=>{
 try{await navigator.clipboard.writeText($("neural-code").value);$("neural-status").textContent="Copied. Run in Kaggle with both private datasets attached."}
 catch{ $("neural-code").closest("details").open=true;$("neural-code").select();$("neural-status").textContent="Select and copy the displayed cell manually."}
});
let url;
$("neural-audio").addEventListener("change",()=>{
 const file=$("neural-audio").files[0];if(!file)return;
 if(url)URL.revokeObjectURL(url);
 url=URL.createObjectURL(file);$("neural-player").src=url;$("neural-player").hidden=false;
});
refresh();
