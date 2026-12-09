const $=id=>document.getElementById(id);
function refresh(){
 const seconds=Number($("neural-seconds").value);
 const format=$("neural-format").value;
 if(![30,60,120].includes(seconds)||!["m4a","wav","flac"].includes(format))return;
 $("neural-code").value=`import os, sys, base64, subprocess
from pathlib import Path
from kaggle_secrets import UserSecretsClient
from IPython.display import Audio, FileLink, display
repo=Path("/kaggle/working/auraluna-music-studio")
root=Path("/kaggle/working/Auraluna-V9")
source=Path("/kaggle/working/skytnt-source")
weights=Path("/kaggle/input/datasets/dhanushdrag/auraluna-trained-model-v1/model.safetensors")
assets=Path("/kaggle/input/datasets/dhanushdrag/auraluna-premium-acoustic-assets-v2/Acoustic-Archives")
assert repo.is_dir() and (source/"app.py").is_file() and weights.is_file() and assets.is_dir(), "Run Automatic Startup first"
env=dict(os.environ)
env.update(GIT_CONFIG_COUNT="1",GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",GIT_CONFIG_VALUE_0="Authorization: Basic "+base64.b64encode(("x-access-token:"+UserSecretsClient().get_secret("GITHUB_TOKEN")).encode()).decode())
try:
    subprocess.run(["git","-C",str(repo),"fetch","origin","main"],env=env,check=True)
    subprocess.run(["git","-C",str(repo),"merge","--ff-only","FETCH_HEAD"],env=env,check=True)
finally:
    del env
for name in ["models","instruments","nature","licenses","jobs","productions"]:
    (root/name).mkdir(parents=True,exist_ok=True)
os.environ.update(AURALUNA_ROOT=str(root),AURALUNA_EXPANSION=str(assets),AURALUNA_ACOUSTIC_V2=str(assets),AURALUNA_SKYTNT_SOURCE=str(source),AURALUNA_SKYTNT_WEIGHTS=str(weights))
previous=set(root.rglob("completed.json"))
subprocess.run([sys.executable,str(repo/"backend/v9/test_trained_pipeline.py"),"--root",str(root),"--source",str(source),"--weights",str(weights),"--expansion",str(assets),"--seconds","\${seconds}","--instruments","steinway_b","--preset","deep_sleep","--format","\${format}"],check=True)
import json
for report in sorted(set(root.rglob("completed.json"))-previous):
    data=json.loads(report.read_text())
    if data.get("engine")!="trained": continue
    music=report.parent/data["file"]
    display(FileLink(str(music)))
    display(FileLink(str(report)))
    display(Audio(filename=str(music),normalize=False))
`.replaceAll("\\${seconds}",String(seconds)).replaceAll("\\${format}",format);
}
$("neural-seconds").addEventListener("change",refresh);
$("neural-format").addEventListener("change",refresh);
$("neural-copy").addEventListener("click",async()=>{
 try{await navigator.clipboard.writeText($("neural-code").value);$("neural-status").textContent="Copied. Run in your initialized Kaggle notebook."}
 catch{ $("neural-code").closest("details").open=true;$("neural-code").select();$("neural-status").textContent="Select and copy the displayed cell manually."}
});
let url;
$("neural-audio").addEventListener("change",()=>{
 const file=$("neural-audio").files[0];if(!file)return;
 if(url)URL.revokeObjectURL(url);
 url=URL.createObjectURL(file);$("neural-player").src=url;$("neural-player").hidden=false;
});
refresh();
