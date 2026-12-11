import assert from "node:assert/strict";
import {validateCheckpoint,performSoftPiano} from "../src/soft-piano-local.mjs";
const matrix=(n,m)=>Array.from({length:n},()=>Array(m).fill(0));
// Synthetic fixture is solely for software testing; it is not a trained model or music asset.
const fixture={model:{architecture:"9-10-4 tanh MLP",w1:matrix(10,9),b1:Array(10).fill(0),w2:matrix(4,10),b2:Array(4).fill(0),baseline:[.25,0,0,0],scales:[1,1,1,1]},report:{license:"CC-BY-4.0",trained_test_mae:[.1,.2],baseline_test_mae:[.2,.3]}};
const score=[{pitch:60,start:1,end:3,velocity:40},{pitch:60,start:2.5,end:4,velocity:40},{pitch:64,start:4,end:6,velocity:40}];
const opts={bpm:42,seconds:60};
assert.equal(validateCheckpoint(fixture),fixture.model);
const result=performSoftPiano(fixture,score,opts);
assert.deepEqual(result.map(n=>n.pitch),score.map(n=>n.pitch));
assert.deepEqual(result.map(n=>n.start),score.map(n=>n.start));
assert.equal(result[0].end,2.5);
assert.equal(result[0].velocity,36);
assert.equal(score[0].end,3);
assert.throws(()=>performSoftPiano(fixture,score,{...opts,seconds:61}),/60 seconds/);
assert.throws(()=>performSoftPiano(fixture,[...score,{...score[0]}],opts),/Duplicate/);
assert.throws(()=>validateCheckpoint({...fixture,report:{...fixture.report,trained_test_mae:[1,1]}}),/baseline/);
console.log("Browser pianist inference software tests passed");
