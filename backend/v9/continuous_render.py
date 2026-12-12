"""Render a single full-timeline acoustic performance into bounded-memory PCM.

Render windows are read-only slices, not independent MIDI performances. A key
attack, sample choice, damper release, and reattack are calculated once on the
master timeline. Existing production.py section and delivery checks still run.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import tempfile

SR=48000

def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def prepare(score, midi_path, folder, seconds, assets, touch="gentle"):
    import numpy as np
    import soundfile as sf
    from scipy.signal import butter, sosfilt
    from expansion_render import render, bank_directory
    from long_subscription import atomic_json
    folder=Path(folder)
    final=folder/"continuous_dry.flac"
    metadata=folder/"continuous_dry.json"
    frames=seconds*SR
    bank=bank_directory(assets,"steinway_b")
    identity={"revision":1,"score_sha256":digest(midi_path),
              "manifest_sha256":digest(bank/"manifest.json"),
              "frames":frames,"touch":touch}
    if final.exists() and metadata.exists():
        saved=json.loads(metadata.read_text())
        info=sf.info(final)
        if saved.get("identity")==identity and info.frames==frames and info.samplerate==SR and info.channels==2 and saved.get("audio_sha256")==digest(final):
            return final
        raise RuntimeError("Continuous audio checkpoint is inconsistent; retain job for diagnosis")
    if shutil.disk_usage(folder).free < frames*14+256*1024**2:
        raise RuntimeError("Insufficient disk for continuous acoustic rendering")
    notes=[n for i in score.instruments for n in i.notes]
    controls=[c for i in score.instruments for c in i.control_changes if c.number==64]
    if not notes or any(i.program!=0 or i.is_drum for i in score.instruments):
        raise ValueError("Continuous rendering requires nonempty solo piano score")
    print("Continuous acoustic rendering: master timeline",flush=True)
    with tempfile.TemporaryDirectory(dir=folder,prefix="continuous-render-") as d:
        scratch=Path(d)
        # New file is zero initialized by the OS; no full-hour RAM allocation.
        bus=np.memmap(scratch/"mix.f32",mode="w+",dtype=np.float32,shape=(frames,2))
        try:
            render(assets,"steinway_b",notes,frames,np.random.default_rng(0),
                   pedal_controls=controls or None,solo_sleep=True,output=bus)
            # Global conservative gain; no independent section normalisation.
            # One continuous filter state for the entire performance.
            highpass=butter(2,40,fs=SR,btype="highpass",output="sos")
            high=butter(2,1000,fs=SR,btype="highpass",output="sos")
            state=np.zeros((len(highpass),2,2))
            bright_state=np.zeros((len(high),2,2))
            squares=0.;peak=0.
            for start in range(0,frames,SR*10):
                stop=min(frames,start+SR*10)
                x,state=sosfilt(highpass,bus[start:stop],axis=0,zi=state)
                brightness,bright_state=sosfilt(high,x,axis=0,zi=bright_state)
                x-=.22*brightness
                if not np.isfinite(x).all():raise RuntimeError("Non-finite acoustic mix")
                bus[start:stop]=x.astype(np.float32)
                squares+=float(np.sum(x*x,dtype=np.float64))
                peak=max(peak,float(np.max(np.abs(x))))
            rms=math.sqrt(squares/(frames*2))
            if rms<1e-8:raise RuntimeError("Silent continuous acoustic mix")
            gain=min(4.,10**(-30/20)/rms,10**(-8/20)/max(peak,1e-12))
            out=scratch/"dry.flac"
            with sf.SoundFile(out,"w",samplerate=SR,channels=2,format="FLAC",subtype="PCM_24") as writer:
                for start in range(0,frames,SR*10):
                    writer.write(bus[start:min(frames,start+SR*10)]*gain)
            info=sf.info(out)
            if info.frames!=frames:raise RuntimeError("Incomplete acoustic timeline")
            report={"identity":identity,"audio_sha256":digest(out),"note_count":len(notes),
                "raw_rms_dbfs":20*math.log10(rms),"raw_peak_dbfs":20*math.log10(max(peak,1e-12)),
                "global_gain_db":20*math.log10(gain),"artistic_approval":False,
                "method":"one global acoustic sample render, persistent filter state, constant gain"}
            # Commit audio before metadata; a crash in between causes rerender,
            # not an unverified checkpoint hit.
            os.replace(out,final)
            atomic_json(metadata,report)
        finally:
            bus.flush()
            del bus
    print("Continuous acoustic rendering: complete",flush=True)
    return final

def read_view(path,start,frames):
    import numpy as np
    import soundfile as sf
    if type(start) is not int or type(frames) is not int or start<0 or frames<=0:
        raise ValueError("Invalid PCM render view")
    with sf.SoundFile(path) as f:
        if f.samplerate!=SR or f.channels!=2:raise ValueError("Invalid PCM master")
        f.seek(min(start,len(f)))
        x=f.read(frames,dtype="float32",always_2d=True)
    if len(x)<frames:
        x=np.pad(x,((0,frames-len(x)),(0,0)))
    return x

def write_view(path,midi,start,frames):
    import numpy as np
    import soundfile as sf
    import pretty_midi
    from scipy.signal import welch
    x=read_view(path,start,frames)
    output=Path(midi).parent/"ensemble"
    output.mkdir(exist_ok=True)
    sf.write(output/"ensemble.flac",x,SR,subtype="PCM_24")
    shutil.copyfile(midi,output/"ensemble.mid")
    notes=[n for track in pretty_midi.PrettyMIDI(str(midi)).instruments for n in track.notes]
    hz,psd=welch(x,fs=SR,nperseg=min(8192,len(x)),axis=0)
    spectrum=psd.sum(axis=1)
    total=max(float(spectrum.sum()),1e-20)
    rms=float(np.sqrt(np.mean(x*x,dtype=np.float64)))
    peak=float(np.max(np.abs(x)))
    quality={"input_rms_dbfs":20*math.log10(max(rms,1e-12)),
        "peak_dbfs":20*math.log10(max(peak,1e-12)),
        "low_mid_fraction_estimate":float(spectrum[(hz>=200)&(hz<500)].sum()/total),
        "low_mid_cut_db":0.0,"method":"actual continuous PCM view; no per-window EQ or gain"}
    report={"notes":{"steinway_b":len(notes)},"track_quality":{"steinway_b":quality},
            "opening":{"enabled":False},"source":"continuous master PCM",
            "artistic_approval":False}
    (output/"report.json").write_text(json.dumps(report))
    return output
