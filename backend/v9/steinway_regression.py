"""Run with python backend/v9/steinway_regression.py; synthetic fixtures only."""
import hashlib,json,tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import soundfile as sf
import expansion_render as e

def note(p,s,t,v=48):
    return SimpleNamespace(pitch=p,start=s,end=t,velocity=v)

def main():
    notes=[note(48,0,.5),note(60,.1,.5),note(50,.8,1.3),note(60,1.,1.5)]
    ends=e.piano_pedal_releases(notes)
    assert abs(ends[0]-.9)<1e-8 and abs(ends[1]-.9)<1e-8
    assert ends[2]>1.3 and ends[3]<=2.65+1e-8
    controls=[SimpleNamespace(number=64,time=.2,value=127),SimpleNamespace(number=64,time=1.2,value=0)]
    actual=e.recorded_pedal_ends(notes,controls,4*e.SR)
    assert np.allclose(actual,[1.55,1.55,1.65,1.85])
    assert e.recorded_pedal_ends([note(60,0,.5)],[],e.SR)==[.85]
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);bank=root/"steinway_b"/"steinway_b";bank.mkdir(parents=True)
        rows=[]
        for pitch in (48,50,60):
            t=np.arange(e.SR*3)/e.SR
            rng=np.random.default_rng(pitch)
            mono=.2*np.sin(2*np.pi*440*2**((pitch-69)/12)*t)*np.exp(-4*t)
            mono[t>2.5]=0
            x=np.column_stack((mono,mono*.9))+rng.normal(0,1e-5,(len(t),2))
            f=bank/"fixture.wav";sf.write(f,x,e.SR,subtype="PCM_24")
            digest=hashlib.sha256(f.read_bytes()).hexdigest();f.rename(bank/(digest+".wav"))
            rows.append(dict(path=digest+".wav",id=digest,instrument="steinway_b",license="CC0-1.0",pitch_verified=True,technical_verified=True,articulation="NoSus",midi=pitch,measured_midi=float(pitch),dynamic_label="p1"))
        (bank/"manifest.json").write_text(json.dumps(dict(bank="steinway_b",license="CC0-1.0",samples=rows)))
        assert e.bank_directory(root,"steinway_b")==bank
        y=e.render(root,"steinway_b",notes,4*e.SR,np.random.default_rng(1))
        assert y.shape==(4*e.SR,2) and np.isfinite(y).all()
        assert np.max(np.abs(y))>0.001 and np.max(np.abs(y))<1
        assert np.max(np.abs(y[-1000:]))==0
        pedal_audio=e.render(root,"steinway_b",notes,4*e.SR,np.random.default_rng(1),pedal_controls=controls)
        assert pedal_audio.shape==y.shape and np.isfinite(pedal_audio).all()
        assert not np.array_equal(pedal_audio,y)
        f=bank/rows[0]["path"]
        metrics=e.sample_diagnostics(str(f),rows[0]["id"])
        assert metrics["terminal_noise_candidate"] and metrics["near_full_scale_fraction"]==0
        assert metrics["terminal_rms_dbfs"] < -80
        assert hashlib.sha256(f.read_bytes()).hexdigest()==rows[0]["id"]
        # Continuous renderer: exercise real PCM mixing against the synthetic
        # verified fixture, including a sustained note across a view boundary.
        import pretty_midi as pm
        from continuous_render import prepare,read_view,write_view
        from reference_audio import compare
        score=pm.PrettyMIDI(initial_tempo=60)
        track=pm.Instrument(0)
        track.notes=[pm.Note(38,48,0.,2.4),pm.Note(36,60,1.4,3.8),
                     pm.Note(30,50,3.2,4.8)]
        track.control_changes=[pm.ControlChange(64,100,1.8),pm.ControlChange(64,0,3.1)]
        score.instruments.append(track)
        midi=root/"master.mid";score.write(str(midi))
        output=root/"output";output.mkdir()
        master=prepare(score,midi,output,6,root)
        a=read_view(master,0,3*e.SR)
        b=read_view(master,2*e.SR,3*e.SR)
        assert a.shape==(3*e.SR,2) and b.shape==a.shape
        assert np.array_equal(a[2*e.SR:],b[:e.SR]),"PCM overlap differs"
        assert np.max(np.abs(a[2*e.SR:]))>1e-5,"No audible cross-boundary sustain in fixture"
        assert prepare(score,midi,output,6,root)==master,"Checkpoint not reusable"
        pad=read_view(master,5*e.SR,2*e.SR)
        assert np.max(np.abs(pad[e.SR:]))==0
        result=compare(master)
        assert result["status"]=="measured" and result["actual"]["duration_seconds"]==6.
        assert result["artistic_approval"] is False
        print("PASS: continuous acoustic PCM fixture, exact overlap, checkpoint reuse, final padding, decoded benchmark")
        # Explicit rejection of ambiguous nesting.
        (bank.parent/"manifest.json").write_text("{}")
        try:e.bank_directory(root,"steinway_b")
        except RuntimeError:pass
        else:raise AssertionError("Ambiguous bank accepted")
    print("PASS: nested layout, pedal boundaries, finite stereo, source integrity, ambiguity rejection")

if __name__=="__main__":main()
