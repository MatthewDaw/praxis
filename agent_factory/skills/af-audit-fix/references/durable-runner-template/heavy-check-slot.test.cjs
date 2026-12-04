"use strict";
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {spawn} = require('node:child_process');
const {kind} = require('./heavy-check-slot.cjs');
const root=fs.mkdtempSync(path.join(os.tmpdir(),'heavy-check-contract-'));
const control=path.join(root,'control.json'),probe=path.join(root,'probe.jsonl');
const scripts={vitest:path.join(root,'node_modules/vitest/vitest.mjs'),typecheck:path.join(root,'node_modules/typescript/bin/tsc')};
for(const file of Object.values(scripts)){fs.mkdirSync(path.dirname(file),{recursive:true});fs.writeFileSync(file,`import('node:fs').then(({appendFileSync})=>{const add=phase=>appendFileSync(process.env.PROBE,JSON.stringify({label:process.env.LABEL,phase,ts:Date.now()})+'\\n');add('start');setTimeout(()=>add('end'),Number(process.env.DURATION||100));});`);}
const config=fields=>fs.writeFileSync(control,JSON.stringify({enabled:true,slots:1,slot_dir:path.join(root,'slots'),need_mb:1,wait_s:3,sample_ms:10,...fields}));
const rows=()=>fs.existsSync(probe)?fs.readFileSync(probe,'utf8').trim().split('\n').filter(Boolean).map(JSON.parse):[];
function launch(label,which='vitest',extra={}){const child=spawn(process.execPath,[scripts[which]],{env:{...process.env,NODE_OPTIONS:'--require='+path.join(__dirname,'tsc-slot.cjs'),AUDIT_HEAVY_CHECK_CONTROL:control,PROBE:probe,LABEL:label,AUDIT_TSC_NEED_MB:'1',...extra},stdio:['ignore','pipe','pipe']});let err='';child.stderr.on('data',b=>err+=b);const done=new Promise(resolve=>child.on('close',(code,signal)=>resolve({code,signal,err})));return {child,done};}
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
(async()=>{
 assert.equal(kind('/x/node_modules/vitest/vitest.mjs'),'vitest');assert.equal(kind('/x/node_modules/typescript/bin/tsc'),'typecheck');assert.equal(kind('/x/api/main.js'),null);
 config();const a=launch('compiler','typecheck',{DURATION:'150'}),b=launch('unit');const results=await Promise.all([a.done,b.done]);assert.ok(results.every(r=>r.code===0),JSON.stringify(results));const r=rows();assert.equal(r.length,4);assert.equal(r[0].phase,'start');assert.equal(r[1].phase,'end');assert.equal(r[2].phase,'start');assert.ok(r[2].ts>=r[1].ts,'checks overlapped');
 config({need_mb:1e9,wait_s:0.15});fs.writeFileSync(path.join(root,'slots/heavy.lock'),'stale\n');const stale=await launch('stale-inheritance','vitest',{AUDIT_HEAVY_CHECK_OWNER:'stale'}).done;assert.equal(stale.code,75);assert.ok(!rows().some(x=>x.label==='stale-inheritance'));
 config({need_mb:1e9,wait_s:0.15});const denied=await launch('denied').done;assert.equal(denied.code,75,denied.err);assert.ok(!rows().some(x=>x.label==='denied'));
 config({wait_s:0.15});const inheritedFloor=await launch('inherited-floor','vitest',{AUDIT_TSC_NEED_MB:'1000000000'}).done;assert.equal(inheritedFloor.code,75);assert.ok(!rows().some(x=>x.label==='inherited-floor'));
 config();const unavailable=await launch('no-flock','vitest',{PATH:root}).done;assert.equal(unavailable.code,75);assert.ok(!rows().some(x=>x.label==='no-flock'));
 const first=launch('killed','vitest',{DURATION:'10000'});for(let n=0;n<100&&!rows().some(x=>x.label==='killed');n++)await pause(20);assert.ok(rows().some(x=>x.label==='killed'));first.child.kill('SIGKILL');await first.done;const after=await launch('after-kill').done;assert.equal(after.code,0,after.err);
 config({slots:0});const invalid=await launch('invalid').done;assert.equal(invalid.code,75);assert.ok(!rows().some(x=>x.label==='invalid'));
 fs.writeFileSync(control,JSON.stringify({enabled:false}));const disabled=await launch('disabled').done;assert.equal(disabled.code,0);assert.ok(!disabled.err.includes('heavy-check admitted'));
 console.log('heavy-check-slot: PASS classifier, serialized compiler/unit, memory refusal, missing flock, killed-owner release, invalid control, disabled compatibility');
})().catch(error=>{console.error(error);process.exitCode=1;});
