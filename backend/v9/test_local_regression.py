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
if __name__=="__main__":unittest.main()
