import sys, unittest, tempfile
from pathlib import Path
import numpy as np
import soundfile as sf
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend/v9"))
from audit_assets import audit
from request import normalize
from join_parts import smooth_filter, smooth_join
import subprocess, shutil, json
from stop_runner import supervise

class Checks(unittest.TestCase):
    def test_stop_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "stopped.txt"
            self.assertEqual(supervise(["missing-command"], lambda: True, marker), 0)
            self.assertTrue(marker.exists())
            marker.unlink()
            checks = iter([False, True])
            self.assertEqual(supervise([sys.executable, "-c", "import time;time.sleep(60)"], lambda: next(checks), marker, 0.05), 0)
            self.assertTrue(marker.exists())
            marker.unlink()
            self.assertEqual(supervise([sys.executable, "-c", "raise SystemExit(3)"], lambda: False, marker), 3)
            self.assertFalse(marker.exists())

    def test_request(self):
        r=normalize(dict(job="Test01",instruments=["flute"],nature_layers={},seconds=60,engine="studio",format="flac"))
        self.assertEqual(r["seconds"],60)
        self.assertEqual(r["instruments"],["flute"])
        for patch in ({"seconds":0},{"instruments":["unknown"]},{"gains":{"flute":100}},{"seed":"bad seed"}):
            with self.assertRaises(ValueError):normalize({**r,**patch})
    def test_focus_preset(self):
        for prompt in ('Relaxing Music for Focus and Productivity','instrumental for deep work'):
            r=normalize(dict(job='FocusTest',prompt=prompt,seconds=60,engine='studio'))
            self.assertEqual(r['preset'],'study_focus')
            self.assertEqual(r['instruments'],['felt_piano','harp'])
            self.assertEqual(r['nature_layers'],{})
    def test_asset_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            sf.write(root/"fixture.wav",np.zeros((48000,2)),48000,subtype="PCM_24")
            # Synthetic test fixture only: not a real library asset or licence claim.
            record=dict(path="fixture.wav",title="Fixture",creator="Test",source_url="https://example.org/fixture",license="CC0-1.0",license_url="https://creativecommons.org/publicdomain/zero/1.0/",evidence="Unit test only",reviewed_by="Test",reviewed_on="2026-11-27",category="flute")
            out=audit(root,[record,record,{**record,"license":"CC-BY-NC-4.0"},{**record,"path":"../missing.wav"}])
            self.assertEqual(out["accepted_count"],1)
            self.assertEqual(out["rejected_count"],3)
    def test_smooth_join_graph(self):
        graph,last=smooth_filter(12,12)
        self.assertEqual(graph.count("acrossfade=d=12:c1=tri:c2=tri"),11)
        self.assertEqual(last,"[mix11]")
        with self.assertRaises(ValueError):smooth_filter(13)
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg unavailable")
    def test_actual_transition_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            sr=48000
            seconds=6
            time=np.arange(sr*seconds)/sr
            paths=[]
            for i,freq in enumerate((220,330,440)):
                wave=.12*np.sin(2*np.pi*freq*time)
                path=root/f"part{i}.wav"
                sf.write(path,np.column_stack((wave,wave)),sr,subtype="PCM_24")
                paths.append(path)
            for fmt,rate in (("m4a","256k"),("mp3","320k")):
                out=root/("mix."+fmt)
                smooth_join(paths,out,fmt,rate,2)
                decoded=subprocess.check_output(["ffmpeg","-v","error","-i",str(out),"-f","f32le","-acodec","pcm_f32le","-"])
                samples=np.frombuffer(decoded,dtype="<f4").reshape(-1,2)
                self.assertLess(abs(len(samples)/sr-14),.1)
                self.assertTrue(np.isfinite(samples).all())
                self.assertLess(np.max(np.abs(samples)),.85)
                for center in (5,9):
                    part=samples[int((center-.5)*sr):int((center+.5)*sr)]
                    self.assertGreater(np.sqrt(np.mean(part**2)),.025)
                print("Transition fixture",fmt,"seconds",len(samples)/sr,"peak",float(np.max(np.abs(samples))))
    def test_acoustic_v2_renderer(self):
        import acoustic_v2_render as av
        import hashlib
        from types import SimpleNamespace
        from unittest.mock import patch
        # Synthetic test fixtures, never distributed or used in production.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);bank="meta_piano";(root/bank).mkdir()
            records=[]
            for pitch in range(21,109):
                filename=f"note{pitch}.wav"
                t=np.arange(4800)/48000
                sf.write(root/bank/filename,.1*np.sin(2*np.pi*440*t),48000,subtype="PCM_24")
                records.append(dict(file=filename,midi_note=pitch,velocity_layer=1,velocity_range=[1,127],string=None,sha256=hashlib.sha256((root/bank/filename).read_bytes()).hexdigest()))
            def save(items):
                av.index.cache_clear()
                (root/"instrument_sample_map.json").write_text(json.dumps({bank:dict(license="CC0-1.0",samples=items)}))
            with patch.dict(av.COUNTS,{bank:88}):
                save(records)
                notes=[SimpleNamespace(pitch=60,start=.1,end=.2,velocity=40)]
                audio=av.render(root,bank,notes,48000,np.random.default_rng(42))
                self.assertEqual(audio.shape,(48000,2))
                self.assertTrue(np.isfinite(audio).all())
                self.assertGreater(np.max(np.abs(audio)),.01)
                self.assertEqual(float(np.max(np.abs(audio[:4800]))),0.)
                save([*records[:-1],records[0]])
                with self.assertRaisesRegex(RuntimeError,"Duplicate"):av.index(bank,str(root))
                save(records)
                (root/bank/records[0]["file"]).unlink()
                with self.assertRaisesRegex(RuntimeError,"Missing"):av.index(bank,str(root))
                bad=root/bank/"bad.wav"
                sf.write(bad,np.zeros(4800),48000,subtype="PCM_24")
                with self.assertRaisesRegex(RuntimeError,"Invalid acoustic recording"):av.read(str(bad),hashlib.sha256(bad.read_bytes()).hexdigest())
                with self.assertRaisesRegex(RuntimeError,"checksum"):av.read(str(bad),"0"*64)
            av.index.cache_clear();av.read.cache_clear()

    def test_premium_acoustic_request(self):
        for name in ("upright_piano","nylon_guitar","steel_guitar"):
            req=dict(job="AcousticTest",instruments=[name],nature_layers={},seconds=60,engine="studio",format="flac")
            self.assertEqual(normalize(req)["instruments"],[name])
            with self.assertRaises(ValueError):normalize({**req,"seconds":181})

    def test_pcm24_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"test.flac"
            x=np.random.default_rng(42).integers(-8388608,8388608,(48000,2),dtype=np.int32)<<8
            sf.write(p,x,48000,subtype="PCM_24")
            y,sr=sf.read(p,dtype="int32",always_2d=True)
            self.assertEqual(sr,48000)
            np.testing.assert_array_equal(x,y)
if __name__=="__main__":unittest.main()
