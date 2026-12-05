"""CPU-only tempo variation job using a private attached Kaggle production."""
import json, math, re, shutil, subprocess, sys
from pathlib import Path
from tempo import render, render_stems

def main(r):
    slug, variation, source_format, fmt = (r[k] for k in ("slug","variation","sourceFormat","format"))
    if not re.fullmatch(r"auraluna-[a-f0-9]{32}",slug) or type(variation) is not int or variation not in (1,2,3) or source_format not in ("wav","flac","m4a","mp3") or fmt not in ("wav","m4a","mp3"):
        raise ValueError("Invalid source or export format")
    prefix = f"variation_{variation}_"
    matches = [p for p in Path("/kaggle/input").rglob(prefix+"music."+source_format) if slug in p.parts and p.is_file()]
    if len(matches)!=1: raise RuntimeError("Original production missing or ambiguous; source notebook must be retained")
    source=matches[0]
    licences=json.loads(source.with_name(prefix+"licences.json").read_text())
    if not isinstance(licences,list): raise ValueError("Invalid source licence report")
    if not shutil.which("ffmpeg") or "rubberband" not in subprocess.check_output(["ffmpeg","-hide_banner","-filters"],text=True):
        subprocess.run(["apt-get","update","-qq"],check=True)
        subprocess.run(["apt-get","install","-y","-qq","ffmpeg"],check=True)
    def probe(p):
        return float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(p)]))
    original=probe(source)
    if not 0<original<=3600.1: raise ValueError("Tempo exports support up to one hour of source audio")
    output=Path("/kaggle/working/results")
    output.mkdir(parents=True,exist_ok=True)
    destination=output/("variation_1_music."+fmt)
    speeds=r.get("speeds")
    keep=r.get("keepDuration",False)
    if speeds is not None:
        if not isinstance(speeds,dict) or type(keep) is not bool: raise ValueError("Invalid stem edit")
        stems={p.name[len(prefix+"stem_"):-5]:p for p in source.parent.glob(prefix+"stem_*.flac") if p.is_file()}
        if not stems: raise ValueError("Independent speed requires original lossless stems")
        render_stems(stems,destination,speeds,r.get("gains"),keep)
        import soundfile as sf
        base=min(sf.info(p).duration for p in stems.values())
        musical=[base/speeds.get(k,1) for k in stems if not k.startswith("nature_")]
        expected=base if keep else max(musical or [base/speeds.get(k,1) for k in stems])
    else:
        speed=r.get("speed",1)
        if keep: raise ValueError("Duration preservation requires separate stems")
        if type(speed) not in (int,float) or not math.isfinite(speed) or not .5<=speed<=1.5: raise ValueError("Invalid speed")
        if fmt=="wav" and original/speed>7200: raise ValueError("WAV duration too long")
        render(source,destination,speed)
        expected=original/speed
    duration=probe(destination)
    if abs(duration-expected)>.3: raise RuntimeError("Tempo export duration validation failed")
    subprocess.run(["ffmpeg","-v","error","-xerror","-i",str(destination),"-f","null","-"],check=True)
    (output/"variation_1_licences.json").write_text(json.dumps(licences,indent=2))
    (output/"variation_1_completed.json").write_text(json.dumps({"engine":"tempo_edit","seconds":round(duration,3),"file":"music."+fmt,"quality":{"status":"tempo_decode_verified","decoded_seconds":duration,"warnings":["Pitch-preserving processing; subjective musical quality not yet verified.","Stem edits are dry mixes before original shared mastering." ] if speeds is not None else ["Subjective musical quality not yet verified."]},"tempo":{"source":slug,"variation":variation,"speed":r.get("speed"),"speeds":speeds,"keep_duration":keep}},indent=2))

if __name__=="__main__": main(json.loads(Path(sys.argv[1]).read_text()))
