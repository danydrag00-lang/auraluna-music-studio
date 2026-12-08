"""Prepare a compact, checksum-verified expansion dataset from staged review packs.
This is a staging operation only: it does not overwrite active instrument banks.
"""
import argparse,hashlib,json,shutil
from pathlib import Path

SOURCES={"steinway_b":"NoSus","concert_harp":None,"flute":"susNV","cello":"susvib"}
def package(inputs,out):
    if out.exists():raise RuntimeError("Choose a new output folder")
    selected={k:[] for k in SOURCES}
    for root in inputs:
        rows=json.loads((root/"pitch-map.json").read_text())
        for r in rows:
            bank=r["instrument"]
            if bank not in SOURCES or not r.get("pitch_verified") or not r.get("technical_verified"):continue
            if SOURCES[bank] and r["articulation"]!=SOURCES[bank]:continue
            if r["license"]!="CC0-1.0":raise RuntimeError("Unexpected licence")
            path=(root/r["path"]).resolve()
            if not path.is_relative_to(root.resolve()):raise RuntimeError("Unsafe sample path")
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            if digest!=r["id"]:raise RuntimeError("Checksum mismatch")
            if not 21<=r["midi"]<=108 or abs(r["cents"])>45:raise RuntimeError("Invalid pitch map")
            selected[bank].append((r,path))
    for bank,items in selected.items():
        if len({r["midi"] for r,_ in items})<3:raise RuntimeError("Insufficient verified pitches for "+bank)
    out.mkdir(parents=True)
    summary={}
    for bank,items in selected.items():
        folder=out/bank;folder.mkdir()
        rows=[];seen=set()
        for r,path in items:
            if r["id"] in seen:continue
            seen.add(r["id"])
            filename=r["id"]+".wav"
            shutil.copy2(path,folder/filename)
            rows.append({**r,"path":filename})
        keys=sorted({r["midi"] for r in rows})
        gaps=[b-a for a,b in zip(keys,keys[1:])]
        manifest={"bank":bank,"license":"CC0-1.0","activation":"staged_only","listening_review":"pending","samples":rows,"pitch_keys":keys,"max_adjacent_gap":max(gaps,default=0)}
        (folder/"manifest.json").write_text(json.dumps(manifest,indent=2))
        summary[bank]={"samples":len(rows),"pitch_keys":keys,"max_adjacent_gap":manifest["max_adjacent_gap"]}
    (out/"expansion-index.json").write_text(json.dumps({"activation":"staged_only","banks":summary},indent=2))
    print(json.dumps(summary,indent=2))
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--input",type=Path,nargs="+",required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();package(a.input,a.out)
