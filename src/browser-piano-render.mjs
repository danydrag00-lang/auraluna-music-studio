import {performSoftPiano} from "./soft-piano-local.mjs";
const hex=b=>Array.from(new Uint8Array(b),x=>x.toString(16).padStart(2,"0")).join("");
const clip=(v,a,b)=>Math.max(a,Math.min(b,v));
const dynamic=r=>r.dynamic_label.startsWith("mf")?65:r.dynamic_label.startsWith("f")?95:r.dynamic_label.startsWith("p")?35:Math.min(115,25+Number(r.dynamic_label.replace(/^[vl]+/,""))*20);
export async function importPiano(files){
 const paths=Array.from(files), manifests=[];
 for(const f of paths.filter(f=>f.name==="manifest.json")){
  const m=JSON.parse(await f.text());
  if(m.bank==="steinway_b")manifests.push({m,f});
 }
 if(manifests.length!==1)throw Error("Select exactly one extracted Steinway B bank folder");
 const {m,f}=manifests[0];
 if(m.license!=="CC0-1.0"||!Array.isArray(m.samples))throw Error("Invalid bank licence or manifest");
 const prefix=f.webkitRelativePath.slice(0,-f.name.length), byPath=new Map(paths.map(x=>[x.webkitRelativePath,x]));
 return validateBank(m,r=>{const f=byPath.get(prefix+r.path);if(!f)throw Error("Missing recording "+r.path);return f;});
}
export function validateBank(m,resolveFile=()=>null){
 if(m?.bank!=="steinway_b"||m.license!=="CC0-1.0"||!Array.isArray(m.samples))throw Error("Invalid bank manifest");
 const seen=new Set();
 const rows=m.samples.map(r=>{
  if(!/^[a-f0-9]{64}$/.test(r.id)||r.path!==r.id+".wav"||seen.has(r.id)||r.instrument!=="steinway_b"||r.license!=="CC0-1.0"||r.pitch_verified!==true||r.technical_verified!==true||r.articulation!=="NoSus"||!Number.isInteger(r.midi)||r.midi<21||r.midi>108||!Number.isFinite(r.measured_midi)||Math.abs(r.measured_midi-r.midi)>.45||typeof r.dynamic_label!=="string"||!Number.isFinite(dynamic(r)))throw Error("Unverified sample manifest entry");
  seen.add(r.id);const file=resolveFile(r);
  return {...r,file};
 });
 if(new Set(rows.map(r=>r.midi)).size<3)throw Error("Insufficient pitch coverage");
 return rows;
}
export async function renderPiano(checkpoint,score,options,rows,onProgress=()=>{},loadRecording=async r=>r.file){
 const notes=performSoftPiano(checkpoint,score,options);
 const rate=44100,ctx=new OfflineAudioContext(2,Math.ceil(options.seconds*rate),rate),cache=new Map();
 const master=ctx.createGain(),hp=ctx.createBiquadFilter(),shelf=ctx.createBiquadFilter();
 hp.type="highpass";hp.frequency.value=30;hp.Q.value=.707;
 shelf.type="highshelf";shelf.frequency.value=2400;shelf.gain.value=-3;
 master.connect(hp);hp.connect(shelf);shelf.connect(ctx.destination);
 master.gain.setValueAtTime(0,0);master.gain.linearRampToValueAtTime(.45,.3);master.gain.setValueAtTime(.45,options.seconds-.8);master.gain.linearRampToValueAtTime(0,options.seconds);
 let last="";
 for(let i=0;i<notes.length;i++){
  const n=notes[i],pool=rows.filter(r=>Math.abs(r.midi-n.pitch)<=3).sort((a,b)=>Math.abs(a.midi-n.pitch)-Math.abs(b.midi-n.pitch)||Math.abs(dynamic(a)-n.velocity)-Math.abs(dynamic(b)-n.velocity)||Number(a.id===last)-Number(b.id===last));
  const r=pool[0];if(!r)throw Error("No verified recording near MIDI "+n.pitch);last=r.id;
  if(!cache.has(r.id)){
   const file=await loadRecording(r);if(!file)throw Error("Recording unavailable");const bytes=await file.arrayBuffer();
   if(hex(await crypto.subtle.digest("SHA-256",bytes))!==r.id)throw Error("Recording checksum mismatch");
   const b=await ctx.decodeAudioData(bytes);
   if(b.numberOfChannels>2||b.duration<.1)throw Error("Invalid recording");
   let peak=0;for(let c=0;c<b.numberOfChannels;c++)for(const v of b.getChannelData(c)){if(!Number.isFinite(v))throw Error("Invalid PCM");peak=Math.max(peak,Math.abs(v));}
   if(peak<.0001)throw Error("Silent recording");
   cache.set(r.id,{b,peak});
  }
  const {b,peak}=cache.get(r.id),s=ctx.createBufferSource(),g=ctx.createGain();
  s.buffer=b;s.playbackRate.value=2**((n.pitch-r.measured_midi)/12);s.connect(g);g.connect(master);
  const end=Math.min(options.seconds,n.end+.65,n.start+b.duration/s.playbackRate.value);
  if(end<=n.start)continue;
  const level=Math.min(2,.42/peak)*Math.pow(n.velocity/55,1.4),attack=Math.min(.008,(end-n.start)/4),release=Math.min(.65,(end-n.start)/2);
  g.gain.setValueAtTime(0,n.start);g.gain.linearRampToValueAtTime(level,n.start+attack);g.gain.setValueAtTime(level,end-release);g.gain.linearRampToValueAtTime(0,end);s.start(n.start);s.stop(end);
  onProgress("Scheduling verified notes "+(i+1)+"/"+notes.length);
 }
 onProgress("Rendering acoustic piano locally");
 const b=await ctx.startRendering();let peak=0,sum=0;
 for(let c=0;c<2;c++)for(const v of b.getChannelData(c)){if(!Number.isFinite(v))throw Error("Invalid rendered audio");peak=Math.max(peak,Math.abs(v));sum+=v*v;}
 if(peak<.001)throw Error("Silent render");
 const gain=Math.min(1,.85/peak),rms=Math.sqrt(sum/(2*b.length))*gain;
 if(rms<.0001)throw Error("Inaudible render");
 const ab=new ArrayBuffer(44+b.length*4),v=new DataView(ab),str=(p,s)=>{for(let i=0;i<s.length;i++)v.setUint8(p+i,s.charCodeAt(i));};
 str(0,"RIFF");v.setUint32(4,ab.byteLength-8,true);str(8,"WAVE");str(12,"fmt ");v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,2,true);v.setUint32(24,rate,true);v.setUint32(28,rate*4,true);v.setUint16(32,4,true);v.setUint16(34,16,true);str(36,"data");v.setUint32(40,b.length*4,true);
 const left=b.getChannelData(0),right=b.getChannelData(1);
 for(let i=0;i<b.length;i++){v.setInt16(44+i*4,Math.round(clip(left[i]*gain,-1,1)*32767),true);v.setInt16(46+i*4,Math.round(clip(right[i]*gain,-1,1)*32767),true);}
 return {blob:new Blob([ab],{type:"audio/wav"}),report:{seconds:b.duration,notes:notes.length,verifiedRecordings:cache.size,peakDbfs:20*Math.log10(peak*gain),rmsDbfs:20*Math.log10(rms),technicalChecks:"finite PCM, non-silent, sample checksum and peak headroom",artisticApproval:false,composition:"imported score; no learned composition claim"}};
}
