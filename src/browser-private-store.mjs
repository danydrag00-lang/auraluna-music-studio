// Private assets remain in origin-scoped IndexedDB. No network upload.
const DB="auraluna-browser-private-v1",STORE="assets";
function open(){
 return new Promise((resolve,reject)=>{
  if(!globalThis.indexedDB){reject(Error("Private local storage unavailable"));return;}
  const req=indexedDB.open(DB,1);
  req.onupgradeneeded=()=>req.result.createObjectStore(STORE);
  req.onsuccess=()=>resolve(req.result);
  req.onerror=()=>reject(req.error);
  req.onblocked=()=>reject(Error("Close other Browser Studio tabs and retry"));
 });
}
async function transaction(mode,fn){
 const db=await open();
 try{return await new Promise((resolve,reject)=>{
  const tx=db.transaction(STORE,mode),req=fn(tx.objectStore(STORE));
  tx.oncomplete=()=>resolve(req.result);
  tx.onabort=tx.onerror=()=>reject(tx.error||req.error||Error("Local storage transaction failed"));
 });}finally{db.close();}
}
export const restoreAssets=()=>transaction("readonly",s=>s.get("piano"));
export const saveAssets=value=>transaction("readwrite",s=>s.put(value,"piano"));
export const clearAssets=()=>transaction("readwrite",s=>s.delete("piano"));
