// Local inference only. No checkpoint is bundled or transmitted.
const clip=(v,a,b)=>Math.max(a,Math.min(b,v));
const dot=(a,b)=>a.reduce((s,v,i)=>s+v*b[i],0);
const vec=(v,n)=>Array.isArray(v)&&v.length===n&&v.every(Number.isFinite);
export function validateCheckpoint(c){
 const m=c?.model,r=c?.report;
 if(m?.architecture!=="9-10-4 tanh MLP"||r?.license!=="CC-BY-4.0")throw Error("Unsupported checkpoint");
 if(![0,1].every(i=>Number.isFinite(r.trained_test_mae?.[i])&&Number.isFinite(r.baseline_test_mae?.[i])&&r.trained_test_mae[i]<r.baseline_test_mae[i]))throw Error("Checkpoint failed baseline");
 if(!Array.isArray(m.w1)||m.w1.length!==10||!m.w1.every(v=>vec(v,9))||!Array.isArray(m.w2)||m.w2.length!==4||!m.w2.every(v=>vec(v,10))||!vec(m.b1,10)||!vec(m.b2,4)||!vec(m.baseline,4)||!vec(m.scales,4))throw Error("Invalid model tensors");
 return m;
}
export function performSoftPiano(checkpoint,score,{bpm,seconds}){
 const m=validateCheckpoint(checkpoint);
 if(!Number.isFinite(bpm)||bpm<=0||!Number.isFinite(seconds)||seconds<=0||seconds>60)throw Error("Experimental preview limited to 60 seconds");
 if(!Array.isArray(score)||!score.length||score.length>10000)throw Error("Invalid score");
 const notes=score.map(n=>({...n})).sort((a,b)=>a.start-b.start||a.pitch-b.pitch);
 const beat=60/bpm,groups=[];
 for(const n of notes){
  if(!Number.isInteger(n.pitch)||n.pitch<21||n.pitch>108||![n.start,n.end,n.velocity].every(Number.isFinite)||n.start<0||n.end<=n.start||n.end>seconds||n.velocity<1||n.velocity>127)throw Error("Invalid piano note");
  if(!groups.length||n.start-groups.at(-1)[0].start>.04)groups.push([]);
  groups.at(-1).push(n);
 }
 const tops=groups.map(g=>Math.max(...g.map(n=>n.pitch)));
 const onset=g=>Math.round(g[0].start/beat*16)/16;
 groups.forEach((g,i)=>{
  const o=onset(g),gap=i?Math.max(0,o-onset(groups[i-1])):0,top=tops[i],prev=tops[Math.max(0,i-1)],next=tops[Math.min(tops.length-1,i+1)];
  for(const n of g){
   const dur=n.end-n.start,x=[(n.pitch-60)/24,clip(Math.log(Math.max(.01,dur/beat)),-3,3),Math.log1p(gap),g.length/8,(n.pitch-top)/24,Math.sin(2*Math.PI*o),Math.cos(2*Math.PI*o),(top-prev)/24,(next-top)/24];
   const h=m.w1.map((w,j)=>Math.tanh(dot(w,x)+m.b1[j]));
   const y=m.w2.map((w,j)=>(dot(w,h)+m.b2[j])*m.scales[j]+m.baseline[j]);
   if(!y.every(Number.isFinite))throw Error("Nonfinite model output");
   n.velocity=clip(Math.round(.5*n.velocity+.5*127*y[0]),18,55);
   n.end=Math.min(seconds,n.start+dur*clip(.5+.5*Math.exp(clip(y[1],-2,2)),.65,1.25));
  }
 });
 const last=new Map();
 for(const n of notes){const p=last.get(n.pitch);if(p){if(n.start<=p.start+.005)throw Error("Duplicate key onset");p.end=Math.min(p.end,n.start);}last.set(n.pitch,n);}
 return notes;
}
