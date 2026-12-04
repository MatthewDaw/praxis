'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
function selection(argv,manifest){
 if(argv[2]!=='test'||argv.includes('--list')||argv.some(x=>/^--(?:workers|grep|grep-invert)(?:=|$)/.test(x)||/^-j|^-g/.test(x)))return null;
 const files=[];
 for(let i=3;i<argv.length;i++){
  const arg=argv[i];if(arg==='--config'){if(argv[++i]!=='e2e/safety-net/playwright.config.ts')return null;continue;}
  if(!/^e2e\/safety-net\/specs\/[a-zA-Z0-9_./-]+\.spec\.ts$/.test(arg)||arg.includes('..')||!Object.hasOwn(manifest,'mvpvu/'+arg))return null;
  files.push(arg);
 }
 return files.length&&new Set(files).size===files.length?files:null;
}
function sha(p){return crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');}
function activate(){
 // Worker subprocesses and browser-free collection retain their original execution policy.
 if(process.argv[2]!=='test'||process.argv.includes('--list'))return;
 const file=process.env.READONLY_WORKER_AUTHORITY,seal=process.env.READONLY_WORKER_AUTHORITY_SHA256;
 if(!file||sha(file)!==seal)throw Error('readonly argv authority seal mismatch');
 const a=JSON.parse(fs.readFileSync(file));if(a.approved_by!=='coordinator'||a.mode!=='future-readonly-argv'||!(Date.now()/1000<a.expires)||sha(__filename)!==a.preload_sha256)throw Error('readonly argv authority invalid');
 if(sha(a.readonly_authority.path)!==a.readonly_authority.sha256)throw Error('readonly manifest changed');const manifest=JSON.parse(fs.readFileSync(a.readonly_authority.path));
 const files=selection(process.argv,manifest.files);if(!files)return;
 const group=fs.readFileSync('/proc/self/cgroup','utf8').trim().split(':').pop();if(!Object.values(a.units).some(unit=>group.endsWith('/'+unit))||process.cwd()!==a.project)throw Error('readonly argv foreign unit/source');
 const available=Math.floor(Number(fs.readFileSync('/proc/meminfo','utf8').match(/^MemAvailable:\s+(\d+)/m)[1])/1024);if(available<a.floor_mb)throw Error('readonly argv memory floor refused');
 for(const f of files)if(sha(path.join(a.project,f))!==manifest.files['mvpvu/'+f])throw Error('readonly selected file changed');
 for(const [f,hash]of Object.entries(manifest.readonly_helpers))if(sha(path.join(a.tree,f))!==hash)throw Error('readonly helper changed');
 process.argv.push('--workers=2');
 const dir=path.join(a.project,'e2e/safety-net/results',process.env.MVPVU_SAFETY_RUN);fs.mkdirSync(dir,{recursive:true});fs.writeFileSync(path.join(dir,'readonly-workers-admission-'+process.pid+'.json'),JSON.stringify({authority:file,authority_sha256:seal,preload_sha256:a.preload_sha256,source_sha:a.sha,unit:group.split('/').pop(),files,workers:2,available_mb:available,floor_mb:a.floor_mb,ts:Date.now()/1000}));
}
module.exports={selection};if(process.env.READONLY_WORKER_AUTHORITY)activate();
