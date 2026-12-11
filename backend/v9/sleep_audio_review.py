"""Bounded-memory decoded sleep-audio diagnostics. Not a listening model."""
import math
import subprocess
import numpy as np

def db(energy):
    return 10*math.log10(max(float(energy),1e-24))

def review_blocks(blocks,rate=48000):
    """Analyse 1-second blocks; overlapping six-second windows every 3 seconds."""
    from collections import deque
    history=deque(maxlen=6)
    windows=[]; events=[]; previous=None; frames=0
    for x in blocks:
        x=np.asarray(x,dtype=np.float64)
        if x.ndim!=2 or x.shape[1]!=2 or not np.isfinite(x).all():
            raise ValueError("Invalid decoded sleep audio")
        if not len(x):continue
        t=frames/rate
        frames+=len(x)
        energy=float(np.mean(x*x))
        # Use both channels independently to avoid phase cancellation.
        n=len(x)
        spectrum=np.abs(np.fft.rfft(x*np.hanning(n)[:,None],axis=0))**2
        frequencies=np.fft.rfftfreq(n,1/rate)
        power=float(spectrum.sum())
        high=float(spectrum[frequencies>=4000].sum())/max(power,1e-24)
        bass=float(spectrum[frequencies<45].sum())/max(power,1e-24)
        # Only flag sustained high-band energy in audible blocks.
        level=db(energy)
        history.append((t,energy,high,bass,level))
        if previous is not None and min(level,previous[1])>-50 and level-previous[1]>12:
            events.append({"seconds":round(t,2),"type":"abrupt_level_rise","change_db":round(level-previous[1],2)})
        previous=(t,level)
        if len(history)==6 and round(history[0][0])%3==0:
            h=list(history)
            active=[z for z in h if z[4]>-45]
            w={"start_seconds":round(h[0][0],2),"rms_dbfs":round(db(sum(z[1] for z in h)/6),2),"active_high_band_blocks":sum(z[2]>.20 for z in active),"active_sub_bass_blocks":sum(z[3]>.45 for z in active)}
            windows.append(w)
            if w["active_high_band_blocks"]>=4:events.append({"seconds":w["start_seconds"],"type":"sustained_high_band_energy"})
            if w["active_sub_bass_blocks"]>=4:events.append({"seconds":w["start_seconds"],"type":"sustained_sub_bass_energy"})
    duration=frames/rate
    # Exclude intentional entry and exit fades from level-rise diagnostics.
    events=[e for e in events if e["type"]!="abrupt_level_rise" or 3<=e["seconds"]<duration-3]
    return {"seconds":round(duration,3),"window_seconds":6,"hop_seconds":3,"windows":windows,"events":events,"status":"review_required" if events else "heuristic_checks_passed","scope":"RMS and spectral energy diagnostics; flags are not proof of alarm tones, distortion or artistic quality"}

def inspect(path,rate=48000):
    proc=subprocess.Popen(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(path),"-map","0:a:0","-ar",str(rate),"-ac","2","-f","f32le","pipe:1"],stdout=subprocess.PIPE)
    def blocks():
        while True:
            raw=proc.stdout.read(rate*2*4)
            if not raw:break
            yield np.frombuffer(raw,dtype="<f4").reshape(-1,2)
    try:
        result=review_blocks(blocks(),rate)
        if proc.wait()!=0:raise RuntimeError("Sleep audio decode failed")
        if result["seconds"]<=0:raise RuntimeError("Empty sleep audio")
        return result
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        proc.stdout.close()
