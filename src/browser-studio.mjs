import {importPiano,renderPiano} from "./browser-piano-render.mjs";
const $=id=>document.getElementById(id);let url;
$("generate").onclick=async()=>{
 $("generate").disabled=true;$("result").hidden=true;
 if(url){URL.revokeObjectURL(url);url=null;$("audio").removeAttribute("src");}
 try{
  const c=$("checkpoint").files[0],s=$("score").files[0];if(!c||!s||!$("bank").files.length)throw Error("Select checkpoint, acoustic folder and piano score.");
  $("status").textContent="Validating private files";
  const checkpoint=JSON.parse(await c.text()),score=JSON.parse(await s.text()),rows=await importPiano($("bank").files);
  const result=await renderPiano(checkpoint,score.notes,{bpm:score.bpm,seconds:score.seconds},rows,msg=>$("status").textContent=msg);
  url=URL.createObjectURL(result.blob);$("audio").src=url;$("download").href=url;$("report").textContent=JSON.stringify(result.report,null,2);$("result").hidden=false;$("status").textContent="Local render completed. Listening review required.";
 }catch(e){$("status").textContent=e.message;}finally{$("generate").disabled=false;}
};
