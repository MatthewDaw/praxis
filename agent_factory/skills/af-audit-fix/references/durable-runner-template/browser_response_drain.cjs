'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
function installFetchDrain(){
 const original=globalThis.fetch;
 if(typeof original!=='function')throw new Error('response drain requires fetch');
 globalThis.fetch=async function(...args){
  const response=await Reflect.apply(original,this,args);
  if(!response.ok && /\bapplication\/(?:[a-z0-9.+-]*\+)?json\b/i.test(response.headers.get('content-type')||'')){
   // Consume only a clone, without awaiting it or replacing the caller's Response.
   void response.clone().arrayBuffer().catch(()=>{});
  }
  return response;
 };
}
function sha(p){return crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');}
function activate(){
 const file=process.env.RESPONSE_DRAIN_AUTHORITY,expected=process.env.RESPONSE_DRAIN_AUTHORITY_SHA256;
 if(!file || !expected || sha(file)!==expected)throw new Error('response drain authority seal mismatch');
 const a=JSON.parse(fs.readFileSync(file));
 if(a.approved_by!=='coordinator'||!['native-feedback','native-full'].includes(a.mode)||Date.now()/1000>=a.expires||sha(__filename)!==a.preload_sha256)throw new Error('response drain authority invalid or expired');
 const group=fs.readFileSync('/proc/self/cgroup','utf8').trim().split(':').pop();
 if(!(a.mode==='native-full'?Object.values(a.units):[a.unit]).some(unit=>group.endsWith('/'+unit)))throw new Error('response drain foreign unit');
 for(const entry of a.inputs)if(sha(path.isAbsolute(entry.path)?entry.path:path.join(a.project,entry.path))!==entry.sha256)throw new Error('response drain source input drift');
 if(process.env.MVPVU_SAFETY_RUN){const dir=path.join(a.project,'e2e/safety-net/results',process.env.MVPVU_SAFETY_RUN);fs.mkdirSync(dir,{recursive:true});fs.writeFileSync(path.join(dir,'response-drain-admission-'+process.pid+'.json'),JSON.stringify({authority:file,authority_sha256:expected,preload_sha256:sha(__filename),source_sha:a.sha,unit:group.split('/').pop(),pid:process.pid,ts:Date.now()/1000}));}
 const req=require('node:module').createRequire(path.join(a.project,'package.json'));
 const playwright=req('playwright-core');
 for(const name of ['chromium','firefox','webkit']){
  const type=playwright[name],launch=type.launch;
  type.launch=async function(...args){
   const browser=await Reflect.apply(launch,this,args),newContext=browser.newContext;
   browser.newContext=async function(...opts){const context=await Reflect.apply(newContext,this,opts);await context.addInitScript(installFetchDrain);return context;};
   return browser;
  };
 }
}
module.exports={installFetchDrain};
if(process.env.RESPONSE_DRAIN_AUTHORITY)activate();
