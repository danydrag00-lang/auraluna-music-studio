import {importPiano,renderPiano} from "./browser-piano-render.mjs";
import {validateCheckpoint} from "./soft-piano-local.mjs";
import {restoreAssets,saveAssets,clearAssets} from "./browser-private-store.mjs";
const $=id=>document.getElementById(id);let url,saved,busy=false;
const status=msg=>$("status").textContent=msg;
// Reuse the existing remembered-device credential; never request Kaggle secrets.
const API="https://auraluna-api.dhanushmanoharan1996.workers.dev",KEY="auraluna-v9-device-access";
let connectionEpoch=0;
async function autoConnect(){
 const epoch=++connectionEpoch,el=$("browser-connection");
 let key;
 try{key=localStorage.getItem(KEY);}catch{}
 if(!key){el.textContent="No remembered studio connection. Connect once in Main Studio with Remember this device enabled.";return;}
 el.textContent="Connecting automatically…";
 try{
  const response=await fetch(API+"/test-kaggle",{headers:{Authorization:"Bearer "+key},cache:"no-store",signal:AbortSignal.timeout(15000)});
  if(epoch!==connectionEpoch)return;
  if(response.status===401)throw Error("Saved studio access expired; reconnect in Main Studio.");
  if(!response.ok)throw Error("Backend connection unavailable ("+response.status+")");
  const data=await response.json();if(data.connected!==true)throw Error("Kaggle connection not confirmed");
  el.textContent="Connected automatically · Private Kaggle access verified · No notebook launched";
 }catch(e){if(epoch===connectionEpoch)el.textContent=e.message;}
}
void autoConnect();
window.addEventListener("storage",e=>{if(e.key===KEY||e.key===null)void autoConnect();});
window.addEventListener("pageshow",e=>{if(e.persisted)void autoConnect();});
$("retry-connection").onclick=()=>void autoConnect();

function showAssets(){
 $("asset-state").textContent=saved?.checkpoint&&saved?.rows?.length?"Private checkpoint and "+saved.rows.length+" recording entries restored. "+(saved.score?"Saved score available.":"Score required."):"Initial private asset installation required.";
 $("clear-assets").disabled=busy||!saved;
}
$("generate").disabled=true;
try{saved=await restoreAssets();status(saved?"Saved assets restored automatically.":"Select private assets for first-time installation.");}catch(e){status("Local cache unavailable: "+e.message);}
showAssets();$("generate").disabled=false;
$("clear-assets").onclick=async()=>{
 if(busy)return;
 try{await clearAssets();saved=null;for(const id of ["checkpoint","bank","score"])$(id).value="";if(url){URL.revokeObjectURL(url);url=null;$("audio").removeAttribute("src");$("download").removeAttribute("href");}$("result").hidden=true;showAssets();status("Private local assets removed.");}catch(e){status(e.message);}
};
$("generate").onclick=async()=>{
 if(busy)return;busy=true;$("generate").disabled=true;$("clear-assets").disabled=true;$("result").hidden=true;
 if(url){URL.revokeObjectURL(url);url=null;$("audio").removeAttribute("src");}
 try{
  const c=$("checkpoint").files[0],s=$("score").files[0],bank=$("bank").files;
  status("Validating private files");
  const checkpoint=c?JSON.parse(await c.text()):saved?.checkpoint,score=s?JSON.parse(await s.text()):saved?.score,rows=bank.length?await importPiano(bank):saved?.rows;
  if(!checkpoint||!rows?.length||!score)throw Error("First-time setup requires a checkpoint, acoustic bank and licensed piano score.");
  validateCheckpoint(checkpoint);
  const result=await renderPiano(checkpoint,score.notes,{bpm:score.bpm,seconds:score.seconds},rows,status);
  saved={checkpoint,score,rows};
  let storageNote="";
  if(c||s||bank.length){try{await saveAssets(saved);for(const id of ["checkpoint","bank","score"])$(id).value="";}catch(e){storageNote=" Private cache could not be saved: "+e.message;}}
  url=URL.createObjectURL(result.blob);$("audio").src=url;$("download").href=url;$("report").textContent=JSON.stringify(result.report,null,2);$("result").hidden=false;status("Local render completed. Listening review required."+storageNote);
 }catch(e){status(e.message);}finally{busy=false;$("generate").disabled=false;showAssets();}
};
