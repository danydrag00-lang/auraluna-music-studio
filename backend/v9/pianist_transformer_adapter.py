"""Run the upstream expressive performance model in its own local environment.
No synthetic fallback. Requires an independently installed upstream checkout.
"""
import json,os,subprocess,sys,tempfile
from pathlib import Path

def main(request_path):
    request=json.loads(Path(request_path).read_text())
    root=Path.home()/".auraluna"/"pianist-transformer"
    python=root/".venv"/"bin"/"python"
    if not python.is_file() or not (root/"src/model/generate.py").is_file():
        raise RuntimeError("Install Pianist Transformer and its isolated dependencies first")
    source=Path(request["source"]).resolve()
    output=Path(request["output"]).resolve()
    checkpoint=Path(request["checkpoint"]).resolve()
    if checkpoint.name!="model.safetensors":raise ValueError("Expected safetensors rendering checkpoint")
    script=r'''
import sys,random,torch,numpy as np
from pathlib import Path
from miditoolkit import MidiFile
from src.model.generate import batch_performance_render,map_midi
from src.model.pianoformer import PianoT5Gemma
source,output,checkpoint,seed=sys.argv[1:]
random.seed(int(seed));np.random.seed(int(seed));torch.manual_seed(int(seed))
model=PianoT5Gemma.from_pretrained(str(Path(checkpoint).parent),torch_dtype=torch.float32,local_files_only=True)
model.eval()
score=MidiFile(source)
with torch.inference_mode():
    result,_=batch_performance_render(model,[score],temperature=1.0,top_p=.95,device="cpu")
    map_midi(score,result[0]).dump(output)
'''
    with tempfile.TemporaryDirectory() as folder:
        runner=Path(folder)/"render.py";runner.write_text(script)
        env=dict(os.environ,PYTHONPATH=str(root),HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",OMP_NUM_THREADS="4")
        subprocess.run([str(python),str(runner),str(source),str(output),str(checkpoint),str(request["seed"])],cwd=root,env=env,check=True,timeout=540)
if __name__=="__main__":
    main(sys.argv[1])
