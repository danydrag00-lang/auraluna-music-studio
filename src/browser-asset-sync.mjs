// Private asset reads, no notebook submission. Accept raw files or a single-file ZIP.
export async function unpackAsset(buffer,limit){
 const v=new DataView(buffer);
 if(buffer.byteLength>limit)throw Error("Asset exceeds download limit");
 if(buffer.byteLength<4||v.getUint32(0,true)!==0x04034b50)return buffer;
 let e=-1;for(let i=buffer.byteLength-22;i>=Math.max(0,buffer.byteLength-65557);i--)if(v.getUint32(i,true)===0x06054b50&&i+22+v.getUint16(i+20,true)===buffer.byteLength){e=i;break;}
 if(e<0||v.getUint16(e+10,true)!==1||v.getUint16(e+8,true)!==1)throw Error("Expected one archived asset");
 const c=v.getUint32(e+16,true);
 if(c+46>buffer.byteLength||v.getUint32(c,true)!==0x02014b50)throw Error("Invalid ZIP index");
 const method=v.getUint16(c+10,true),size=v.getUint32(c+24,true),compressed=v.getUint32(c+20,true),offset=v.getUint32(c+42,true);
 if(size>limit||offset+30>buffer.byteLength||v.getUint32(offset,true)!==0x04034b50||v.getUint16(c+8,true)&1)throw Error("Invalid ZIP asset");
 const start=offset+30+v.getUint16(offset+26,true)+v.getUint16(offset+28,true);
 if(start+compressed>buffer.byteLength)throw Error("Truncated ZIP asset");
 const bytes=buffer.slice(start,start+compressed);
 if(method===0){if(bytes.byteLength!==size)throw Error("Invalid stored asset");return bytes;}
 if(method!==8)throw Error("Unsupported ZIP compression");
 const reader=new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
 let n=0;const chunks=[];while(true){const {done,value}=await reader.read();if(done)break;n+=value.byteLength;if(n>limit||n>size){await reader.cancel();throw Error("Expanded asset exceeds limit");}chunks.push(value);}
 if(n!==size)throw Error("Truncated expanded asset");
 return new Blob(chunks).arrayBuffer();
}
export async function fetchAsset(kind,id=""){
 const key=localStorage.getItem("auraluna-v9-device-access");
 if(!key)throw Error("Connect once in Main Studio on this trusted device.");
 const url=new URL("https://auraluna-api.dhanushmanoharan1996.workers.dev/browser-assets");
 url.searchParams.set("kind",kind);if(id)url.searchParams.set("id",id);
 const limit=kind==="sample"?33554432:kind==="manifest"?1048576:65536;
 const response=await fetch(url,{headers:{Authorization:"Bearer "+key},cache:"no-store",signal:AbortSignal.timeout(90000)});
 if(!response.ok)throw Error("Private asset "+kind+" unavailable ("+response.status+")");
 const reader=response.body.getReader();let n=0;const chunks=[];
 while(true){const {done,value}=await reader.read();if(done)break;n+=value.byteLength;if(n>limit){await reader.cancel();throw Error("Asset exceeds limit");}chunks.push(value);}
 return unpackAsset(await new Blob(chunks).arrayBuffer(),limit);
}
export async function fetchJson(kind){return JSON.parse(new TextDecoder().decode(await fetchAsset(kind)));}
