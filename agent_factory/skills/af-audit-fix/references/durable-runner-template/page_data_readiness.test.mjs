import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {test} from 'node:test';
const {trackPageData}=await import(process.env.PAGE_DATA_MODULE ?? './page_data_readiness.mjs');
const origin='http://example.test';
class Page extends EventEmitter {
 constructor(){super();this.frame={};this.current=origin+'/old';}
 mainFrame(){return this.frame;}
 url(){return this.current;}
 commit(url){this.current=new URL(url,origin).href;this.emit('domcontentloaded');}
}
const fixture=()=>{const page=new Page();return {page,tracker:trackPageData(page,origin)};};
const req=(page,path,type='fetch',navigation=false,frame=page.mainFrame())=>({url:()=>new URL(path,origin).href,resourceType:()=>type,isNavigationRequest:()=>navigation,frame:()=>frame});
const request=(page,r)=>page.emit('request',r);
const response=(page,r,type)=>page.emit('response',{request:()=>r,headers:()=>({'content-type':type})});
test('slow JSON and headers retain current data lifetime without age expiry',(t)=>{
 let now=0;t.mock.method(Date,'now',()=>now);
 const {page,tracker}=fixture(),r=req(page,'/data');request(page,r);response(page,r,'application/json');now=8500;
 assert.equal(tracker.count(),1);page.emit('requestfinished',r);assert.equal(tracker.count(),0);
});
test('only explicit event-stream response ceases blocking at headers',()=>{
 const {page,tracker}=fixture(),stream=req(page,'/stream'),json=req(page,'/data');request(page,stream);request(page,json);
 response(page,stream,'text/event-stream; charset=utf-8');assert.equal(tracker.count(),1);
 response(page,json,'application/json');assert.equal(tracker.count(),1);page.emit('requestfinished',json);assert.equal(tracker.count(),0);
});
test('parallel and failed requests settle independently',()=>{
 const {page,tracker}=fixture(),a=req(page,'/a'),b=req(page,'/b');request(page,a);request(page,b);page.emit('requestfailed',a);
 assert.equal(tracker.count(),1);page.emit('requestfinished',b);page.emit('requestfinished',b);assert.equal(tracker.count(),0);
});
test('code styles document xhr block; foreign media and native streams do not',()=>{
 const {page,tracker}=fixture();for(const type of ['script','stylesheet','document','xhr']){const r=req(page,'/resource',type);request(page,r);assert.equal(tracker.count(),1);page.emit('requestfinished',r);}
 for(const r of [req(page,'http://other.test/data'),req(page,'/media','media'),req(page,'/events','eventsource'),req(page,'/image','image')])request(page,r);assert.equal(tracker.count(),0);
});
test('real main document commit expires only older request lifetimes',()=>{
 const {page,tracker}=fixture();const old=req(page,'/old-script','script'),oldJson=req(page,'/old-json'),doc=req(page,'/new','document',true),script=req(page,'/new-script','script'),json=req(page,'/new-json');
 for(const r of [old,oldJson,doc,script,json])request(page,r);page.commit('/new');
 assert.equal(tracker.count(),3,'only incoming document and new resources remain');
 page.emit('requestfinished',doc);page.emit('requestfinished',script);response(page,json,'application/json');assert.equal(tracker.count(),1);page.emit('requestfinished',json);assert.equal(tracker.count(),0);
});
test('aborted navigation never expires current document JSON',()=>{
 const {page,tracker}=fixture(),json=req(page,'/current-json'),doc=req(page,'/aborted','document',true);request(page,json);request(page,doc);page.emit('requestfailed',doc);
 page.emit('framenavigated',page.mainFrame());assert.equal(tracker.count(),1);page.commit('/aborted');assert.equal(tracker.count(),1);
});
test('SPA URL change cannot expire current data',()=>{
 const {page,tracker}=fixture(),json=req(page,'/current-json');request(page,json);page.current=origin+'/spa';page.emit('framenavigated',page.mainFrame());assert.equal(tracker.count(),1);
});
test('subframe document and lifecycle cannot expire main data',()=>{
 const {page,tracker}=fixture(),json=req(page,'/current-json'),frame={},doc=req(page,'/embedded','document',true,frame);request(page,json);request(page,doc);page.emit('framenavigated',frame);
 assert.equal(tracker.count(),2);page.emit('requestfinished',doc);assert.equal(tracker.count(),1);
});
test('same URL full reload authenticates after document request already finishes',()=>{
 const {page,tracker}=fixture(),first=req(page,'/same','document',true);request(page,first);page.emit('requestfinished',first);page.commit('/same');
 const old=req(page,'/abandoned-script','script'),reload=req(page,'/same','document',true),json=req(page,'/current-json');for(const r of [old,reload,json])request(page,r);
 page.emit('requestfinished',reload);page.commit('/same');assert.equal(tracker.count(),1);page.emit('requestfinished',json);assert.equal(tracker.count(),0);
});
