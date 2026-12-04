"""Frozen disjoint corrected-full plan; normal native jobs, no verdict overlays.

This module never approves its own plan. The coordinator must seal the exact
plan in shared/corrected-final-shards-authority.json before H.execute selects it.
No division is allowed once either shard has produced a browser report.
"""
from pathlib import Path
import argparse,contextlib,fcntl,hashlib,json,math,os,re,shlex,subprocess,time
import final_repair as R,corrected_final as C,repair_watch as W
LANES=('5','3')
SPEC_ROOT=os.environ.get('FINAL_BROWSER_SPEC_ROOT','e2e/safety-net/specs').rstrip('/')

def file_for(identity):
 f=identity.split('::',1)[0]
 if not f.startswith(SPEC_ROOT+'/'):f=SPEC_ROOT+'/'+f
 R.need('..' not in Path(f).parts and f.endswith('.spec.ts'),'invalid native identity file')
 return f

def partition(expected,files,seconds=None):
 """Whole files are indivisible. Missing timing uses explicit case-count estimate."""
 R.need(expected and files and len(files)==len(set(files)),'empty/duplicate full selection')
 groups={f:[] for f in files};seconds=seconds or {}
 R.need(set(seconds)<=set(files),'timing outside exact full selection')
 for identity,status in expected.items():
  R.need(status in ('passed','skipped') and file_for(identity) in groups,'identity outside full selection')
  groups[file_for(identity)].append(identity)
 R.need(all(groups.values()) and len(files)>=2,'uncollected file or fewer than two indivisible files')
 weights={}
 for f,ids in groups.items():
  measured=seconds.get(f)
  R.need(measured is None or type(measured) in (int,float) and math.isfinite(measured) and measured>0,'invalid measured duration')
  weights[f]=float(measured) if measured is not None else sum(5 if expected[k]=='passed' else .1 for k in ids)
 assigned={n:[] for n in LANES};load={n:0. for n in LANES}
 for f in sorted(files,key=lambda f:(-weights[f],f)):
  lane=min(LANES,key=lambda n:(load[n],LANES.index(n)));assigned[lane].append(f);load[lane]+=weights[f]
 return dict(files=assigned,ids={n:sorted(k for f in assigned[n] for k in groups[f]) for n in LANES},seconds=load,
             forecast=dict(solo_seconds=sum(weights.values()),parallel_seconds=max(load.values()),measured_files=len(seconds),estimated_files=len(files)-len(seconds),method='whole-file longest processing time; missing files estimated at 5s/positive case; excludes warmup and contention'))

def validate_plan(root,spec,plan):
 F,_=R.modules(root);expected=F.census(R.obj(root,spec['list']));files=R.artifact(root,spec['specs'])[1].decode().splitlines()
 R.need(plan.get('schema')==1 and plan.get('source_spec')==W.ref(Path(spec['turn_dir'])/'spec.json'),'plan must seal exact original source spec')
 R.need(all(plan.get(k)==spec.get(k) for k in ['sha','tree','turn_dir','queue_id']),'plan source/owner differs')
 R.need(plan.get('parent_unit')==spec['unit'] and set(plan.get('units',{}))==set(LANES) and plan['units']['5']==spec['unit'],'plan native units differ')
 R.need(plan['units']['3']!=spec['unit'] and re.fullmatch(re.escape(R.configuration(root)['job_prefix'])+r'[a-z0-9-]+\.service',plan['units']['3']),'invalid second native job')
 if spec.get('readonly_parallel_authority'):R.need(plan.get('parallel_policy')==dict(serial_workers=1,readonly_workers=2,readonly_authority=spec['readonly_parallel_authority'],batching='separate complete read-only and serial file groups; native revalidation before each batch'),'parallel policy differs from sealed source authority')
 frozen=partition(expected,files,plan.get('measured_seconds',{}))
 R.need(all(plan.get(k)==frozen[k] for k in ['files','ids','seconds','forecast']),'frozen partition/forecast differs')
 R.need(all(plan['files'][n] for n in LANES),'empty shard forbidden')
 return expected,files

