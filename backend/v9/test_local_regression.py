import unittest
from types import SimpleNamespace as NS
from producer_brain import shape_sleep, evaluate
from request import normalize, command

class Regression(unittest.TestCase):
    def test_automatic_same_job_recovery(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import local_studio as studio
        self.assertIsNone(studio.recovery_diagnosis("No space left on device"))
        self.assertIsNone(studio.recovery_diagnosis("Codex usage limit"))
        self.assertIsNotNone(studio.recovery_diagnosis("Composition rejected after 3 attempts"))
        self.assertIsNotNone(studio.recovery_diagnosis("Encoded audio exceeds true-peak ceiling"))
        self.assertIsNotNone(studio.recovery_diagnosis("opening peak exceeds calm introduction limit; master loudness outside delivery tolerance"))
        request={"job":"samejob"}
        for outcome,expected in (("COMPLETE",2),("FAILED",4),("CANCELLED",1)):
            calls=[]
            state={"job":"samejob","state":"RUNNING","workerActive":True}
            def fake_run(r,prompt,profile,resume):
                calls.append((r["job"],resume))
                state.update(state=outcome if len(calls)>1 or outcome=="CANCELLED" else "FAILED",error="Composition rejected",finished=1)
            with tempfile.TemporaryDirectory() as temp, patch.object(studio,"ROOT",Path(temp)), patch.object(studio,"STATE",state), patch.object(studio,"run_job",side_effect=fake_run):
                studio.run_with_recovery(request)
            self.assertEqual(calls,[("samejob",i) for i in range(expected)])
            self.assertFalse(state["workerActive"])

    def test_local_nature_mixer_and_verified_install(self):
        import hashlib,json,tempfile
        from pathlib import Path
        from unittest.mock import patch
        import local_studio as studio
        from request import normalize,command
        layers={"rain":-3,"ocean":0}
        self.assertEqual(studio.validate_nature_layers(layers),layers)
        self.assertEqual(studio.validate_nature_layers({}),{})
        for invalid in ({"rain":7},{"ocean":float("nan")},{"thunder":0},{"rain":True},["rain"]):
            with self.assertRaises(ValueError):studio.validate_nature_layers(invalid)
        request=dict(engine="trained",preset="deep_sleep",bpm=60,instruments=["steinway_b"],nature="none",nature_layers=layers,seconds=300,format="m4a",aac_mode="balanced",mastering="sleep",variations=1,job="naturetest")
        with self.assertRaises(ValueError):normalize(request)
        result=normalize(request,allow_trained_nature=True)
        self.assertEqual(result["nature_layers"],layers)
        self.assertEqual(result["instruments"],["steinway_b"])
        args=command(result,70)
        self.assertEqual(json.loads(args[args.index("--nature-layers")+1]),layers)
        self.assertEqual(normalize(dict(request,nature_layers={}))["nature_layers"],{})
        with tempfile.TemporaryDirectory() as temp:
            repo=Path(temp)/"repo"
            root=Path(temp)/"production"
            (repo/"catalog").mkdir(parents=True)
            (repo/"audio").mkdir()
            content=b"fixture recording bytes"
            identity=hashlib.sha256(content).hexdigest()
            row=dict(id=identity,instrument="rain",path="audio/"+identity+".wav",rights_verified=True,technical_verified=True,license="CC0-1.0",source="https://example.org/fixture")
            (repo/"catalog"/"index.json").write_text(json.dumps([row]))
            asset=repo/row["path"]
            asset.write_bytes(content)
            with patch.object(studio,"NATURE_RECORDINGS",{"rain":identity}):
                self.assertEqual(studio.install_nature_layers({},repo,root),{})
                self.assertEqual(studio.install_nature_layers({"rain":-3},repo,root),{"rain":identity})
                dest=root/"nature"/"rain"/(identity+".wav")
                self.assertEqual(dest.read_bytes(),content)
                self.assertTrue(json.loads((root/"licenses"/(identity+".json")).read_text())["commercial_use"])
                self.assertEqual(studio.install_nature_layers({"rain":0},repo,root),{"rain":identity})
                dest.write_bytes(b"bad")
                asset.write_bytes(b"bad")
                with self.assertRaises(RuntimeError):studio.install_nature_layers({"rain":0},repo,root)
        self.assertIn("Nature sounds",studio.HTML)
        self.assertIn("nature_layers:natureLayers()",studio.HTML)

    def test_fresh_job_never_overwrites_previous_composition(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import local_studio as studio
        with tempfile.TemporaryDirectory() as temp, patch.object(studio,"ROOT",Path(temp)), patch.object(studio,"STATE",{"state":"RUNNING"}):
            old=studio.reserve_fresh_job("previous")
            (old/"chatgpt_score.mid").write_bytes(b"old score")
            with self.assertRaises(FileExistsError):studio.reserve_fresh_job("previous")
            fresh=studio.reserve_fresh_job("new")
            self.assertEqual(list(fresh.iterdir()),[])
            studio.run_job({"job":"previous","subscription_composer":True})
            self.assertEqual(studio.STATE["state"],"FAILED")
            self.assertIn("new unused job directory",studio.STATE["error"])
            self.assertEqual((old/"chatgpt_score.mid").read_bytes(),b"old score")
            (Path(temp)/"logs").mkdir()
            studio.STATE["state"]="RUNNING"
            with patch.object(studio,"install_nature_layers",side_effect=RuntimeError("recovery reached renderer setup")):
                studio.run_job({"job":"previous","subscription_composer":True},resume=1)
            self.assertIn("recovery reached renderer setup",studio.STATE["error"])
            self.assertEqual((old/"chatgpt_score.mid").read_bytes(),b"old score")
            self.assertIn("RECOVER SAME COMPOSITION",(Path(temp)/"logs"/"previous.log").read_text())
            self.assertIn("Resume / Retry same generation",studio.HTML)

    def test_calm_opening_peak_note_repair(self):
        import ast,math
        from pathlib import Path
        from subscription_composer import shape_opening_touch
        notes=[NS(pitch=64,start=.4,end=2.,velocity=28),
               NS(pitch=67,start=2.,end=4.,velocity=55),
               NS(pitch=71,start=4.,end=6.,velocity=55),
               NS(pitch=42,start=2.,end=5.,velocity=55)]
        shape_opening_touch(notes,300)
        self.assertEqual(notes[0].velocity,28)
        self.assertLessEqual(notes[1].velocity,33)
        self.assertLessEqual(notes[2].velocity,32)
        self.assertLessEqual(notes[3].velocity,30)
        source=Path(__file__).with_name("produce.py")
        tree=ast.parse(source.read_text())
        names={"opening_peak_events","opening_peak_filter"}
        definitions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names]
        self.assertEqual(len(definitions),2)
        scope={"math":math}
        exec(compile(ast.Module(body=definitions,type_ignores=[]),str(source),"exec"),scope)
        detect=scope["opening_peak_events"]
        self.assertEqual(detect([-21.]*60),[])
        levels=[-21.]*60
        levels[8]=-5.
        levels[38]=-9.
        self.assertEqual([e["seconds"] for e in detect(levels)],[8,38])
        self.assertGreater(detect(levels)[0]["attenuation_db"],5.)
        self.assertEqual(detect([-80.,-80.,-21.,-80.]),[])
        self.assertEqual(scope["opening_peak_filter"]({}),"")
        self.assertIn("eval=frame",scope["opening_peak_filter"]({8:4.}))

    def test_gentle_opening_touch_and_pacing(self):
        from subscription_composer import shape_opening_touch,opening_score_review
        notes=[NS(pitch=64,start=.4,end=3.,velocity=48),
               NS(pitch=43,start=2.,end=5.,velocity=45),
               NS(pitch=67,start=3.,end=6.,velocity=30),
               NS(pitch=65,start=30.,end=34.,velocity=55),
               NS(pitch=64,start=61.,end=64.,velocity=48)]
        original=[(n.pitch,n.start,n.end) for n in notes]
        self.assertEqual(shape_opening_touch(notes,300),3)
        self.assertLessEqual(notes[0].velocity,34)
        self.assertLessEqual(notes[1].velocity,31)
        self.assertEqual(notes[2].velocity,30)
        self.assertGreater(notes[3].velocity,notes[0].velocity)
        self.assertEqual(notes[4].velocity,48)
        self.assertEqual([(n.pitch,n.start,n.end) for n in notes],original)
        review=opening_score_review(notes,300)
        self.assertEqual(review["seconds"],60)
        self.assertEqual(review["first_melody_seconds"],.4)
        self.assertAlmostEqual(review["onset_groups_per_second"],4/60)
        self.assertAlmostEqual(review["upper_onsets_per_second"],3/60)

    def test_encoded_true_peak_recovery(self):
        import ast,math
        from pathlib import Path
        # The production controller executes a job at import; load only its
        # pure filter-building and peak-feedback helpers.
        source=Path(__file__).with_name("produce.py")
        tree=ast.parse(source.read_text())
        names={"encoded_peak_padding","master_filter_tail"}
        definitions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names]
        self.assertEqual(len(definitions),2)
        scope={"math":math}
        exec(compile(ast.Module(body=definitions,type_ignores=[]),str(source),"exec"),scope)
        pad=scope["encoded_peak_padding"]
        filters=scope["master_filter_tail"]
        self.assertAlmostEqual(pad(0,-.7,-1.2),1.)
        self.assertAlmostEqual(pad(1.,-1.1,-1.2),1.6)
        self.assertEqual(pad(1.,-1.3,-1.2),1.)
        self.assertEqual(pad(0,-1.2,-1.2),0.)
        self.assertTrue(filters(8.,-1.5,1.).endswith("aresample=48000,volume=-1.000000dB"))
        self.assertIn("level=false",filters(8.,-1.5,1.))
        with self.assertRaises(ValueError):pad(0,float("nan"),-1.2)

    def test_master_planning_timeout_retries_and_saves(self):
        import io,json,tempfile
        from pathlib import Path
        from unittest.mock import Mock,patch
        import local_studio as studio
        self.assertGreater(studio.master_planning_timeout(1,12),studio.master_planning_timeout(1,1))
        self.assertGreater(studio.master_planning_timeout(2,1),studio.master_planning_timeout(1,1))
        self.assertLessEqual(studio.master_planning_timeout(2,12),900)
        plan={key:"Test musical direction" for key in studio.MASTER_PLAN_FIELDS}
        plan["passages"]=[dict({key:"Test passage direction" for key in studio.PASSAGE_FIELDS},start=0,end=300)]
        slow=Mock(pid=1001)
        slow.poll.return_value=None
        ready=Mock(pid=1002,returncode=0)
        ready.poll.return_value=0
        calls=[]
        def fake_popen(cmd,cwd,**kwargs):
            calls.append(cmd)
            if len(calls)==1:return slow
            (Path(cwd)/"score.json").write_text(json.dumps(plan))
            return ready
        with tempfile.TemporaryDirectory() as temp:
            target=Path(temp)/"chatgpt_score.mid"
            log=io.StringIO()
            with patch.object(studio,"STATE",{"state":"RUNNING"}), \
                 patch("subscription_composer.codex_command",side_effect=lambda *a,**k:(["codex","exec","placeholder"],{})), \
                 patch.object(studio.subprocess,"Popen",side_effect=fake_popen), \
                 patch.object(studio.time,"monotonic",side_effect=[0,10000,0]), \
                 patch.object(studio.os,"killpg") as kill:
                actual=studio.prepare_master_plan(target,{"job":"test","seconds":300,"bpm":60},"soft piano", [300],[],log)
                self.assertEqual(actual,plan)
                self.assertEqual(len(calls),2)
                self.assertIn('model_reasoning_effort="low"',calls[0])
                kill.assert_called_once()
                self.assertIn("timed out (1/2)",log.getvalue())
                self.assertIn("Master plan accepted",log.getvalue())
                self.assertEqual(json.loads((target.parent/"master_plan.json").read_text()),plan)
                self.assertEqual(studio.prepare_master_plan(target,{"job":"test","seconds":300,"bpm":60},"soft piano",[300],[],log),plan)
                self.assertEqual(len(calls),2)

    def test_subscription_motif_policy(self):
        from subscription_composer import mechanical_motif_repeats
        def line(pitches,spacing=1.0):
            return [NS(pitch=p,start=i*spacing,end=i*spacing+.8,velocity=40) for i,p in enumerate(pitches)]
        theme=[69,66,64,62]
        # Two natural returns of a short motif are not a mechanical loop.
        self.assertEqual(mechanical_motif_repeats(line(theme+[65,67,70,68,63]+theme)),[])
        # Three nearby nonoverlapping repetitions remain invalid.
        self.assertTrue(mechanical_motif_repeats(line(theme+[65,67]+theme+[68,70]+theme)))
        long=[60,62,65,67,64,61,63,66]
        self.assertTrue(mechanical_motif_repeats(line(long+[68,70]+long)))
        # A distant theme return should not force pitch surgery.
        self.assertEqual(mechanical_motif_repeats(line(long+long,spacing=7)),[])
        # Changed attack spacing can make a longer return musically distinct.
        varied=line(long+[68,70]+long)
        for i,n in enumerate(varied[10:]):
            n.start=10+i*1.6
            n.end=n.start+.8
        self.assertEqual(mechanical_motif_repeats(varied),[])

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
                    conn.request("POST","/resume",body="{}",headers={"X-Auraluna-Token":s.TOKEN,"Origin":f"http://127.0.0.1:{port}"})
                    response=conn.getresponse()
                    self.assertEqual(response.status,409)
                    self.assertIn("No stopped production",json.loads(response.read())["error"])
                    conn.request("POST","/stop",body="{}",headers={"X-Auraluna-Token":s.TOKEN,"Origin":"https://example.com"})
                    response=conn.getresponse()
                    self.assertEqual(response.status,403)
                    response.read()
                    conn.close()
            finally:
                server.shutdown()
                worker.join(timeout=5)

if __name__=="__main__":unittest.main()

