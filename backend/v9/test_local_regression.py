import unittest
from types import SimpleNamespace as NS
from producer_brain import shape_sleep, evaluate
from request import normalize, command

class Regression(unittest.TestCase):
    def test_piano_note_awareness(self):
        from producer_brain import piano_note_review
        def notes(pitches):
            return [NS(pitch=p,start=float(i),end=i+.8,velocity=40) for i,p in enumerate(pitches)]
        static=piano_note_review(notes([60]*12))
        self.assertTrue(static["hard_reject"])
        self.assertEqual(static["note_counts"],{"C4":12})
        melody=notes([60,62,64,67,65,64,62,60,60,64,67,60])
        bass=[NS(pitch=36,start=float(i),end=i+.8,velocity=32) for i in range(12)]
        self.assertFalse(piano_note_review(melody+bass)["hard_reject"])
        self.assertTrue(piano_note_review(notes([109]))["hard_reject"])
        chord=[NS(pitch=p,start=float(i),end=i+.8,velocity=40) for i in range(12) for p in (48,60,64)]
        self.assertTrue(piano_note_review(chord)["hard_reject"])

    def test_advisory_music_selection(self):
        from producer_brain import advisory_mode,rank_music
        req=dict(continuous_music=True,mood="deep_sleep",programs=[0])
        self.assertTrue(advisory_mode(req))
        self.assertFalse(advisory_mode(dict(req,continuous_music=False)))
        self.assertGreater(rank_music({"score":90,"concerns":[]}),rank_music({"score":95,"concerns":["repeated chords"]}))
    def test_advisory_compact_phrase_rejects_stagnant_chords(self):
        from producer_brain import compact_sleep_phrase
        notes=[NS(pitch=p,start=i*.6,end=i*.6+.5,velocity=42) for i in range(60) for p in (48,60,64)]
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=notes,control_changes=[])])
        req=dict(mood="deep_sleep",programs=[0],seconds=59,continuous_music=True)
        self.assertIsNone(compact_sleep_phrase(midi,req))

    def test_align_section_register(self):
        from producer_brain import align_section_register, continuity_review
        notes=[NS(pitch=p,start=float(i),end=i+.8,velocity=35) for i,p in enumerate([80,77,79,75,77,72])]
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=notes)])
        before=[(n.pitch,n.start,n.end) for n in notes]
        previous={"upper_voice":[53,55,56]}
        result=align_section_register(midi,previous)
        self.assertEqual(result["before"],24)
        self.assertEqual(result["after"],0)
        self.assertEqual(result["octave_shift"],-24)
        self.assertTrue(all(n.pitch-p==-24 and n.start==s and n.end==e for n,(p,s,e) in zip(notes,before)))
        self.assertNotIn("abrupt upper voice register change at section boundary",continuity_review(midi,previous=previous)["concerns"])
    def test_register_alignment_does_not_force_invalid_range(self):
        from producer_brain import align_section_register
        notes=[NS(pitch=p,start=0.,end=1.,velocity=35) for p in (28,84)]
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=notes)])
        result=align_section_register(midi,{"upper_voice":[48]})
        self.assertEqual(result["octave_shift"],0)
        self.assertTrue(all(36<=n.pitch<=84 for n in notes))
        self.assertEqual([n.pitch%12 for n in notes],[28%12,84%12])
        self.assertLess(notes[0].pitch,notes[1].pitch)
        self.assertTrue(result["changed"])
        self.assertLessEqual(result["after"],19)
        self.assertEqual([(n.start,n.end) for n in notes],[(0.,1.),(0.,1.)])

    def test_continuity_rejects_static_block_chords(self):
        from producer_brain import continuity_review
        notes=[NS(pitch=p,start=float(i),end=i+.8,velocity=35) for i in range(24) for p in (48,60,64)]
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=notes)])
        report=continuity_review(midi)
        self.assertIn("repeated block chords without harmonic movement",report["concerns"])
        self.assertIn("insufficient upper voice development",report["concerns"])
    def test_continuity_accepts_developing_melody(self):
        from producer_brain import continuity_review,musical_identity
        melody=[64,67,69,67,65,62,64,60,62,65,67,64,69,67,65,64]
        def piece(pitches):
            notes=[NS(pitch=p,start=float(i),end=i+.8,velocity=35) for i,p in enumerate(pitches)]
            notes.extend(NS(pitch=p,start=float(i),end=i+1.8,velocity=30) for i,p in [(0,48),(4,53),(8,55),(12,48)])
            return NS(instruments=[NS(program=0,is_drum=False,notes=notes)])
        first=piece(melody)
        second=piece(melody[4:]+melody[:4])
        report=continuity_review(second,musical_identity(first),musical_identity(first))
        self.assertEqual(report["concerns"],[])
        self.assertEqual(report["outside_key_duration_fraction"],0.)

    def test_compact_neural_density_recovery(self):
        from producer_brain import compact_sleep_phrase
        notes=[]
        # Dense but developing musical source, not five identical attacks
        # per chord. Avoid literal four-note hooks in the valid fixture.
        import random
        rng=random.Random(814)
        chords={60:(48,55,60),62:(43,55,62),64:(48,55,64),
                65:(41,53,65),67:(43,55,67),69:(45,57,69),72:(48,60,72)}
        melody=[]
        used=set()
        for i in range(126):
            options=[p for p in chords if not melody or p!=melody[-1]]
            options=[p for p in options if tuple(melody[-3:]+[p]) not in used]
            pitch=rng.choice(options)
            melody.append(pitch)
            if len(melody)>=4:used.add(tuple(melody[-4:]))
            for p in chords[pitch]:
                notes.append(NS(pitch=p,start=i*.36,end=i*.36+.34,velocity=42))
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=notes,control_changes=[])])
        req=dict(mood="deep_sleep",programs=[0],seconds=59)
        recovered=compact_sleep_phrase(midi,req)
        self.assertIsNotNone(recovered)
        phrase,report=recovered
        self.assertTrue(report["eligible"])
        self.assertLessEqual(report["density"],3.5)
        self.assertEqual(len(notes),378)
        self.assertEqual(len(phrase.instruments[0].notes)%3,0)
        self.assertGreater(max(n.end for n in phrase.instruments[0].notes),57.5)
    def test_compact_recovery_rejects_impossible_density(self):
        from producer_brain import compact_sleep_phrase
        notes=[NS(pitch=p,start=i*.28,end=i*.28+.26,velocity=42) for i in range(126) for p in (48,60,64)]
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=notes,control_changes=[])])
        self.assertIsNone(compact_sleep_phrase(midi,dict(mood="deep_sleep",programs=[0],seconds=59)))

    def test_compact_recovery_rejects_unusable_phrase(self):
        from producer_brain import compact_sleep_phrase
        midi=NS(instruments=[NS(program=0,is_drum=False,notes=[NS(pitch=60,start=0.,end=1.,velocity=40)],control_changes=[])])
        self.assertIsNone(compact_sleep_phrase(midi,dict(mood="deep_sleep",programs=[0],seconds=59)))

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
class MusicalFlowRegression(unittest.TestCase):
    def test_reference_pentatonic_and_falling_line(self):
        from producer_brain import reference_wind_down
        result=reference_wind_down(self.notes([69,67,64,62,60]),8)["melody_rules"]
        self.assertEqual(result["pentatonic_fit"],1.)
        self.assertEqual(result["step_or_third_fraction"],1.)
        self.assertEqual(result["falling_phrase_fraction"],1.)
        self.assertEqual(result["leaps_above_fourth"],0)
    def test_reference_detects_large_leaps(self):
        from producer_brain import reference_wind_down
        result=reference_wind_down(self.notes([60,72,60,67]),8)["melody_rules"]
        self.assertEqual(result["leaps_above_fourth"],3)
    def test_reference_detects_second_literal_hook(self):
        from producer_brain import reference_wind_down
        result=reference_wind_down(self.notes([60,62,64,67]*2),8)
        self.assertIn(4,result["repeated_hook_lengths"])

    def test_reference_detects_hook_and_high_register(self):
        from producer_brain import reference_wind_down
        result=reference_wind_down(self.notes([84,86,88,89]*3),12)
        self.assertIn(4,result["repeated_hook_lengths"])
        self.assertEqual(result["high_register_fraction"],1.)
    def test_reference_prefers_middle_register(self):
        from producer_brain import reference_wind_down
        result=reference_wind_down(self.notes([60,64,67,65,62,64,69,67]),8)
        self.assertEqual(result["middle_melody_fraction"],1.)
        self.assertEqual(result["repeated_hook_lengths"],[])

    def notes(self,pitches,velocities=None):
        return [NS(pitch=p,start=i*.7,end=i*.7+.6,velocity=velocities[i] if velocities else 35) for i,p in enumerate(pitches)]
    def test_local_stall_rejected(self):
        from producer_brain import local_sleep_flow
        result=local_sleep_flow(self.notes([60,62,64]+[65]*7+[67,64,62]))
        self.assertIn("local stagnant piano phrase",result["concerns"])
    def test_exact_pattern_rejected(self):
        from producer_brain import local_sleep_flow
        result=local_sleep_flow(self.notes([60,64,67]*4))
        self.assertIn("local repeated exact piano pattern",result["concerns"])
    def test_register_change_rejected(self):
        from producer_brain import local_sleep_flow
        result=local_sleep_flow(self.notes([48,50,52,76,79,81]))
        self.assertIn("abrupt local register or touch change",result["concerns"])
    def test_developing_phrase_accepted(self):
        from producer_brain import local_sleep_flow
        result=local_sleep_flow(self.notes([60,64,67,65,62,64,69,67,64,62,60,57],[30,35,39,34,28,33,41,37,32,28,35,30]))
        self.assertEqual(result["concerns"],[])