def prepare_plan(root,spec_path,seconds=None):
 root=Path(root).resolve();spec=R.read(spec_path);F,_=R.modules(root)
 td=Path(spec['turn_dir']);R.need(Path(spec_path).resolve()==td/'spec.json','exact owning source spec required')
 # Preparation is read-only apart from the caller's eventual new plan artifact.
 R.need(not Path(spec['out']).exists() and not list(td.glob('shard-*-results.json')) and not (td/'corrected-admission.json').exists(),'cannot split after native browser execution started')
 expected=F.census(R.obj(root,spec['list']));files=R.artifact(root,spec['specs'])[1].decode().splitlines()
 child=spec['unit'].removesuffix('.service')+'-lane3.service'
 p=dict(schema=1,source_spec=W.ref(spec_path),sha=spec['sha'],tree=spec['tree'],turn_dir=str(td),queue_id=spec['queue_id'],parent_unit=spec['unit'],units={'5':spec['unit'],'3':child},measured_seconds=seconds or {},**partition(expected,files,seconds))
 if spec.get('readonly_parallel_authority'):p['parallel_policy']=dict(serial_workers=1,readonly_workers=2,readonly_authority=spec['readonly_parallel_authority'],batching='separate complete read-only and serial file groups; native revalidation before each batch')
 validate_plan(root,spec,p);return p

def authority(root,spec_path=None):
 _,spec=C.authority(root,spec_path);a=R.read(Path(root)/'shared/corrected-final-shards-authority.json')
 R.need(a.get('schema')==1 and a.get('approved') is True and a.get('approved_by')=='coordinator','separate explicit frozen shard authority required')
 p=R.obj(root,a['plan']);validate_plan(root,spec,p);return spec,p,a

def ownership(root,spec,p,*,state,claimed=True):
 C.ownership(root,spec,state=state,require_active=False,allow_completed=True)
 C.retirement(root,spec,R.obj(root,spec['preparation'] if spec.get('prepublication') else spec['transition']),state)
 cfg={str(x['n']):x for x in R.read(Path(root)/'config/run.json')['lanes']}
 for field in ['api','web','pg']:R.need(len({cfg[n][field] for n in LANES})==2,'shards share endpoint/database')
 if claimed:
  registry=R.read(Path(root)/'shared/final-browser-leases.json')
  R.need(all(registry.get(k)==v for k,v in dict(owner='final-gate',sha=spec['sha'],tree=spec['tree'],turn_dir=spec['turn_dir'],parent_unit=spec['unit'],lanes=p['units'],recovery_jobs=[]).items()),'frozen native registry differs')
  reservations=R.read(Path(root)/'shared/lane-reservations.json')['lanes']
  for n in LANES:
   entry=reservations.get(n,{})
   if n=='3' and spec.get('prepublication') and entry.get('corrected_full_successor'):
    import corrected_prepublication as P
    successor=P.successor(root,n,entry);R.need(successor['recovery_unit']==p['units'][n],'native successor unit differs')
   else:R.need(entry.get('recovery_unit')==p['units'][n] and entry.get('item')=='final-gate','exact shard reservation differs')
 return True

def authorization(root,sha,tree,td,*,state=None):
 try:
  F,_=R.modules(root);state=state or F.unit_state;spec,p,a=authority(root)
  R.need((sha,str(Path(tree).resolve()),str(Path(td).resolve()))==(spec['sha'],spec['tree'],spec['turn_dir']),'foreign shard authorization')
  ownership(root,spec,p,state=state);import base_cache as B
  B.candidate_identity(Path(tree),sha);F.check_cheap(Path(tree),Path(td));return True
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):return False

