import unittest
from types import SimpleNamespace as NS
from producer_brain import shape_sleep, evaluate
from request import normalize, command

class Regression(unittest.TestCase):
    def test_trained_tempo(self):
        r=normalize(dict(engine="trained",preset="deep_sleep",bpm=44,instruments=["steinway_b"],nature="none",seconds=30,format="m4a",aac_mode="balanced",mastering="sleep",variations=1,job="regression"))
        self.assertEqual(r["bpm"],44)
        self.assertEqual(command(r,70)[-2:],["--bpm","44"])
    def test_preserve_chords(self):
        notes=[NS(pitch=p,start=t,end=t+1.4,velocity=45+i) for i,(t,p) in enumerate((t,p) for t,ps in [(0,[48,60,64]),(4,[50,62,65]),(8,[43,59,67]),(12,[48,60,64]),(16,[45,60,64]),(20,[41,57,65]),(24,[43,59,67]),(28,[48,60,64])] for p in ps)]
        before=[(n.pitch,n.start,n.end) for n in notes]
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=notes,control_changes=[])])
        req=dict(mood="deep_sleep",programs=[0],seconds=30)
        shape_sleep(midi,req)
        self.assertEqual(len(notes),len(before))
        shifts={n.pitch-p for n,(p,s,e) in zip(notes,before)}
        self.assertEqual(len(shifts),1)
        self.assertEqual(next(iter(shifts))%12,0)
        self.assertTrue(all(0<=n.start<n.end<=30 for n in notes))
        self.assertTrue(all(abs((notes[i].start-notes[0].start)-(before[i][1]-before[0][1])*(notes[-1].start-notes[0].start)/28)<1e-6 for i in range(len(notes))))
        self.assertTrue(evaluate(midi,req)["eligible"])
class StudioRegression(unittest.TestCase):
    def test_soft_prompt(self):
        from local_studio import compile_prompt
        self.assertEqual(compile_prompt("Soft piano for deep sleep")["touch"],"gentle")
        self.assertEqual(compile_prompt("Soft piano for deep sleep")["bpm"],40)
        self.assertEqual(compile_prompt("Soft piano at 44 BPM")["bpm"],44)
        self.assertEqual(compile_prompt("Deep sleep piano")["bpm"],44)
        self.assertEqual(compile_prompt("Deep sleep piano without rain")["touch"],"expressive")
        with self.assertRaises(ValueError):compile_prompt("Piano with flute")

    def test_section_progress(self):
        import tempfile
        from pathlib import Path
        from local_studio import section_progress
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"job.log"
            self.assertIsNone(section_progress(p))
            p.write_text("Variation 1: section 1/65 saved\nVariation 1: section 2/65 saved\n")
            self.assertEqual(section_progress(p),(2,65))

    def test_failure_reason_and_library(self):
        import tempfile,json
        from pathlib import Path
        from unittest.mock import patch
        import local_studio as s
        with tempfile.TemporaryDirectory() as temp, patch.object(s,"ROOT",Path(temp)):
            folder=Path(temp)/"jobs"/"testjob"/"variation_1"
            folder.mkdir(parents=True)
            (folder/"section_0000_rejected.json").write_text(json.dumps({"concerns":["excessive note overlap"]}))
            self.assertEqual(s.failure_reason("testjob",1),"excessive note overlap")
            self.assertEqual(s.library(),[])
            (folder/"music.m4a").write_bytes(b"fixture")
            (folder/"completed.json").write_text(json.dumps({"seconds":30,"quality":{"release_verification":{"status":"verified"}}}))
            self.assertEqual(s.library()[0]["job"],"testjob")
            self.assertIsNone(s.library_entry("../testjob"))

    def test_http_status_and_origin(self):
        import http.client,threading,json
        from unittest.mock import patch
        import local_studio as s
        from http.server import ThreadingHTTPServer
        with ThreadingHTTPServer(("127.0.0.1",0),s.Handler) as server:
            port=server.server_address[1]
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                with patch.object(s,"PORT",port),patch.object(s,"ORIGIN",f"http://127.0.0.1:{port}"):
                    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
                    conn.request("GET","/status")
                    response=conn.getresponse()
                    self.assertEqual(response.status,403)
                    response.read()
                    conn.request("GET","/status",headers={"X-Auraluna-Token":s.TOKEN})
                    response=conn.getresponse()
                    self.assertEqual(response.status,200)
                    self.assertEqual(json.loads(response.read())["state"],"IDLE")
                    conn.request("POST","/stop",body="{}",headers={"X-Auraluna-Token":s.TOKEN,"Origin":"https://example.com"})
                    response=conn.getresponse()
                    self.assertEqual(response.status,403)
                    response.read()
                    conn.close()
            finally:
                server.shutdown()
                worker.join(timeout=5)

if __name__=="__main__":unittest.main()