class StudioRegression(unittest.TestCase):
    def test_soft_prompt(self):
        from local_studio import compile_prompt
        self.assertEqual(compile_prompt("Soft piano for deep sleep")["touch"],"gentle")
        self.assertEqual(compile_prompt("Soft piano for deep sleep")["bpm"],60)
        self.assertEqual(compile_prompt("Soft piano at 60 BPM")["bpm"],60)
        self.assertEqual(compile_prompt("Deep sleep piano")["bpm"],60)
        self.assertEqual(compile_prompt("Deep sleep piano without rain")["touch"],"gentle")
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


class ContinuousSubscriptionRegression(unittest.TestCase):
    def test_duration_schedule_and_continuous_intervals(self):
        from long_subscription import DURATIONS,schedule,spans
        for seconds in DURATIONS:
            intervals=spans(seconds)
            self.assertEqual(intervals[0][0],0)
            self.assertEqual(intervals[-1][1],seconds)
            self.assertTrue(all(a[1]==b[0] for a,b in zip(intervals,intervals[1:])))
            self.assertTrue(all(0<b-a<=120.000001 for a,b in intervals))
        self.assertEqual([int(x[1]) for x in schedule(3600)],[300,900,1800,2700,3300,3600])
        self.assertGreater(schedule(3600)[0][3],schedule(3600)[-1][3])

    def test_cross_boundary_duplicate_indices_and_targeted_edit(self):
        from long_subscription import duplicates,patch
        rows=[dict(pitch=p,start=float(i),end=i+.9,velocity=35)
              for i,p in enumerate([60,62,64,67,60,62,64,67])]
        rows.append(dict(pitch=36,start=4.,end=8.,velocity=29))
        issues=duplicates(rows)
        self.assertEqual(issues[0]["indices"],[4,5,6,7])
        changed=patch(rows,[{"index":6,"pitch":65}],issues)
        self.assertEqual(duplicates(changed),[])
        self.assertEqual(rows[6]["pitch"],64)
        self.assertEqual(changed[6]["pitch"],65)
        self.assertEqual([x for i,x in enumerate(changed) if i!=6],
                         [x for i,x in enumerate(rows) if i!=6])
        with self.assertRaises(ValueError):patch(rows,[{"index":8,"pitch":38}],issues)
        with self.assertRaises(ValueError):patch(rows,[{"index":0,"pitch":61}],issues)

    def test_sustain_crossing_and_same_key_overlap(self):
        from long_subscription import validate_rows
        prefix=[dict(pitch=60,start=96.,end=104.,velocity=35)]
        new=[dict(pitch=64,start=102.,end=109.,velocity=34),
             dict(pitch=36,start=100.,end=104.,velocity=28),
             dict(pitch=62,start=195.,end=199.,velocity=34)]
        self.assertEqual(len(validate_rows(new,300,100,200,prefix)),4)
        new[0]["pitch"]=60
        with self.assertRaisesRegex(ValueError,"Overlapping same piano key"):
            validate_rows(new,300,100,200,prefix)

    def test_musical_quality_scopes_corrections(self):
        from musical_quality import inspect,apply_edits
        rows=[dict(pitch=36,start=0.,end=4.,velocity=46),
              dict(pitch=60,start=0.,end=1.,velocity=35),
              dict(pitch=71,start=1.1,end=3.5,velocity=35),
              dict(pitch=70,start=1.2,end=3.5,velocity=30)]
        issues=inspect(rows)["issues"]
        self.assertIn("connected_leap",{x["kind"] for x in issues})
        self.assertIn("bass_masks_melody",{x["kind"] for x in issues})
        self.assertIn("sustained_close_semitone",{x["kind"] for x in issues})
        edits=[{"index":0,"field":"velocity","value":34},
               {"index":2,"field":"pitch","value":67}]
        corrected=apply_edits(rows,edits,issues)
        self.assertEqual(rows[0]["velocity"],46)
        self.assertEqual(corrected[0]["velocity"],34)
        self.assertEqual(corrected[2]["pitch"],67)
        self.assertEqual(corrected[1],rows[1])
        self.assertEqual(corrected[3],rows[3])
        self.assertEqual(inspect(corrected)["issues"],[])
        with self.assertRaises(ValueError):
            apply_edits(rows,[{"index":1,"field":"start","value":1}],issues)

    def test_musical_quality_allows_short_passing_dissonance(self):
        from musical_quality import inspect
        rows=[dict(pitch=48,start=0.,end=4.,velocity=29),
              dict(pitch=64,start=0.,end=1.2,velocity=38),
              dict(pitch=65,start=1.,end=1.3,velocity=36),
              dict(pitch=67,start=1.4,end=2.8,velocity=39)]
        self.assertEqual(inspect(rows)["issues"],[])
        self.assertFalse(inspect(rows)["artistic_approval"])

    def test_pedal_state_crosses_continuation(self):
        from long_subscription import validate_pedal
        prior=validate_pedal([{"time":98.,"value":80}],[],0,100,300)
        combined=validate_pedal([{"time":102.,"value":0}],prior,100,200,300)
        self.assertEqual(combined,[{"time":98.,"value":80},{"time":102.,"value":0}])
        with self.assertRaises(ValueError):
            validate_pedal([{"time":100.,"value":80}],prior,100,200,300)
        with self.assertRaises(ValueError):
            validate_pedal([],prior,200,300,300)

    def test_interrupted_job_recovery(self):
        import local_studio as studio
        from unittest.mock import patch
        from pathlib import Path
        import tempfile,time
        request=normalize(dict(engine="trained",preset="deep_sleep",bpm=60,instruments=["steinway_b"],
            nature="none",seconds=300,format="m4a",aac_mode="balanced",mastering="sleep",variations=1,job="recover"))
        request.update(subscription_composer=True,continuous_subscription=True)
        with tempfile.TemporaryDirectory() as d, patch.object(studio,"ROOT",Path(d)), patch.object(studio,"STATE",{}):
            studio.STATE.update(state="RUNNING",job="recover",seconds=300,request=request,
                prompt="fixture piano",profile={},resumable=True,resume=0,started=time.monotonic()-12.)
            studio.persist_active()
            studio.STATE.clear()
            studio.restore_active()
            self.assertEqual(studio.STATE["state"],"CANCELLED")
            self.assertTrue(studio.STATE["request"]["continuous_subscription"])
            self.assertTrue(studio.STATE["resumable"])
            self.assertGreaterEqual(studio.elapsed_state(studio.STATE),11.)

    def test_stop_terminates_process_group(self):
        import local_studio as studio
        from unittest.mock import patch
        import subprocess,sys,signal,os
        proc=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"],start_new_session=True)
        try:
            with patch.object(studio,"STATE",{"state":"STOPPING"}):
                os.killpg(proc.pid,signal.SIGTERM)
                self.assertEqual(studio.wait_child(proc),-signal.SIGTERM)
        finally:
            if proc.poll() is None:proc.kill();proc.wait()

    def test_checkpoint_recovery_without_replanning(self):
        from long_subscription import compose,PLAN,PASSAGE,spans
        from unittest.mock import patch
        from pathlib import Path
        import tempfile, json, sys
        from types import SimpleNamespace
        seconds=300
        intervals=spans(seconds)
        calls=[]
        # Distinct long-form fixture, not claimed as real musical output.
        patterns=[[60,62,64,65,67],[67,65,62,64,60],[62,67,64,62,65]]
        def notes(k):
            start,end=intervals[k]
            return [dict(pitch=p,start=start+i*(end-start-5)/4,
                         end=start+i*(end-start-5)/4+1.,velocity=35)
                    for i,p in enumerate(patterns[k])]
        def query(brief,schema,secs,bpm):
            if schema==PLAN:
                calls.append("plan")
                return {k:"fixture" for k in PLAN["required"]}
            self.assertEqual(schema,PASSAGE)
            k=sum(x=="passage" for x in calls)
            calls.append("passage")
            if k==1:raise RuntimeError("simulated subscription unavailable")
            return {"notes":notes(0 if k==0 else k-1),"pedal":[],"harmonic_context":"fixture harmony"}
        def writer(data,path,seconds,bpm):
            path.write_bytes(b"test-only-midi-placeholder")
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            with patch.dict(sys.modules,{"pretty_midi":SimpleNamespace(Note=lambda v,p,s,e:SimpleNamespace(velocity=v,pitch=p,start=s,end=e))}), \
                 patch("long_subscription.review_continuity",return_value=[]), \
                 patch("long_subscription.write_score",side_effect=writer):
                with self.assertRaisesRegex(RuntimeError,"simulated subscription"):
                    compose(folder,seconds,60,"fixture",query=query)
                saved=json.loads((folder/"long_composition.json").read_text())
                self.assertEqual(saved["accepted"],1)
                self.assertEqual(saved["notes"],notes(0))
                target=compose(folder,seconds,60,"fixture",query=query)
                self.assertTrue(target.is_file())
                final=json.loads((folder/"long_composition.json").read_text())
                self.assertEqual(final["accepted"],3)
                self.assertEqual(final["notes"][:5],saved["notes"])
                self.assertEqual(calls.count("plan"),1)
                with self.assertRaisesRegex(ValueError,"different musical request"):
                    compose(folder,seconds,60,"changed request",query=query)

if __name__=="__main__":unittest.main()