def claim(root,spec_path,state,group):
 spec,p,a=authority(root,spec_path);R.need(group.endswith('/'+spec['unit']),'only exact parent normal job may claim')
 C.claim(root,spec_path,state=state,self_group=group)
 with contextlib.ExitStack() as stack:
  for path in [Path(root)/'debt-campaign/campaign.lock',Path(root)/'shared/hotspots.lock',Path(root)/'shared/final-browser-leases.lock',Path(root)/'shared/final.lock']:
   h=stack.enter_context(path.open('a'));fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB)
  ownership(root,spec,p,state=state,claimed=False);R.need(state(p['units']['3'])=='inactive','second native job already live/unknown')
  rp=Path(root)/'shared/lane-reservations.json';rs=R.read(rp)
  if spec.get('prepublication'):
   import corrected_prepublication as P
   P.lane3_available(root,spec,state);R.need(rs['lanes'].get('3',{}).get('recovery_unit')==R.read(Path(spec['integration_run'])/'manifest.json')['unit'],'lane3 delegation owner drift')
  else:R.need('3' not in rs['lanes'],'retired lane3 must be free before claim')
  # Recovery lease absence is independent of a removed reservation.
  if not spec.get('prepublication'):R.need('3' not in R.read(Path(root)/'shared/recovery-leases.json'),'lane3 recovery lease remains')
  td=Path(spec['turn_dir']);W.immutable(td/'shard-before-reservations.json',rs);W.immutable(td/'shard-before-registry.json',R.read(Path(root)/'shared/final-browser-leases.json'))
  if spec.get('prepublication'):
   successor=dict(schema=1,unit=p['units']['3'],sha=spec['sha'],tree=spec['tree'],turn_dir=spec['turn_dir'],parent_unit=spec['unit'],spec=W.ref(Path(spec['turn_dir'])/'spec.json'),authority=W.ref(Path(root)/'shared/corrected-final-shards-authority.json'),integration_run=spec['integration_run'],source_approval=spec['source_approval'])
   rs['lanes']['3']=dict(rs['lanes']['3'],corrected_full_successor=successor)
  else:rs['lanes']['3']=dict(owner='debt-campaign',item='final-gate',recovery_unit=p['units']['3'],source_sha=spec['sha'])
  W.atomic(rp,rs);W.atomic(Path(root)/'shared/final-browser-leases.json',dict(owner='final-gate',sha=spec['sha'],tree=spec['tree'],turn_dir=spec['turn_dir'],parent_unit=spec['unit'],lanes=p['units'],recovery_jobs=[]))
  ownership(root,spec,p,state=state)
 return spec,p

def warm_barrier(root,spec,p,lane):
 """Both owned stacks finish Docker warmup before either first native batch."""
 root=Path(root);td=Path(spec['turn_dir']);F,_=R.modules(root);end=time.monotonic()+900
 W.immutable(td/('shard-'+lane+'-warmed.json'),dict(sha=spec['sha'],unit=p['units'][lane],lane=lane,source_spec=W.ref(td/'spec.json')))
 while True:
  ready=True
  for n in LANES:
   path=td/('shard-'+n+'-warmed.json')
   if not path.exists():ready=False;continue
   row=R.read(path);R.need(row.get('sha')==spec['sha'] and row.get('unit')==p['units'][n] and row.get('source_spec')==W.ref(td/'spec.json'),'foreign shard warmup receipt')
   F.stack_ready(root,n,Path(spec['tree']),spec['sha'])
  for n,dep in spec.get('warmup_dependencies',{}).items():
   try:F.stack_ready(root,n,Path(dep['tree']),dep['sha'])
   except (OSError,ValueError,subprocess.SubprocessError):ready=False
  if ready:break
  R.need(time.monotonic()<end,'bounded source-bound warmup barrier did not clear');time.sleep(2)
 # Finite read-only ALL-network census; no service is stopped and no browser is
 # retried. A cold dependency must finish before a ten-second quiet admission.
 end=time.monotonic()+180;windows=[]
 while True:
  now=time.time();cmd=['docker','events','--since',str(now-10),'--until',str(now),'--filter','type=network','--format','{{json .}}'];r=subprocess.run(cmd,capture_output=True,text=True,timeout=20);R.need(r.returncode==0,'finite network quiet census unavailable')
  rows=[json.loads(line)for line in r.stdout.splitlines()if line.strip()];windows.append(dict(start=now-10,end=now,command=cmd,events=rows))
  with (td/('shard-'+lane+'-precase-network.jsonl')).open('a')as log:log.write(json.dumps(windows[-1])+'\n')
  if not rows:break
  R.need(time.monotonic()<end,'bounded ten-second network quiet admission did not clear');time.sleep(2)
 W.immutable(td/('shard-'+lane+'-precase-barrier.json'),dict(sha=spec['sha'],source_spec=W.ref(td/'spec.json'),owned_lanes=list(LANES),dependencies=spec.get('warmup_dependencies',{}),quiet_seconds=10,windows=windows))
 return True

