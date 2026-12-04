'use strict';
const assert=require('node:assert/strict');
const {installFetchDrain}=require('./browser_response_drain.cjs');
(async()=>{
 const saved=globalThis.fetch;
 try{
  for(const status of [401,403,500]){
   const response=new Response(JSON.stringify({error:'visible-'+status}),{status,headers:{'content-type':'application/json'}});
   globalThis.fetch=async()=>response;installFetchDrain();
   const actual=await fetch('http://test/error');assert.equal(actual,response);assert.equal(actual.status,status);assert.equal(actual.ok,false);assert.deepEqual(await actual.json(),{error:'visible-'+status});
  }
  let cloned=0;const ok=new Response('{}',{headers:{'content-type':'application/json'}});ok.clone=()=>{cloned++;throw Error('success body must not clone');};globalThis.fetch=async()=>ok;installFetchDrain();assert.equal(await fetch('http://test/ok'),ok);assert.equal(cloned,0);
  const html=new Response('error',{status:500,headers:{'content-type':'text/html'}});html.clone=()=>{throw Error('nonJSON must not clone');};globalThis.fetch=async()=>html;installFetchDrain();assert.equal(await fetch('http://test/html'),html);assert.equal(await html.text(),'error');
  let resolveDrain;const pending=new Promise(resolve=>resolveDrain=resolve);let called=false;const delayed={ok:false,headers:new Headers({'content-type':'application/problem+json'}),clone(){called=true;return{arrayBuffer:()=>pending};}};globalThis.fetch=async()=>delayed;installFetchDrain();assert.equal(await fetch('http://test/delayed'),delayed);assert.equal(called,true);resolveDrain(new ArrayBuffer(0));
  const rejection=Error('network failure');globalThis.fetch=async()=>{throw rejection};installFetchDrain();await assert.rejects(fetch('http://test/failure'),error=>error===rejection);
  const broken={ok:false,headers:new Headers({'content-type':'application/json'}),clone(){return{arrayBuffer:()=>Promise.reject(Error('body failed'))}}};globalThis.fetch=async()=>broken;installFetchDrain();assert.equal(await fetch('http://test/broken'),broken);await new Promise(resolve=>setImmediate(resolve));
  console.log('response-drain: PASS 8 controls (401/403/500 original body/status, success/nonJSON untouched, delayed clone nonblocking, network/body failures retained)');
 }finally{globalThis.fetch=saved;}
})().catch(error=>{console.error(error);process.exitCode=1;});
