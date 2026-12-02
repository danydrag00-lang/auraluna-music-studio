import test from "node:test";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
const src=await readFile(new URL("../backend/v9/worker.js",import.meta.url));
const {default:worker}=await import("data:text/javascript;base64,"+src.toString("base64"));

test("archive stems atomically, retry and edit without Kaggle",async t=>{
 const slug="auraluna-"+"e".repeat(32),name="results/variation_1_music.wav",meta={slug,name};
 const base="auraluna/v1/"+slug+"/variation_1_wav/",manifest=base+"manifest.json";
 const stems=["stem_flute.flac","stem_nature_rain.flac"];
 const objects=new Map();
 const bucket={
  async put(key,value,opts={}){
   if(opts.onlyIf && objects.has(key))return null;
   const bytes=new Uint8Array(await new Response(value).arrayBuffer());
   const obj={key,size:bytes.length,customMetadata:opts.customMetadata,body:bytes,json:async()=>JSON.parse(new TextDecoder().decode(bytes))};
   objects.set(key,obj);return obj;
  },
  get:async key=>objects.get(key),head:async key=>objects.get(key),
  list:async()=>({objects:[...objects.values()],truncated:false}),
  delete:async keys=>{for(const key of [keys].flat())objects.delete(key)}
 };
 await bucket.put(manifest,JSON.stringify(meta),{customMetadata:meta});
 await bucket.put(base+"completed.json",JSON.stringify({quality:{stems:{available:stems}}}));
 const env={AURALUNA_ARCHIVE:bucket,KAGGLE_USERNAME:"owner",KAGGLE_API_TOKEN:"test",AURALUNA_ACCESS_KEY:"test"};
 const run=(path,method="GET",extra={},body)=>worker.fetch(new Request("https://studio.test/archive/"+path+"?"+new URLSearchParams({slug,file:name,...extra}),{method,headers:{Authorization:"Bearer test"},body}),env);
 globalThis.FixedLengthStream=class extends TransformStream{constructor(){super()}};
 let fail=true,remote=true;
 t.mock.method(globalThis,"fetch",async url=>{
  assert.ok(remote,"reopening an archive must not need Kaggle");
  if(url.includes("ListKernelSessionOutput"))return Response.json({files:stems.map(n=>({fileName:"results/variation_1_"+n,url:"https://storage.googleapis.com/"+n}))});
  if(fail && url.endsWith(stems[1]))return new Response(null,{status:503});
  return new Response("flac",{headers:{"content-length":"4"}});
 });
 try{
  assert.equal((await run("stems","POST")).status,502);
  assert.equal(objects.has(base+stems[0]),false);
  assert.equal(objects.get(manifest).customMetadata.stems,undefined);
  fail=false;
  assert.equal((await run("stems","POST")).status,200);
  remote=false;
  assert.equal((await run("stems","POST")).status,200);
  assert.equal(await (await run("file","GET",{kind:"stem",stem:stems[1]})).text(),"flac");
  assert.equal((await run("delete","POST",{},JSON.stringify({confirm:name}))).status,200);
  assert.equal(objects.has(base+stems[1]),false);
 }finally{delete globalThis.FixedLengthStream}
});
