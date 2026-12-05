"""Install the pinned-version CC0 FreePats classical guitar bank into a private job."""
import json, hashlib, tempfile, shutil, subprocess, sys, urllib.request
from pathlib import Path
URL="https://freepats.zenvoid.org/Guitar/SpanishClassicalGuitar/SpanishClassicalGuitar-SF2-20190618.7z"
SOURCE="https://freepats.zenvoid.org/Guitar/acoustic-guitar.html"
def install(root):
    root=Path(root); dest=root/"instruments/nylon_guitar"
    if dest.exists() or dest.is_symlink():raise RuntimeError("Unexpected existing guitar bank")
    with tempfile.TemporaryDirectory() as tmp:
        temp=Path(tmp); archive=temp/"bank.7z"
        with urllib.request.urlopen(URL,timeout=120) as response, archive.open("wb") as out:
            while True:
                block=response.read(65536)
                if not block:break
                out.write(block)
                if out.tell()>32*1024**2:raise RuntimeError("Guitar download exceeded limit")
        digest=hashlib.sha256(archive.read_bytes()).hexdigest()
        subprocess.run([sys.executable,"-m","pip","install","-q","py7zr"],check=True)
        import py7zr
        with py7zr.SevenZipFile(archive) as z:
            files=[x for x in z.list() if x.filename.lower().endswith(".sf2") and not x.is_directory]
            if len(files)!=1:raise RuntimeError("Expected one guitar SoundFont")
            item=files[0]
            name=Path(item.filename)
            if name.is_absolute() or ".." in name.parts or not 0<item.uncompressed<64*1024**2:raise RuntimeError("Invalid bank archive entry")
            z.extract(path=temp/"unpacked",targets=[item.filename])
        bank=temp/"unpacked"/name
        if bank.is_symlink() or not bank.is_file():raise RuntimeError("Invalid guitar bank")
        with bank.open("rb") as f:header=f.read(12)
        if header[:4]!=b"RIFF" or header[8:12]!=b"sfbk":raise RuntimeError("Not a SoundFont")
        dest.mkdir(parents=True);shutil.copy2(bank,dest/"classical.sf2")
        (root/"licenses/nylon_guitar.json").write_text(json.dumps(dict(category="instruments/nylon_guitar",creator="Roberto / FreePats",license="CC0-1.0",license_url="https://creativecommons.org/publicdomain/zero/1.0/",source=SOURCE,download=URL,archive_sha256=digest,commercial_use=True,listening_review="pending"),indent=2))
