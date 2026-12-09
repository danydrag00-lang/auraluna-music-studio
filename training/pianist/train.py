"""Experimental aligned-score performance learner; no artistic approval or pedal model."""
import argparse, hashlib, json, random
from pathlib import Path
import numpy as np
import torch
from torch import nn

def features(score):
    # score columns: onset beats, offset beats, pitch
    start,end,pitch=score.T
    groups,ix=np.unique(start,return_inverse=True)
    gap=np.diff(groups,prepend=groups[0])
    count=np.bincount(ix)
    top=np.full(len(groups),-1.)
    np.maximum.at(top,ix,pitch)
    return np.column_stack(((pitch-60)/24,np.log(np.maximum(end-start,.01)),np.log1p(gap[ix]),count[ix]/8,(pitch-top[ix])/24,np.sin(2*np.pi*start),np.cos(2*np.pi*start))).astype(np.float32)

def example(rows):
    score=rows[:,:3]
    onset=score[:,0]
    groups,ix=np.unique(onset,return_inverse=True)
    actual=np.array([np.median(rows[ix==i,3]) for i in range(len(groups))])
    db=np.diff(groups); dt=np.diff(actual)
    valid=(db>0)&(dt>0)
    if not np.any(valid):raise ValueError("No valid tempo intervals")
    tempo=np.median(dt[valid]/db[valid])
    if not .1<tempo<5:raise ValueError("Invalid tempo")
    # Relative local tempo, chord asynchrony, key duration and velocity.
    local=np.r_[tempo,np.clip(dt/np.maximum(db,.01),.1,5)]
    duration=rows[:,4]-rows[:,3]
    y=np.column_stack((np.log(local[ix]/tempo),np.clip((rows[:,3]-actual[ix])/tempo,-.25,.25),np.log(np.clip(duration/((score[:,1]-onset)*tempo),.05,8)),rows[:,5]/127))
    return features(score),y.astype(np.float32)

class Pianist(nn.Module):
    def __init__(self):
        super().__init__()
        self.rnn=nn.GRU(7,48,batch_first=True,bidirectional=True)
        self.head=nn.Sequential(nn.Linear(96,48),nn.Tanh(),nn.Linear(48,4))
    def forward(self,x):
        return self.head(self.rnn(x)[0])

def chunks(records,folder):
    out=[]
    for rec in records:
        with np.load(folder/rec["file"],allow_pickle=False) as data:
            x,y=example(data["notes"])
        for i in range(0,len(x),128):
            if len(x[i:i+128])>=8:out.append((torch.from_numpy(x[i:i+128]),torch.from_numpy(y[i:i+128])))
    return out

def main():
    p=argparse.ArgumentParser()
    p.add_argument("dataset",type=Path);p.add_argument("output",type=Path)
    p.add_argument("--epochs",type=int,default=12)
    p.add_argument("--device",choices=["cpu","cuda"],default="cpu")
    p.add_argument("--resume",action="store_true")
    a=p.parse_args()
    torch.manual_seed(42);random.seed(42)
    torch.set_num_threads(2)
    inventory=a.dataset/"inventory.json"
    raw=inventory.read_bytes();meta=json.loads(raw)
    records=meta["records"]
    if meta.get("license")!="CC-BY-4.0" or len(records)!=88:raise ValueError("Unexpected corpus inventory")
    pieces=sorted({r["piece"] for r in records})
    if len(pieces)!=4:raise ValueError("Expected four distinct score excerpts")
    held=pieces[-1]
    train=chunks([r for r in records if r["piece"]!=held],a.dataset)
    val=chunks([r for r in records if r["piece"]==held],a.dataset)
    if not train or not val:raise ValueError("Empty split")
    identity=hashlib.sha256(raw+b"".join(hashlib.sha256((a.dataset/r["file"]).read_bytes()).digest() for r in records)).hexdigest()
    model=Pianist().to(a.device);opt=torch.optim.AdamW(model.parameters(),lr=.001)
    a.output.mkdir(parents=True,exist_ok=True)
    path=a.output/"resume.pt";start=0;best=float("inf")
    if a.resume:
        state=torch.load(path,map_location=a.device,weights_only=True)
        if state["dataset"]!=identity or state["heldout"]!=held:raise ValueError("Resume dataset mismatch")
        model.load_state_dict(state["model"]);opt.load_state_dict(state["optimizer"])
        start=state["epoch"];best=state["best"]
    elif path.exists():raise ValueError("Use --resume or a new output directory")
    loss=nn.SmoothL1Loss()
    def evaluate():
        model.eval()
        with torch.no_grad():
            return float(np.mean([loss(model(x[None].to(a.device)),y[None].to(a.device)).item() for x,y in val]))
    def save(obj,dest):
        tmp=dest.with_suffix(".tmp");torch.save(obj,tmp);tmp.replace(dest)
    for epoch in range(start,a.epochs):
        model.train()
        order=list(range(len(train)));random.Random(42+epoch).shuffle(order)
        for i in order:
            x,y=train[i];opt.zero_grad()
            l=loss(model(x[None].to(a.device)),y[None].to(a.device))
            l.backward();nn.utils.clip_grad_norm_(model.parameters(),1.);opt.step()
        metric=evaluate()
        if not np.isfinite(metric):raise RuntimeError("Nonfinite validation")
        if metric<best:
            best=metric;save(model.state_dict(),a.output/"best.pt")
        save({"model":model.state_dict(),"optimizer":opt.state_dict(),"epoch":epoch+1,"dataset":identity,"heldout":held,"best":best},path)
        print(json.dumps({"epoch":epoch+1,"validation_loss":metric,"best":best}),flush=True)
    (a.output/"training-report.json").write_text(json.dumps({"dataset_sha256":identity,"source":meta["source"],"license":meta["license"],"attribution":meta["attribution"],"heldout_piece":held,"training_chunks":len(train),"validation_chunks":len(val),"best_validation_loss":best,"pedal_model":False,"validated_styles":[],"artistic_approval":False},indent=2))
if __name__=="__main__":main()
