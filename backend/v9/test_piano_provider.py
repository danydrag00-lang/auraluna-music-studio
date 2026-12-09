"""Contract fixtures only: these tests do not demonstrate learned performance."""
import json
import tempfile
import unittest
from pathlib import Path
import pretty_midi as pm
from piano_provider import configuration, digest, perform, validate

class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.provider=self.root/"provider.py"
        self.provider.write_text("import json,sys,shutil\nr=json.load(open(sys.argv[1]))\nshutil.copyfile(r['source'],r['output'])\n")
        self.checkpoint=self.root/"fixture.bin"
        self.checkpoint.write_bytes(b"test fixture only")
        self.manifest=self.root/"manifest.json"
        self.data={"schema":1,"training_source":"human_performance","synthetic_only":False,"commercial_use":True,"validated_styles":["deep_sleep"],"checkpoint":self.checkpoint.name,"checkpoint_sha256":digest(self.checkpoint),"provider_sha256":digest(self.provider)}
        self.write_manifest()
    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.data))
    def config(self,style="deep_sleep"):
        return configuration(self.provider,self.manifest,style)
    def midi(self,name,pitch=60,program=0,end=1.5):
        path=self.root/name
        m=pm.PrettyMIDI()
        t=pm.Instrument(program)
        t.notes.append(pm.Note(45,pitch,.25,end))
        t.control_changes=[pm.ControlChange(64,100,.3),pm.ControlChange(64,0,1.8)]
        m.instruments.append(t)
        m.write(str(path))
        return path
    def test_manifest_integrity(self):
        self.assertEqual(self.config()["checkpoint_sha256"],digest(self.checkpoint))
        self.checkpoint.write_bytes(b"changed")
        with self.assertRaises(ValueError):self.config()
    def test_reject_synthetic_declaration(self):
        self.data["synthetic_only"]=True
        self.write_manifest()
        with self.assertRaises(ValueError):self.config()
    def test_unvalidated_style(self):
        with self.assertRaises(ValueError):self.config("unvalidated")
    def test_pitch_and_program_validation(self):
        src=self.midi("source.mid")
        for path in (self.midi("changed.mid",pitch=61),self.midi("wrong.mid",program=40),self.midi("long.mid",end=4)):
            with self.assertRaises(ValueError):validate(src,path,3)
    def test_provider_contract(self):
        src=self.midi("source.mid")
        dest=self.root/"performed.mid"
        report=perform(self.config(),src,dest,3,42)
        self.assertEqual(report["notes"],1)
        self.assertFalse(report["artistic_approval"])
        self.assertTrue(dest.exists())
        self.assertFalse(dest.with_suffix(".request.json").exists())
    def test_invalid_output_cleanup(self):
        self.provider.write_text("import json,sys\nr=json.load(open(sys.argv[1]))\nopen(r['output'],'wb').write(b'invalid')\n")
        self.data["provider_sha256"]=digest(self.provider)
        self.write_manifest()
        dest=self.root/"performed.mid"
        with self.assertRaises(Exception):perform(self.config(),self.midi("source.mid"),dest,3,42)
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_suffix(".request.json").exists())

if __name__=="__main__":
    unittest.main()
