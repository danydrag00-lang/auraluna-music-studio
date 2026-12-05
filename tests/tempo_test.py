"""Integration checks for the real FFmpeg/Rubber Band tempo renderer."""
import hashlib
import math
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "v9"))
from tempo import render, render_stems

class TempoTests(unittest.TestCase):
    def test_formats_pitch_duration_and_original(self):
        import array
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / "original.wav"
            rate = 48000
            with wave.open(str(source), "wb") as w:
                w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                w.writeframes(array.array("h", (int(8000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(rate * 6))).tobytes())
            original = hashlib.sha256(source.read_bytes()).digest()
            for speed in (0.5, 0.85, 1.0, 1.5):
                for suffix in (".wav", ".m4a", ".mp3"):
                    with self.subTest(speed=speed, format=suffix):
                        dest = root / (str(speed) + suffix)
                        render(source, dest, speed)
                        raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(dest), "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"])
                        samples = array.array("h", raw)
                        self.assertAlmostEqual(len(samples) / rate, 6 / speed, delta=0.2)
                        middle = samples[rate:rate*2]
                        crossings = sum(a <= 0 < b for a,b in zip(middle, middle[1:]))
                        self.assertAlmostEqual(crossings, 440, delta=5)
                        self.assertLess(max(map(abs,samples)), 32767)
                        with self.assertRaises(FileExistsError):
                            render(source, dest, speed)
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), original)
            for speed in (0.49, 1.51, float("nan")):
                with self.assertRaises(ValueError):
                    render(source, root / "invalid.wav", speed)

    def test_independent_stems_and_duration(self):
        import numpy as np
        import soundfile as sf
        rate = 48000
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            t = np.arange(rate * 8) / rate
            piano = root / "piano.wav"
            nature = root / "nature.wav"
            sf.write(piano, np.column_stack((0.15*np.sin(2*np.pi*440*t),np.zeros_like(t))), rate, subtype="PCM_24")
            sf.write(nature, np.column_stack((np.zeros_like(t),0.12*np.sin(2*np.pi*173*t))), rate, subtype="PCM_24")
            sources = {"piano": piano, "nature_forest": nature}
            hashes = {k: hashlib.sha256(p.read_bytes()).digest() for k,p in sources.items()}
            for speed in (0.5, 1.5):
                for keep in (False, True):
                    out = root / f"mix_{speed}_{keep}.wav"
                    render_stems(sources, out, {"piano":speed}, keep_duration=keep)
                    data, sr = sf.read(out)
                    self.assertEqual(sr, rate)
                    self.assertAlmostEqual(len(data)/rate, 8 if keep else 8/speed, delta=1/rate)
                    self.assertLessEqual(float(np.max(np.abs(data))),0.851)
                    for c,expected in enumerate((440,173)):
                        segment = data[rate:rate*2,c]
                        freq = np.argmax(np.abs(np.fft.rfft(segment)))
                        self.assertAlmostEqual(freq,expected,delta=3)
                    self.assertTrue(np.isfinite(data).all())
                    self.assertLess(float(np.max(np.abs(data[-1]))),1e-6)
            for suffix in (".wav", ".m4a", ".mp3"):
                out = root / ("muted"+suffix)
                render_stems(sources, out, {"piano":1.25}, {"piano":-60}, True)
                raw = subprocess.check_output(["ffmpeg","-v","error","-i",str(out),"-f","f32le","-"])
                data = np.frombuffer(raw,dtype="<f4").reshape(-1,2)
                self.assertAlmostEqual(len(data)/rate,8,delta=.1)
                self.assertLess(float(np.max(np.abs(data[:,0]))),.005)
                self.assertGreater(float(np.max(np.abs(data[:,1]))),.08)
            with self.assertRaises(ValueError):
                render_stems(sources,root/"silent.wav",gains={"piano":-60,"nature_forest":-60})
            self.assertFalse((root/"silent.wav").exists())
            self.assertEqual(hashes,{k:hashlib.sha256(p.read_bytes()).digest() for k,p in sources.items()})
            with self.assertRaises(ValueError):
                render_stems(sources, root/"bad.wav", {"missing":1.2})

if __name__ == "__main__":
    unittest.main()
