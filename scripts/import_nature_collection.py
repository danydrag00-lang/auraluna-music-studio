"""Store a two-minute audition (or the entire shorter clip) from each CC0 field recording."""
import datetime
import hashlib
import html
import json
import pathlib
import re
import subprocess
import tempfile
import urllib.request
import wave

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOUNDS = [
    ("rain", "Rain on a canvas tent in Exmoor", "timsc", 317452),
    ("rain", "Light rain with distant church bells", "Garuda1982", 692046),
    ("ocean", "Gentle waves in a rocky Portuguese bay", "dan.pugsley", 457956),
    ("ocean", "Open-sea waves breaking on rocks", "HarmonicMess", 838666),
    ("river", "Babbling brook at Sentinel Dome", "loudernoises", 696686),
    ("river", "Fast-flowing autumn creek in Sweden", "kentspublicdomain", 325182),
    ("forest", "Night insects in the Dresden woods", "TheParappa", 560293),
    ("forest", "Woodland dawn chorus in May", "sertuser", 661914),
]


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "AuralunaMusicStudio/1.0 (+https://github.com/danydrag00-lang/auraluna-music-studio)"})
    with urllib.request.urlopen(request, timeout=45) as response:
        return response.read()


def main():
    index = ROOT / "catalog/index.json"
    rows = json.loads(index.read_text())
    for category, title, creator, sound_id in SOUNDS:
        source = f"https://freesound.org/people/{creator}/sounds/{sound_id}/"
        if any(row.get("source") == source for row in rows):
            continue
        page = html.unescape(fetch(source).decode())
        if not re.search(r'creativecommons\.org/publicdomain/zero/1\.0', page):
            raise ValueError(f"CC0 licence missing on {source}")
        preview = re.search(rf'https://cdn\.freesound\.org/previews/\d+/{sound_id}_\d+-hq\.mp3', page)
        if not preview:
            raise ValueError(f"Missing public HQ audio on {source}")
        raw = fetch(preview.group())
        with tempfile.TemporaryDirectory() as temp:
            wav = pathlib.Path(temp) / "track.wav"
            subprocess.run(["ffmpeg","-v","error","-xerror","-f","mp3","-i","pipe:0","-t","120","-c:a","pcm_s16le",str(wav)],input=raw,check=True)
            with wave.open(str(wav)) as reader:
                rate, channels = reader.getframerate(), reader.getnchannels()
                duration = reader.getnframes()/rate
                if duration < 4 or not any(reader.readframes(reader.getnframes())):
                    raise ValueError(f"Empty or short audio: {source}")
            data = wav.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        path = "audio/" + digest + ".wav"
        (ROOT / path).write_bytes(data)
        rows.append(dict(id=digest,title=title,creator=creator,kind="nature",instrument=category,
                         source=source,license="CC0-1.0",license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                         reviewed=False,rights_verified=True,technical_verified=True,path=path,duration=duration,
                         sample_rate=rate,channels=channels,bit_depth=16,verified_date=str(datetime.date.today()),
                         review_scope="CC0 confirmed on the source page. First two minutes or complete shorter recording from the public HQ MP3 preview, decoded to WAV.",
                         evidence={"preview":preview.group(),"preview_sha256":hashlib.sha256(raw).hexdigest()}))
        print(title, round(duration,1), flush=True)
    index.write_text(json.dumps(rows,indent=2)+"\n")


if __name__ == "__main__":
    main()
