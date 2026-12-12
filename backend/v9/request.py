"""Convert a JSON job request into a safe V9 production command.
Rule-based prompt interpretation, no remote service or paid API.
"""
import argparse,json,math,re,sys,subprocess
from pathlib import Path

PRESETS={
"luxury_spa":(["felt_piano","flute","cello","harp"],"river"),
"deep_sleep":(["felt_piano","cello"],"rain"),
"meditation":(["flute","harp"],"ocean"),
"study_focus":(["felt_piano","harp"],"none"),
"emotional_relaxation":(["felt_piano","cello"],"ocean"),
"peaceful_piano":(["felt_piano"],"none"),
"yoga_zen":(["handpan","singing_bowls"],"forest"),
"happy_bansuri":(["bansuri"],"none"),
"morning_flute":(["flute"],"none"),
"garden_flute":(["flute"],"forest"),
"moonlit_flute":(["flute"],"river"),
"indian_meditation":(["bansuri","singing_bowls"],"river"),
"rain_sleep":([],"rain"),"ocean_sleep":([],"ocean"),
"forest_relaxation":([],"forest"),"river_relaxation":([],"river")}
ALIASES={"felt_piano":r"felt piano|soft piano","grand_piano":r"grand piano|acoustic piano","flute":r"\bflute\b","cello":r"\bcello\b","harp":r"\bharp\b","handpan":r"\bhandpan\b","bansuri":r"\bbansuri\b|bamboo flute","singing_bowls":r"singing bowls?|tibetan bowls?","clarinet":r"\bclarinet\b","oboe":r"\boboe\b","bassoon":r"\bbassoon\b","nylon_guitar":r"\b(?:nylon(?: string)? )?guitar\b","upright_piano":r"upright piano|meta piano","steel_guitar":r"steel(?: string)? guitar","steinway_b":r"steinway(?: b)?|grand piano","concert_harp":r"concert harp","orchestral_flute":r"orchestral flute","cello_section":r"cello section"}
NATURE={"rain","river","ocean","forest","none"}
def normalize(r,*,allow_trained_nature=False):
    if not isinstance(r,dict):raise ValueError("Expected JSON object")
    prompt=r.get("prompt","")
    if not isinstance(prompt,str) or len(prompt)>2000:raise ValueError("Prompt must be text up to 2000 characters")
    t=prompt.lower()
    preset=r.get("preset")
    if not preset:
        rules=[("happy_bansuri",r"(?=.*(?:happy|joyful|upbeat|cheerful))(?=.*(?:bansuri|bamboo flute))"),("moonlit_flute",r"(?=.*(?:moonlit|moonlight))(?=.*flute)"),("garden_flute",r"(?=.*garden)(?=.*flute)"),("morning_flute",r"(?=.*(?:morning|sunrise|happy|upbeat))(?=.*flute)"),("indian_meditation",r"bansuri|indian|bamboo flute"),("yoga_zen",r"handpan|yoga|zen"),("deep_sleep",r"sleep|insomnia"),("study_focus",r"\b(?:study|focus|concentration|productivity|productive|deep work|reading|working)\b"),("emotional_relaxation",r"emotional|romantic"),("luxury_spa",r"spa|massage"),("meditation",r"meditat"),("peaceful_piano",r"piano")]
        preset=next((k for k,pat in rules if re.search(pat,t)),"luxury_spa")
    if preset not in PRESETS:raise ValueError("Unknown preset")
    default,ambient=PRESETS[preset]
    mentioned=[k for k,pat in ALIASES.items() if re.search(pat,t)]
    if "bansuri" in mentioned and "bamboo flute" in t:mentioned=[k for k in mentioned if k!="flute"]
    if "piano" in t and not any(k.endswith("piano") for k in mentioned):mentioned.append("felt_piano")
    # Explicit structured selections override prompt inference.
    instruments=r.get("instruments",mentioned or default)
    if "nature only" in t or "no music" in t or "no instruments" in t:
        if "instruments" not in r:instruments=[]
    if not isinstance(instruments,list) or any(not isinstance(k,str) or k not in ALIASES for k in instruments) or len(set(instruments))!=len(instruments):raise ValueError("Invalid instrument list")
    nature=r.get("nature")
    if nature is None:
        nature=next((k for k in ("rain","river","ocean","forest") if re.search(r"\b"+k+r"\b",t)),ambient)
        if re.search(r"no (nature|ambience|ambient sounds)|without (nature|ambience|rain|river|ocean|forest)",t):nature="none"
    if nature not in NATURE:raise ValueError("Invalid nature source")
    layers=r.get("nature_layers",{nature:0} if nature!="none" else {})
    if not isinstance(layers,dict) or any(k not in NATURE-{"none"} or type(v) not in (int,float) or not math.isfinite(v) or not -30<=v<=6 for k,v in layers.items()):raise ValueError("Invalid nature mixer")
    nature=next(iter(layers),"none")
    if not instruments and not layers:raise ValueError("Select a valid sound source")
    seconds=r.get("seconds")
    if seconds is None:
        m=re.search(r"(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\s*(hours?|hrs?|minutes?|mins?|seconds?|secs?)\b",t)
        words={"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"twelve":12}
        seconds=round((words[m[1]] if m[1] in words else float(m[1]))*(3600 if m[2].startswith("h") else 60 if m[2].startswith("m") else 1)) if m else 120
    def integer(k,v,lo,hi):
        if type(v)!=int or not lo<=v<=hi:raise ValueError(f"{k} must be an integer {lo}–{hi}")
        return v
    seconds=integer("seconds",seconds,15,43200)
    variations=integer("variations",r.get("variations",1),1,3)
    fmt=r.get("format","mp3")
    if fmt not in ("mp3","m4a","flac","wav"):raise ValueError("Invalid format")
    job=r.get("job")
    if not isinstance(job,str) or not re.fullmatch(r"[A-Za-z0-9]{1,48}",job):raise ValueError("Job ID must be 1–48 ASCII letters or digits")
    gains=r.get("gains",{})
    if not isinstance(gains,dict) or any(k not in instruments or type(v) not in (int,float) or not math.isfinite(v) or not -60<=v<=12 for k,v in gains.items()):raise ValueError("Invalid gain offsets")
    engine=r.get("engine","aria")
    if engine not in ("aria","fast","studio","trained"):raise ValueError("Invalid composition engine")
    if engine=="trained" and (instruments!=["steinway_b"] or preset!="deep_sleep" or seconds>3600 or variations!=1 or (layers and not allow_trained_nature) or fmt!="m4a" or r.get("aac_mode")!="balanced" or r.get("mastering")!="sleep" or r.get("extension") or r.get("regenerate")):raise ValueError("Trained beta requires solo Steinway deep sleep, balanced M4A, one variation, no extension, up to one hour; ambience is available in the local nature mixer only")
    if engine!="trained" and set(instruments)&{"clarinet","oboe","bassoon","nylon_guitar","upright_piano","steel_guitar","steinway_b","concert_harp","orchestral_flute","cello_section"} and ((engine not in ("fast","studio") and set(instruments)!={"steinway_b"}) or seconds*variations>180 or r.get("extension") or r.get("regenerate")):raise ValueError("Experimental woodwinds: Fast/Studio, 3 total minutes maximum, no extension or regeneration")
    composition=r.get("composition","independent")
    if composition not in ("independent","thematic"):raise ValueError("Invalid composition style")
    tuning=r.get("tuning","standard")
    if tuning not in ("standard","a432","c528"):raise ValueError("Invalid tuning")
    if not instruments and tuning!="standard":raise ValueError("Tuning requires instruments")
    aac_mode=r.get("aac_mode","premium")
    if aac_mode not in ("premium","vbr","balanced"):raise ValueError("Invalid AAC quality mode")
    if fmt!="m4a":aac_mode="premium"
    seed=r.get("seed","")
    if not isinstance(seed,str) or (seed and (engine not in ("fast","studio") or not instruments or not re.fullmatch(r"[A-Za-z0-9]{1,48}",seed))):raise ValueError("Seed requires Fast Acoustic instruments and 1–48 ASCII letters or digits")
    seed_variation=integer("seed_variation",r.get("seed_variation",1),1,3)
    if seed_variation!=1 and (not seed or variations!=1):raise ValueError("Selected seed variation requires one output and a fixed seed")
    mastering=r.get("mastering","original")
    if mastering not in ("original","sleep","spa","youtube"):raise ValueError("Invalid mastering profile")
    bpm=r.get("bpm")
    if bpm is not None:
        bpm=integer("bpm",bpm,30,140)
        if engine not in ("fast","studio","trained") or not instruments:raise ValueError("Custom BPM requires Fast, Studio or Trained instruments")
        if r.get("extension") or r.get("regenerate"):raise ValueError("Custom BPM is not supported for extension or regeneration")
    return dict(bpm=bpm,mastering=mastering,seed_variation=seed_variation,seed=seed,aac_mode=aac_mode,tuning=tuning,composition=composition,engine=engine,preset=preset,instruments=instruments,nature=nature,nature_layers=layers,seconds=seconds,variations=variations,format=fmt,job=job,gains=gains)
def command(r,budget):
    return [sys.executable,str(Path(__file__).with_name("produce.py")),"--preset",r["preset"],"--instruments",",".join(r["instruments"]),"--nature",r["nature"],"--nature-layers",json.dumps(r["nature_layers"],separators=(",",":")),"--seconds",str(r["seconds"]),"--variations",str(r["variations"]),"--format",r["format"],"--job",r["job"],"--gains",json.dumps(r["gains"],separators=(",",":")),"--max-sections",str(budget),"--engine",r.get("engine","aria"),"--composition",r.get("composition","independent"),"--tuning",r.get("tuning","standard"),"--aac-mode",r.get("aac_mode","premium"),"--seed",r.get("seed",""),"--seed-variation",str(r.get("seed_variation",1)),"--mastering",r.get("mastering","original")]+(["--bpm",str(r["bpm"])] if r.get("bpm") is not None else [])
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("request",type=Path)
    p.add_argument("--run",action="store_true")
    p.add_argument("--max-sections",type=int,default=3)
    a=p.parse_args()
    if not 1<=a.max_sections<=100:p.error("Section budget must be 1–100")
    r=normalize(json.loads(a.request.read_text()))
    print(json.dumps(r,indent=2),flush=True)
    if a.run:subprocess.run(command(r,a.max_sections),check=True)

def take_recording_selection(raw):
    """Decode recording choices forwarded by the existing manual-job API."""
    marker = "\nAuraluna recordings: "
    prompt = raw.get("prompt", "")
    if "instruments" not in raw or marker not in prompt:
        return {}
    description, encoded = prompt.rsplit(marker, 1)
    selected = json.loads(encoded)
    active = set(raw["instruments"]) | set(raw.get("nature_layers", {}))
    allowed = {"bansuri", "ocean", "rain", "river", "forest"}
    if not isinstance(selected, dict) or not selected.keys() <= active & allowed:
        raise ValueError("Invalid recording selection")
    if any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v) for v in selected.values()):
        raise ValueError("Invalid recording ID")
    raw["prompt"] = description
    return selected


