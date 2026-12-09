"""CPU-only regression tests; no private samples or model weights needed."""
import unittest
from types import SimpleNamespace as N
from unittest.mock import patch
import numpy as np
import expansion_render as renderer

class PedalTests(unittest.TestCase):
    def render(self, controls):
        note=N(start=0.,end=.5,pitch=60,velocity=45)
        row={"midi":60,"measured_midi":60,"dynamic_label":"p","id":"fixture","path":"fixture.wav"}
        sr=renderer.SR
        with patch.object(renderer,"index",return_value=[row]), patch.object(renderer,"bank_directory",return_value=renderer.Path(".")), patch.object(renderer,"piano_pitch",return_value=np.ones((sr*4,2),dtype=np.float32)), patch.object(renderer,"sample_diagnostics",return_value={"near_full_scale_fraction":0.0,"dc_offset":0.0,"terminal_noise_candidate":False}):
            return renderer.render(".", "steinway_b", [note],sr*4,np.random.default_rng(1),pedal_controls=controls,solo_sleep=True)
    def test_explicit_sustain_survives_sleep_mode(self):
        a=self.render([N(number=64,time=0.,value=127),N(number=64,time=2.,value=0)])
        b=self.render([])
        self.assertGreater(float(np.max(abs(a[renderer.SR:renderer.SR*2]))),.01)
        self.assertEqual(float(np.max(abs(b[renderer.SR:]))),0.)
    def test_no_pedal_data_preserves_legacy_tail(self):
        a=self.render(None)
        b=self.render([])
        self.assertGreater(np.count_nonzero(a),np.count_nonzero(b))
if __name__=="__main__":
    unittest.main()