def shard(root,spec_path,lane):
 root=Path(root).resolve();F,G=R.modules(root);spec,p,a=authority(root,spec_path);R.need(lane in LANES,'unplanned lane')
 td=Path(spec['turn_dir']);tree=Path(spec['tree']);unit=p['units'][lane];group=Path('/proc/self/cgroup').read_text().strip().split(':')[-1]
 R.need(group.endswith('/'+unit),'only exact registered shard self cgroup may run')
 for _ in range(60):
  if any(R.read(j).get('unit')==unit for j in (td/'jobs').glob('*.json')):break
  time.sleep(1)
 else:raise ValueError('native shard registration absent')
 ownership(root,spec,p,state=F.unit_state);import base_cache as B
 B.candidate_identity(tree,spec['sha']);F.check_cheap(tree,td)
 out=td/('shard-'+lane+'-results.json');R.need(not out.exists() and not Path(str(out)+'.meta.json').exists(),'fresh native shard output required')
 env=dict(os.environ,DEBT_A=str(root),DEBT_ITEM='final-gate',DEBT_TURN_DIR=str(td));fresh=td/('shard-'+lane+'-fresh-list.json')
 cmd='eval "$(bash '+shlex.quote(str(root/'debt-campaign/lane.sh'))+' env '+lane+')"\ncd '+shlex.quote(str(tree/R.configuration(root)['project_dir']))+'\nnode_modules/.bin/playwright test --config '+shlex.quote(R.configuration(root)['playwright_config'])+' --list --reporter=json '+shlex.join(p['files'][lane])
 with fresh.open('x') as o,(td/('shard-'+lane+'-list.stderr')).open('x') as e:r=subprocess.run(['bash','-c',cmd],env=env,stdout=o,stderr=e,timeout=120)
 expected={k:v for k,v in F.census(R.obj(root,spec['list'])).items() if k in p['ids'][lane]}
 R.need(r.returncode==0 and F.census(R.read(fresh))==expected,'fresh shard collection differs from frozen full census')
 end=time.monotonic()+1200
 while C.available_mb()<spec['floor_mb']:R.need(time.monotonic()<end,'unchanged memory admission floor did not clear');time.sleep(10)
 manager=R.configuration(root).get('systemd_manager',[]);subprocess.run(['systemctl','--user',*manager,'set-property','--runtime',unit,'MemoryMax=6G'],check=True)
 cap=subprocess.check_output(['systemctl','--user',*manager,'show',unit,'-p','MemoryMax','--value'],text=True).strip();R.need(cap==str(C.CAP),'native shard cap differs')
 warmed=False
 try:
  warmed=True
  with (td/('shard-'+lane+'-warmup.log')).open('x') as log:subprocess.run(['bash',str(root/'debt-campaign/lane.sh'),'up',lane,str(tree)],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
  F.stack_ready(root,lane,tree,spec['sha']);ownership(root,spec,p,state=F.unit_state);R.need(C.available_mb()>=spec['floor_mb'],'postwarmup memory floor not met');B.candidate_identity(tree,spec['sha']);F.check_cheap(tree,td)
  W.immutable(td/('shard-'+lane+'-admission.json'),dict(sha=spec['sha'],unit=unit,lane=lane,plan=a['plan'],postwarmup_available_mb=C.available_mb(),memory_max_bytes=int(cap),ts=time.time()))
  warm_barrier(root,spec,p,lane)
  B.PLAYWRIGHT_BATCH_FILES=4;args=argparse.Namespace(tree=str(tree),sha=spec['sha'],lane=lane,specs=p['files'][lane],out=str(out),item='final-gate',kind='playwright',workspace='',no_cache=False,lookup_only=False)
  args.preserve_cache=True;args.refresh_cache_per_batch=True;args.expected_file_ids={f:[identity for identity in expected if file_for(identity)==f] for f in p['files'][lane]}
  if spec.get('readonly_parallel_authority'):
   eligible=R.obj(root,spec['readonly_parallel_authority'])['files'];readonly=[f for f in p['files'][lane] if str(Path(R.configuration(root)['project_dir'])/f) in eligible];serial=[f for f in p['files'][lane]if f not in readonly];args.batch_groups=[g for g in [readonly,serial]if g]
  def native(kind,tree,ws,files,lane):
   options={}
   if spec.get('readonly_parallel_authority'):
    import readonly_parallel as P
    if C.available_mb()>=spec['floor_mb'] and P.authorized(root,tree,spec['sha'],[str(Path(R.configuration(root)['project_dir'])/f) for f in files],spec['readonly_parallel_authority']):options=dict(workers=2,readonly_authority=spec['readonly_parallel_authority'],source_sha=spec['sha'])
   return B.run_playwright(tree,files,lane,lambda line:print(line,flush=True),'final-gate',prepare=False,**options)
  rc,summary=B.resolve_candidate(args,lambda line:print(line,flush=True),native)
  R.need(rc==0 and summary.get('complete') is True,'native shard collection incomplete');meta=R.read(str(out)+'.meta.json');R.need(meta.get('sha')==spec['sha'] and meta.get('fingerprint')==B.fingerprint('playwright',tree),'native shard source/fingerprint differs')
  merged=F.union(expected,[(G.load(out),meta)]);R.need(not any(v in G.BAD for v in merged.values()),'actual native shard failures retained');return 0
 finally:
  if warmed:
   r=subprocess.run(['bash',str(root/'debt-campaign/lane.sh'),'down',lane],env=env,capture_output=True,text=True,timeout=120);W.immutable(td/('shard-'+lane+'-cleanup.json'),dict(rc=r.returncode,stdout=r.stdout,stderr=r.stderr));R.need(r.returncode==0,'owned shard cleanup failed')

def collect_reports(root,spec,*,state):
 _,p,a=authority(root,Path(spec['turn_dir'])/'spec.json');F,G=R.modules(root);import base_cache as B
 expected,_=validate_plan(root,spec,p);td=Path(spec['turn_dir']);reports=[];refs=[]
 for lane in LANES:
  unit=p['units'][lane]
  if lane=='3':R.need(state(unit)=='inactive','child shard still live/unknown')
  js=[(j,R.read(j)) for j in (td/'jobs').glob('*.json') if R.read(j).get('unit')==unit];R.need(len(js)==1,'native shard job registration not unique');jp,job=js[0]
  R.need(Path(job['turn_dir']).resolve()==td and (lane=='5' or Path(job['log']).read_text().rstrip().endswith('EXIT=0')),'native shard job terminal exit missing')
  out=td/('shard-'+lane+'-results.json');meta=R.read(str(out)+'.meta.json');report=G.load(out)
  R.need(meta.get('sha')==spec['sha'] and meta.get('fingerprint')==B.fingerprint('playwright',Path(spec['tree'])) and meta.get('complete') is True and not meta.get('errors') and not meta.get('unreported_files'),'native exact source shard incomplete')
  R.need(set(report)==set(p['ids'][lane]),'native shard outside frozen identity assignment');R.need(R.read(td/('shard-'+lane+'-cleanup.json')).get('rc')==0,'shard cleanup missing/failed')
  reports.append((report,meta));refs.append(dict(unit=unit,report=W.ref(out),meta=W.ref(str(out)+'.meta.json'),job=W.ref(jp),log=W.ref(job['log']),script=W.ref(job['script'])))
 merged=F.union(expected,reports);R.need(not any(v in G.BAD for v in merged.values()),'full strict union has actual failures')
 if spec.get('prepublication'):required=R.obj(root,R.obj(root,spec['preparation'])['old_final']['partial_supersession'])['positive_required_test_ids']
 else:required=R.queue(root)[spec['queue_id']]['required_test_ids']
 R.need(all(merged.get(k) in G.PASS for k in required),'required positive not passed')
 return merged,refs

def projected_warmup_memory(spec,available):
 """Reserve both normal cold-stack budgets above the unchanged host floor."""
 floor=spec['floor_mb'];R.need(type(floor)is int and floor>=6500,'invalid host floor')
 required=floor+2200*len(LANES);R.need(available>=required,'two-stack projected host memory floor not met')
 return dict(available_mb=available,host_floor_mb=floor,cold_stack_reserve_mb=2200,stacks=len(LANES),required_mb=required)

def run(root,spec_path):
 root=Path(root).resolve();F,_=R.modules(root);spec,_,_=authority(root,spec_path);end=time.monotonic()+1200
 while C.available_mb()<spec['floor_mb']+2200*len(LANES):R.need(time.monotonic()<end,'bounded two-stack projected memory wait expired');time.sleep(10)
 budget=projected_warmup_memory(spec,C.available_mb());group=Path('/proc/self/cgroup').read_text().strip().split(':')[-1];spec,p=claim(root,spec_path,F.unit_state,group);td=Path(spec['turn_dir']);W.immutable(td/'shard-projected-memory.json',dict(source_spec=W.ref(spec_path),**budget))
 unit=p['units']['3'];step=unit.removeprefix(R.configuration(root)['job_prefix']).removesuffix('.service');script=td/'shard-3.sh'
 script.write_text('#!/usr/bin/env bash\nset -euo pipefail\npython3 '+shlex.quote(str(root/'debt-campaign/corrected_shards.py'))+' --root '+shlex.quote(str(root))+' --spec '+shlex.quote(str(spec_path))+' --lane 3\n')
 env=dict(os.environ,DEBT_A=str(root),DEBT_ITEM='final-gate',DEBT_TURN_DIR=str(td));r=subprocess.run(['bash',str(root/'debt-campaign/job.sh'),step,str(script)],env=env,capture_output=True,text=True,timeout=45);W.immutable(td/'shard-3-launch.json',dict(rc=r.returncode,stdout=r.stdout,stderr=r.stderr));R.need(r.returncode==0,'normal child launch failed; no retry')
 rc=shard(root,spec_path,'5');R.need(rc==0,'parent native shard failed');end=time.monotonic()+10500
 while F.unit_state(unit)!='inactive':R.need(time.monotonic()<end,'child native completion unknown; ownership retained');time.sleep(5)
 merged,refs=collect_reports(root,spec,state=F.unit_state);import base_cache as B
 R.need(not Path(spec['out']).exists(),'new full union output required');B.write_receipt(spec['out'],merged,dict(sha=spec['sha'],fingerprint=B.fingerprint('playwright',Path(spec['tree'])),complete=True,source='mixed',lanes=list(LANES),plan=authority(root)[2]['plan'],cases=len(merged)))
 W.immutable(td/'shard-proof.json',dict(plan=authority(root)[2]['plan'],reports=refs,complete=True,native_union_no_overlay=True));return 0

if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--root',type=Path,required=True);ap.add_argument('--spec',type=Path,required=True);ap.add_argument('--lane',choices=LANES,required=True);a=ap.parse_args();raise SystemExit(shard(a.root,a.spec,a.lane))
