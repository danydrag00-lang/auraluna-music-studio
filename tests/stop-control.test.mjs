import {test} from "node:test";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";

const source=await readFile(new URL("../backend/v9/worker.js",import.meta.url),"utf8");
const {default:worker}=await import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"));

test("only a matching production sees its stop signal and completion wins a late request",async t=>{
 const records=new Map();
 const bucket={
  put:async(key,value)=>records.set(key,value),
  get:async key=>records.has(key)?{json:async()=>JSON.parse(records.get(key))}:null
 };
 const env={KAGGLE_USERNAME:"test",KAGGLE_API_TOKEN:"provider",AURALUNA_ACCESS_KEY:"studio",AURALUNA_ARCHIVE:bucket};
 const run=(route,method="GET",auth="studio",body)=>worker.fetch(new Request("https://studio.test"+route,{
  method,headers:{Authorization:"Bearer "+auth},body:body && JSON.stringify(body)
 }),env);
 let status="RUNNING",files=[],notebook;
 t.mock.method(globalThis,"fetch",async(url,options)=>{
  if(url.endsWith("/SaveKernel")){notebook=JSON.parse(options.body).text;return Response.json({kernelId:1})}
  if(url.endsWith("/GetKernelSessionStatus"))return Response.json({status});
  if(url.endsWith("/ListKernelSessionOutput"))return Response.json({files});
  throw Error("Unexpected provider call");
 });
 const parts=["a","b"].map(c=>"auraluna-"+c.repeat(32));
 const job=await (await run("/join","POST","studio",{parts,format:"mp3"})).json();
 assert.equal(job.directStop,true);
 const query="?slug="+job.slug;
 const {token}=JSON.parse(records.get("auraluna/control/"+job.slug));
 assert.ok(notebook.includes("stop_runner.py") && notebook.includes(token));
 assert.equal((await run("/stop"+query,"POST",token)).status,401);
 assert.equal((await run("/stop-signal"+query,"GET","wrong")).status,401);
 assert.equal((await run("/stop-signal"+query,"GET",token)).status,200);
 for(let i=0;i<2;i++)assert.equal((await run("/stop"+query,"POST")).status,202);
 assert.deepEqual(await (await run("/stop-signal"+query,"GET",token)).json(),{requested:true});
 const readStatus=async()=> (await run("/status"+query)).json();
 assert.equal((await readStatus()).status,"RUNNING");
 status="COMPLETE";assert.equal((await readStatus()).status,"COMPLETE");
 files=[{fileName:"results/stopped.txt"}];assert.equal((await readStatus()).status,"CANCELLED");
 assert.equal((await run("/stop?slug="+parts[0],"POST")).status,409);
});
