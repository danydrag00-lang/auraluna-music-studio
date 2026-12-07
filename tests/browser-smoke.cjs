const {chromium}=require('playwright');
const http=require('node:http'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
// Exercise the canonical cloud studio without spending Kaggle quota or using real secrets.
function fixtureWav(seconds=60,channels=1){
 const rate=8000,n=rate*seconds,b=Buffer.alloc(44+n*2*channels);
 b.write('RIFF',0);b.writeUInt32LE(b.length-8,4);b.write('WAVEfmt ',8);b.writeUInt32LE(16,16);b.writeUInt16LE(1,20);b.writeUInt16LE(channels,22);b.writeUInt32LE(rate,24);b.writeUInt32LE(rate*2*channels,28);b.writeUInt16LE(2*channels,32);b.writeUInt16LE(16,34);b.write('data',36);b.writeUInt32LE(n*2*channels,40);
 for(let i=0;i<n;i++)for(let c=0;c<channels;c++)b.writeInt16LE(Math.round(3000*Math.sin(2*Math.PI*220*i/rate)),44+2*(i*channels+c));
 return b;
}
(async()=>{
 const root=process.cwd();
 const server=http.createServer((req,res)=>{
  const pathname=decodeURIComponent(new URL(req.url,'http://localhost').pathname);
  const file=path.resolve(root,'.'+(pathname==='/'?'/index.html':pathname));
  if(!file.startsWith(root+path.sep)||!fs.existsSync(file)||!fs.statSync(file).isFile()){res.writeHead(404);res.end();return}
  const types={'.html':'text/html','.mjs':'text/javascript','.css':'text/css','.json':'application/json','.wav':'audio/wav'};
  res.setHeader('Content-Type',types[path.extname(file)]||'application/octet-stream');fs.createReadStream(file).pipe(res)
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 let browser,page,stage='launch';
 try{
  browser=await chromium.launch({headless:true,args:['--autoplay-policy=no-user-gesture-required']});
  page=await browser.newPage();const errors=[],requests=[];
  page.on('console',m=>{if(m.type()==='error')console.error('BROWSER CONSOLE',m.text())});
  page.on('requestfailed',r=>console.error('REQUEST FAILED',r.url(),r.failure()?.errorText));
  page.on('pageerror',e=>{errors.push(e.message);console.error('PAGE ERROR',e.message)});
  let jobStatus='COMPLETE',directStop=false,stopRequests=0;
  const slug='auraluna-'+'a'.repeat(32),wave=fixtureWav();
  const files=[1,2,3].flatMap(v=>['music.wav','completed.json','licences.json'].map(name=>({name:'results/variation_'+v+'_'+name})));
  files.push({name:'results/variation_1_stem_felt_piano.flac'},{name:'results/variation_1_stem_harp.flac'});
  const stereo=fixtureWav(60,2),archived=fixtureWav(120,2);
  const archivedReads=[];
  await page.route('https://auraluna-api.dhanushmanoharan1996.workers.dev/**',async route=>{
   const req=route.request(),u=new URL(req.url());
   const headers={'access-control-allow-origin':'*','access-control-allow-headers':'authorization, content-type','access-control-allow-methods':'GET, POST, OPTIONS'};
   const json=data=>route.fulfill({status:200,headers,contentType:'application/json',body:JSON.stringify(data)});
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(u.pathname==='/health')return json({version:'V29-long-join',configured:true,cpuRouting:true});
   assert.equal(req.headers().authorization,'Bearer smoke-test-only');
   if(u.pathname==='/test-kaggle')return json({ok:true});
   if(u.pathname==='/archive/usage')return json({bytes:5000,limit:9e9,warning:8e9,remaining:9e9-5000});
   if(u.pathname==='/archive/list')return json({entries:[{slug,name:'results/variation_1_music.wav',size:5000,stems:'stem_harp.flac,stem_nature_rain.flac'}]});
   if(u.pathname==='/archive/file'&&u.searchParams.get('kind')==='stem'){
    archivedReads.push(u.searchParams.get('stem'));
    return route.fulfill({status:200,headers,contentType:'audio/wav',body:archived});
   }
   if(u.pathname==='/generate'){requests.push(req.postDataJSON());return json({slug,compute:'CPU',seed:'SmokeSeed',seedVariation:1,composition:'thematic',aacMode:'premium',tuning:'standard'});}
   if(u.pathname==='/stop'){assert.equal(req.method(),'POST');assert.equal(u.searchParams.get('slug'),slug);stopRequests++;return json({requested:true})}
   if(u.pathname==='/status')return json({status:jobStatus,directStop,stopRequested:stopRequests>0});
   if(u.pathname==='/outputs')return json({files});
   if(u.pathname==='/file'&&u.searchParams.get('file')?.endsWith('.flac'))return route.fulfill({status:200,headers,contentType:'audio/wav',body:stereo});
   if(u.pathname==='/file'&&u.searchParams.get('file')?.endsWith('.wav'))return route.fulfill({status:200,headers,contentType:'audio/wav',body:wave});
   return route.fulfill({status:404,headers,body:'Unexpected mocked endpoint: '+u.pathname});
  });
  stage='library recording selection';
  await page.goto('http://127.0.0.1:'+server.address().port+'/library.html');
  const useLinks=page.getByRole('link',{name:'Use in ensemble'});
  await useLinks.first().waitFor();
  assert.equal(await useLinks.count(),10);
  await page.locator('article').filter({hasText:'Small bansuri in E'}).getByRole('link',{name:'Use in ensemble'}).click();
  await page.waitForFunction(()=>document.querySelector('#instrument-mixer select')?.selectedOptions[0]?.textContent==='Small bansuri in E');
  assert.equal(await page.locator('#mode').inputValue(),'manual');
  assert(await page.getByRole('checkbox',{name:'Bansuri',exact:true}).isChecked());
  assert.equal(await page.locator('#mix-section select').count(),5);
  stage='load homepage';await page.goto('http://127.0.0.1:'+server.address().port+'/');
  assert.match(await page.title(),/Auraluna Music Studio/);
  assert.equal(await page.locator('#generate').isDisabled(),true);
  assert.equal(await page.locator('#mode').inputValue(),'prompt');
  assert.equal(await page.locator('#mix-section').isVisible(),false);
  stage='connect mocked backend';await page.locator('#connection-settings > summary').click();await page.fill('#access-key','smoke-test-only');await page.click('#connect');
  await page.waitForFunction(()=>document.querySelector('#cloud-status').textContent.startsWith('Connected'));
  assert.equal(await page.locator('#generate').isDisabled(),true); // mock has no AI capability
  stage='configure studio';await page.click('#manual-mode-tab');
  await page.locator('#generate:enabled').waitFor();
  assert.equal(await page.locator('#mix-section').isVisible(),true);
  await page.selectOption('#preset','peaceful_piano');
  await page.selectOption('#composition-engine','studio');
  await page.selectOption('#composition-style','thematic');
  await page.selectOption('#format','wav');
  await page.fill('#duration','1');
  stage='submit preview';await page.click('#preview');
  await page.waitForFunction(()=>document.querySelectorAll('#players audio').length===3,{},{timeout:30000});
  await page.locator('#generate:enabled').waitFor();
  assert.equal(requests.length,1);
  assert.equal(requests[0].engine,'studio');assert.equal(requests[0].seconds,60);assert.equal(requests[0].variations,3);assert.equal(requests[0].composition,'thematic');
  stage='decode preview';await page.getByRole('button',{name:'Load audio',exact:true}).first().click();
  await page.waitForFunction(()=>{const a=document.querySelector('#players audio');return a&&!a.hidden&&a.readyState>=1});
  const metrics=await page.locator('#players audio').first().evaluate(async a=>{const ctx=new AudioContext();try{const b=await ctx.decodeAudioData(await(await fetch(a.src)).arrayBuffer());let peak=0,sum=0,n=0;for(const x of b.getChannelData(0)){peak=Math.max(peak,Math.abs(x));sum+=x*x;n++;}return {duration:b.duration,peak,rms:Math.sqrt(sum/n)}}finally{await ctx.close()}});
  assert.ok(Math.abs(metrics.duration-60)<.01);assert.ok(metrics.peak>.001&&metrics.peak<.99);assert.ok(metrics.rms>.0001);
  await page.waitForFunction(()=>document.querySelector('#players .v9-waveform input:not(:disabled)'));
  stage='multitrack editor';await page.getByText('Multitrack instrument editor (beta)',{exact:true}).first().click();await page.getByRole('button',{name:'Load instrument tracks'}).first().click();await page.getByText('2 tracks loaded. Preview and exported dry mix use matching peak-based headroom.',{exact:true}).waitFor();await page.getByRole('button',{name:'Play mix',exact:true}).first().click();await page.getByRole('button',{name:'Mute',exact:true}).first().click();assert.equal(await page.getByRole('button',{name:'Mute',exact:true}).first().getAttribute('aria-pressed'),'true');await page.getByRole('button',{name:'Pause',exact:true}).first().click();const [download]=await Promise.all([page.waitForEvent('download'),page.getByRole('button',{name:'Export edited mix · 24-bit WAV',exact:true}).first().click()]);assert.match(download.suggestedFilename(),/edited-mix\.wav$/);await page.getByRole('button',{name:'Restart',exact:true}).first().click();
  stage='archive preview';await page.getByRole('button',{name:'Save audio locally',exact:true}).first().click();
  await page.waitForFunction(()=>document.querySelector('#archive-list').textContent.includes('variation_1_music.wav'));
  stage='reopen two-minute cloud stems';
  await page.locator('#cloud-archive-refresh').evaluate(b=>b.click());
  const cloud=page.locator('#cloud-archive-list');
  await cloud.locator('summary').evaluate(s=>s.click());
  await cloud.getByRole('button',{name:'Load instrument tracks',includeHidden:true}).evaluate(b=>b.click());
  await page.waitForFunction(()=>document.querySelector('#cloud-archive-list [aria-label="nature_rain volume"]'));
  assert.deepEqual(archivedReads,['stem_harp.flac','stem_nature_rain.flac']);
  assert.equal(Number(await cloud.locator('[aria-label="Timeline position"]').getAttribute('max')),120);
  stage='stop active generation';
  jobStatus='QUEUED';
  await page.evaluate(()=>{window.open=url=>{window.openedProduction=url;return null}});
  await page.click('#generate');
  await page.click('#stop-generation');
  assert.equal(await page.evaluate(()=>window.openedProduction),'https://www.kaggle.com/code/dhanushdrag/'+slug);
  assert.equal(await page.locator('#stop-help').isVisible(),true);
  assert.equal(await page.locator('#generate').isDisabled(),true);
  jobStatus='CANCELLED';
  await page.click('#check-status');
  await page.locator('#generate:enabled').waitFor();
  assert.equal(await page.locator('#stop-generation').isDisabled(),true);
  assert.equal(await page.locator('#stop-help').isVisible(),false);
  stage='direct stop';
  directStop=true;jobStatus='QUEUED';
  await page.click('#generate');
  await page.getByText('Waiting for Kaggle compute…',{exact:true}).waitFor();
  await page.click('#stop-generation');
  await page.getByRole('button',{name:'Stopping…'}).waitFor();
  assert.equal(stopRequests,1);
  assert.equal(await page.locator('#generate').isDisabled(),true);
  jobStatus='CANCELLED';
  await page.click('#check-status');
  await page.locator('#generate:enabled').waitFor();
  assert.equal(errors.length,0,errors.join('; '));
  console.log('Cloud studio smoke test passed with mocked API and deterministic WAV fixture',metrics);
 }catch(e){console.error('FAILED STAGE:',stage);if(page){try{console.error('STUDIO STATE:',await page.evaluate(()=>Object.fromEntries(['cloud-status','production-status','generate','preview','archive-list','archive-status'].map(id=>{const x=document.getElementById(id);return [id,x?{text:x.textContent,disabled:x.disabled,hidden:x.hidden}:null]}))))}catch{}}throw e;}finally{await browser?.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
