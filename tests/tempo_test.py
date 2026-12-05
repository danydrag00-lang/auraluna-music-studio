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
from tempo import render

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

if __name__ == "__main__":
    unittest.main()
