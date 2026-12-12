"""Reference-character comparison: aggregate acoustic measurements, no melody.
The reference measurements were taken from the user-supplied decoded audio on
2026-12-12. No reference audio, MIDI transcription or melody is stored here.
"""
import subprocess
import re
import numpy as np

SR=48000
REFERENCES={
    "solo_piano":{
        "duration_seconds":437.975,"rms_dbfs":-18.806,"peak_dbfs":-.57,
        "spectral_fraction_below_1khz":.993376,"spectral_fraction_above_4khz":0.,
        "spectral_fraction_200_500hz":.386927,"spectral_centroid_hz":360.98,
        "mono_fold_down_db":-1.855,"stereo_normalized_cross_product":.3048,
        "active_level_p90_p10_db":9.216,"active_brightness_p90":0.,
        "abrupt_level_rise_count":9,"integrated_lufs":-16.4,
        "loudness_range_lu":6.4,"true_peak_dbtp":-.6},
    "piano_with_nature":{
        "duration_seconds":1306.866,"rms_dbfs":-25.681,"peak_dbfs":-7.48,
        "spectral_fraction_below_1khz":.978977,"spectral_fraction_above_4khz":.000183,
        "spectral_fraction_200_500hz":.403212,"spectral_centroid_hz":371.31,
        "mono_fold_down_db":-1.943,"stereo_normalized_cross_product":.2787,
        "active_level_p90_p10_db":6.616,"active_brightness_p90":.00055,
        "abrupt_level_rise_count":1,"integrated_lufs":-23.5,
        "loudness_range_lu":5.8,"true_peak_dbtp":-7.5}}

def measure(path):
    proc=subprocess.Popen(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(path),
        "-map","0:a:0","-ar",str(SR),"-ac","2","-f","f32le","pipe:1"],stdout=subprocess.PIPE)
    energies=np.zeros(5)
    total_power=squares=mono=product=weighted=peaks=0.
    channel_sq=np.zeros(2)
    frames=0
    levels=[]; brightness=[]; rises=[]; previous=None
    try:
        while True:
            raw=proc.stdout.read(SR*8)
            if not raw:break
            x=np.frombuffer(raw,dtype="<f4").reshape(-1,2).astype(np.float64)
            if not np.isfinite(x).all():raise ValueError("Nonfinite reference PCM")
            n=len(x); frames+=n
            power=(np.abs(np.fft.rfft(x*np.hanning(n)[:,None],axis=0))**2).sum(axis=1)
            hz=np.fft.rfftfreq(n,1/SR)
            e=power.sum(); total_power+=e; weighted+=np.dot(hz,power)
            for i,(lo,hi) in enumerate([(0,45),(45,200),(200,500),(500,1000),(4000,SR/2+1)]):
                energies[i]+=power[(hz>=lo)&(hz<hi)].sum()
            squares+=np.sum(x*x); mono+=np.sum(np.mean(x,axis=1)**2)
            channel_sq+=np.sum(x*x,axis=0); product+=np.dot(x[:,0],x[:,1])
            peaks=max(peaks,float(np.max(np.abs(x))))
            db=10*np.log10(max(np.mean(x*x),1e-24)); levels.append(float(db))
            if db>-50 and previous is not None and previous>-50 and db-previous>12:
                rises.append(round((frames-n)/SR,2))
            previous=db
            if db>-45:brightness.append(float(power[hz>=4000].sum()/max(e,1e-24)))
        if proc.wait()!=0 or not frames:raise ValueError("Acoustic benchmark decode failed")
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        proc.stdout.close()
    if total_power<=1e-20:raise ValueError("Silent acoustic benchmark")
    active=[x for x in levels if x>-50]
    denom=max(total_power,1e-24)
    result=dict(duration_seconds=round(frames/SR,3),
        rms_dbfs=round(float(10*np.log10(max(squares/(frames*2),1e-24))),3),
        peak_dbfs=round(float(20*np.log10(max(peaks,1e-12))),3),
        spectral_fraction_below_1khz=round(float(sum(energies[:4])/denom),6),
        spectral_fraction_above_4khz=round(float(energies[-1]/denom),6),
        spectral_fraction_200_500hz=round(float(energies[2]/denom),6),
        spectral_centroid_hz=round(float(weighted/denom),2),
        mono_fold_down_db=round(float(10*np.log10(max(mono,1e-24)/max(squares/2,1e-24))),3),
        stereo_normalized_cross_product=round(float(product/max(np.sqrt(channel_sq.prod()),1e-24)),4),
        active_level_p90_p10_db=round(float(np.percentile(active,90)-np.percentile(active,10)),3) if active else None,
        active_brightness_p90=round(float(np.percentile(brightness,90)),6) if brightness else None,
        abrupt_level_rise_count=len([x for x in rises if 3<=x<frames/SR-3]))
    loud=subprocess.run(["ffmpeg","-nostdin","-hide_banner","-i",str(path),
        "-af","ebur128=peak=true","-f","null","-"],capture_output=True,text=True,check=True).stderr.rsplit("Summary:",1)[-1]
    for key,pat in [("integrated_lufs",r"I:\s*([\-\d.]+) LUFS"),
                    ("loudness_range_lu",r"LRA:\s*([\-\d.]+) LU"),
                    ("true_peak_dbtp",r"Peak:\s*([\-\d.]+) dBFS")]:
        m=re.search(pat,loud)
        if not m:raise ValueError("Missing decoded benchmark metric: "+key)
        result[key]=float(m.group(1))
    return result

def compare(path):
    actual=measure(path)
    # Compare sound character rather than reference duration or absolute
    # mastering loudness. The nature recording is secondary because it contains
    # ambience and codec bandwidth may influence the upper spectral band.
    keys=("spectral_fraction_below_1khz","spectral_fraction_above_4khz",
        "spectral_fraction_200_500hz","spectral_centroid_hz","mono_fold_down_db",
        "active_level_p90_p10_db","loudness_range_lu","active_brightness_p90")
    differences={name:{key:round(actual[key]-ref[key],6)
        for key in keys if actual[key] is not None and ref[key] is not None}
        for name,ref in REFERENCES.items()}
    return {"status":"measured","primary_reference":"solo_piano",
        "actual":actual,"reference_profiles":REFERENCES,"differences":differences,
        "reference_audio_stored":False,"artistic_approval":False,
        "scope":"Measured spectral, stereo and dynamic characteristics only; reference is not a melody source. No calibrated artistic match threshold, noise separation, or human approval."}