def recording_overlay(source, destination, selected):
    """Overlay selected WAVs and their licences on the read-only dataset."""
    import hashlib
    import urllib.request
    base = "https://raw.githubusercontent.com/danydrag00-lang/auraluna-music-studio/9b1c37b7523a9f6abd5a00f982a7dab25f3ef551/"
    with urllib.request.urlopen(base + "catalog/index.json", timeout=45) as response:
        catalogue = {item["id"]: item for item in json.load(response)}
    replaced = set()
    for name, identity in selected.items():
        item = catalogue[identity]
        path = "audio/" + identity + ".wav"
        if (item["instrument"] != name or item["path"] != path or
                not item.get("rights_verified") or not item.get("technical_verified") or
                item["license"] not in ("CC0-1.0", "Public domain")):
            raise ValueError("Recording does not match the selected layer")
        category = ("instruments/" if name == "bansuri" else "nature/") + name
        replaced.add(category)
        folder = destination / category
        folder.mkdir(parents=True)
        with urllib.request.urlopen(base + path, timeout=90) as response:
            audio = response.read(32 * 1024 * 1024 + 1)
        if hashlib.sha256(audio).hexdigest() != identity:
            raise ValueError("Recording download failed integrity check")
        (folder / (identity + ".wav")).write_bytes(audio)
        licenses = destination / "licenses"
        licenses.mkdir(exist_ok=True)
        record = dict(item, category=category, commercial_use=True)
        (licenses / (identity + ".json")).write_text(json.dumps(record))
    for group in ("nature", "instruments", "licenses"):
        target = destination / group
        target.mkdir(exist_ok=True)
        if not (source / group).is_dir():
            continue
        for child in (source / group).iterdir():
            if (target / child.name).exists():
                continue
            if group == "licenses" and child.suffix == ".json":
                if json.loads(child.read_text()).get("category") in replaced:
                    continue
            (target / child.name).symlink_to(child)
    if (source / "models").exists():
        (destination / "models").symlink_to(source / "models")
    return destination
