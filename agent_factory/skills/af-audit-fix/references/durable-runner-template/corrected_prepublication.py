"""Frozen two-lane native census admission; never publication or completion authority.

Three real aggregate gates admit browser work on an isolated immutable source.
The original failed full obligation and both area retirement obligations remain.
"""
from pathlib import Path
import contextlib,fcntl,json,os,shlex,subprocess,time
import final_repair as R,repair_watch as W,corrected_final as C

def cheap(root,spec):
 import gate_order as G,base_cache as B
 B.candidate_identity(Path(spec['tree']),spec['sha']);key=G.tree_key(spec['tree'])
 receipts=R.obj(root,spec['cheap_gates']);R.need(set(receipts)=={'typecheck','unit','debt'},'three actual cheap tiers required')
 for tier,ref in receipts.items():
  rows=R.artifact(root,ref)[1].decode().splitlines();rows=[json.loads(x)for x in rows if x.strip()]
  hits=[x for x in rows if x.get('tree')==key and x.get('tier')==tier]
  R.need(hits and all(x.get('rc')==0 and not any(x.get(k)for k in ['pending','skipped','override']) for x in hits),'cheap actual source gate not positive')
 return receipts

def validate(root,spec,*,state):
 root=Path(root).resolve();d=R.obj(root,spec['source_approval']);run=Path(spec['integration_run']);manifest=R.read(run/'manifest.json')
 R.need(d.get('schema')==1 and d.get('approved') is True and d.get('approved_by')=='coordinator' and d.get('sha')==spec['sha'],'explicit frozen source approval required')
 R.need(d.get('lane3_dedicated_to_corrected_full') is True and d.get('no_future_lane3_jobs') is True and d.get('integrator_browser_lane')=='2','exclusive lane3 delegation required')
 R.need(spec.get('prepublication') is True and spec.get('owner_authorized') is True and spec.get('lane')=='5' and spec.get('batch_files')==4 and spec.get('memory_max_bytes')==C.CAP and spec.get('floor_mb',0)>=6500,'bounded prepublication contract differs')
 R.need(spec.get('warmup_dependencies',{})==d.get('warmup_dependencies',{}),'signed warmup dependency differs')
 R.need(Path(spec['tree']).resolve()!=Path(manifest['worktree']).resolve(),'full source must be isolated from integrator edits')
 R.need(R.artifact(root,spec['source_approval'])[0]==run/'corrected-prepublication-source.json','approval from another integration run')
 prep=R.obj(root,spec['preparation']);R.need(prep.get('approved') is True and prep.get('approved_by')=='coordinator' and prep.get('old_sha')!=spec['sha'],'original failed source preparation absent')
 expected,_=R.census(root,prep['old_final'],prep['old_sha'],state,allow_failed=True)
 cheap(root,spec);F,_=R.modules(root);new=F.census(R.obj(root,spec['list']));files=R.artifact(root,spec['specs'])[1].decode().splitlines()
 R.need(set(expected)<=set(new) and all(expected[k]!='passed' or new[k]=='passed' for k in expected),'full source omitted/weakened old identities')
 required=R.obj(root,prep['old_final']['partial_supersession'])['positive_required_test_ids'];R.need(set(required)<=set(new) and all(new[k]=='passed'for k in required),'old typed positive obligation omitted')
 R.need(files and len(files)==len(set(files)) and all((Path(spec['tree'])/R.configuration(root)['project_dir']/f).is_file()for f in files),'invalid frozen file selection')
 R.need(spec['queue_id']==R.configuration(root)['queue_prefix']+spec['sha'],'foreign corrected final queue identity')
 return new,files

def ownership(root,spec,*,state,require_lease=True,require_active=True,allow_completed=False):
 root=Path(root).resolve();expected,files=validate(root,spec,state=state);td=Path(spec['turn_dir']);R.owned_turn(root,td)
 R.need(state(spec['unit']) in (('active',) if require_active else ('active','inactive')),'native parent state unknown')
 R.need(any(R.read(p).get('unit')==spec['unit']for p in (td/'jobs').glob('*.json')),'normal native parent job absent')
 item=R.read(root/'debt-campaign/state.json')['items']['final-gate'];R.need(str(item.get('lane'))=='5' and R.git(root,'rev-parse',item['branch'])==spec['sha'],'frozen driver source differs')
 if require_lease:
  lease=R.read(root/'shared/corrected-final-lease.json');R.need(all(lease.get(k)==spec.get(k)for k in ['sha','tree','turn_dir','unit','lane','queue_id']),'native frozen lease differs')
  q=R.queue(root).get(spec['queue_id'],{});complete=allow_completed and q.get('status')=='done' and q.get('repair_final_proof')==W.ref(td/'native-final-proof.json') and R.read(td/'completed.json').get('complete') is True
  r=R.read(root/'shared/lane-reservations.json')['lanes'].get('5',{});R.need(r.get('recovery_unit')==spec['unit'] and r.get('item')=='final-gate' or complete,'native5 reservation differs')
 return expected,files

def lane3_available(root,spec,state):
 """The area obligation stays leased; only its stopped stack is subleased."""
 root=Path(root);validate(root,spec,state=state);manifest=R.read(Path(spec['integration_run'])/'manifest.json');producer=R.read(root/'shared/recovery-leases.json').get('3',{})
 R.need(producer.get('unit')==manifest['unit'],'integrator no longer owns retained area3 obligation')
 stack=R.obj(root,spec['source_approval']).get('lane3_stack_unit');R.need(isinstance(stack,str) and __import__('re').fullmatch(r'[A-Za-z0-9@_.-]+\.service',stack),'explicit owned lane3 stack unit required')
 R.need(state(producer['producer_unit'])=='inactive' and state(stack)=='inactive','lane3 source producer/stack live or unknown')
 R.need(not (root/'lanes/3/debt-saved').exists(),'lane3 saved active stack ownership remains')
 # Every currently registered integration browser must explicitly select lane2.
 run=Path(spec['integration_run'])
 for jobpath in run.glob('turn-*/jobs/*.json'):
  job=R.read(jobpath)
  if state(job['unit'])!='inactive':
   script=Path(job['script']).read_text();R.need(not __import__('re').search(r'(?:lane\.sh[^\n]*(?:up|env)\s+3|--lane\s+3)',script),'active integrator job may own lane3')
 return True

def successor(root,lane,entry):
 """Validate one retained area's exact full successor without settling the area."""
 import corrected_shards as S
 root=Path(root).resolve();R.need(str(lane)=='3','only explicit lane3 successor allowed');s=entry['corrected_full_successor'];R.need(s.get('schema')==1,'invalid full successor schema')
 spec,plan,_=S.authority(root);R.need(spec.get('prepublication') is True,'prepublication source required')
 expected=dict(unit=plan['units']['3'],sha=spec['sha'],tree=spec['tree'],turn_dir=spec['turn_dir'],parent_unit=spec['unit'],spec=W.ref(Path(spec['turn_dir'])/'spec.json'),authority=W.ref(root/'shared/corrected-final-shards-authority.json'),integration_run=spec['integration_run'],source_approval=spec['source_approval'])
 R.need(all(s.get(k)==v for k,v in expected.items()),'foreign full successor source/owner/seals');R.artifact(root,s['spec']);R.artifact(root,s['authority']);R.artifact(root,s['source_approval'])
 registry=R.read(root/'shared/final-browser-leases.json');R.need(registry.get('sha')==spec['sha'] and registry.get('turn_dir')==spec['turn_dir'] and registry.get('tree')==spec['tree'] and registry.get('parent_unit')==spec['unit'] and registry.get('lanes')==plan['units'],'full successor registry differs')
 return dict(owner='debt-campaign',item='final-gate',recovery_unit=s['unit'],source_sha=s['sha'],corrected_full_successor=s)

def initial_native_owner(root,data,turn,unit,state):
 """An exact registered successor job is distinct from an old owner model."""
 try:
  _,spec=C.authority(root);prep=R.obj(root,spec['preparation'])
  R.need(spec.get('prepublication') is True and unit==spec['unit'] and Path(turn['dir']).resolve()==Path(spec['turn_dir']).resolve() and turn.get('mode')=='verify' and turn.get('outcome')=='waiting','not the registered new native parent')
  R.need(prep['old_sha']==data['sha'] and prep['old_final']['partial_supersession']==data['browser_supersession'],'new native parent names another predecessor')
  ownership(root,spec,state=state,require_lease=False,require_active=True);return True
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):return False

def retained_predecessor(root,data):
 """Revalidate immutable old native evidence beneath its actual new owner.

The old stack was retired before the sealed transfer. Its new owned stack may
now be live; this never changes the predecessor's incomplete or failed verdict.
"""
 root=Path(root).resolve();approval,spec=C.authority(root);R.need(spec.get('prepublication') is True,'only explicit prepublication successor may retain predecessor')
 prep=R.obj(root,spec['preparation']);old=prep['old_final'];R.need(prep['old_sha']==data['sha'] and old['partial_supersession']==data['browser_supersession'],'successor names another failed predecessor')
 F,_=R.modules(root);R.need(C.authorization(root,spec['sha'],spec['tree'],spec['turn_dir'],state=F.unit_state),'actual corrected native successor authority absent')
 transfer=Path(spec['turn_dir'])/'corrected-source-transfer';prepared=R.read(transfer/'prepared.json');claimed=R.read(transfer/'claimed.json')
 R.need(prepared.get('spec')==approval['spec'] and prepared.get('partial_supersession')==old['partial_supersession'],'sealed predecessor transfer differs')
 R.need(all(claimed.get(k)==v for k,v in dict(spec=approval['spec'],sha=spec['sha'],unit=spec['unit'],lane='5',predecessor_sha=prep['old_sha'],old_partial_complete=False).items()),'completed exact predecessor ownership transfer absent')
 registry=R.obj(root,prepared['old_registry']);R.obj(root,prepared['old_reservations']);R.need(all(registry.get(k)==data.get(k)for k in ['sha','tree','turn_dir','parent_unit']),'retained original registry differs')
 manifest=R.obj(root,old['partial_supersession']);plan=R.obj(root,manifest['original_plan']);R.need(registry.get('lanes')==plan.get('lanes') and registry.get('owner')=='final-gate','retained original native lane plan differs')
 R.census(root,old,prep['old_sha'],F.unit_state,allow_failed=True,live_lineage=False)
 R.need(manifest.get('complete') is False and manifest.get('required_final_pending') is True,'retained predecessor can never be complete')
 return manifest

def prepare(root,run,*,state):
 import corrected_handoff as H,corrected_shards as S,gate_order as G
 root=Path(root).resolve();run=Path(run).resolve();desc=run/'corrected-prepublication-source.json';d=R.read(desc);sha=d['sha'];td=root/'debt-campaign/turns/final-gate'/('corrected-'+sha[:12]);ap=root/'shared/corrected-final-authority.json'
 R.need(d.get('approved') is True and d.get('approved_by')=='coordinator' and d.get('lane3_dedicated_to_corrected_full') is True and d.get('no_future_lane3_jobs') is True and d.get('integrator_browser_lane')=='2' and isinstance(d.get('lane3_stack_unit'),str),'explicit exclusive frozen source/stack approval required before preparation')
 if (td/'prepared.json').exists():
  spec=R.read(td/'spec.json');R.need(R.read(ap)['spec']==W.ref(td/'spec.json'),'prepared source authority drift');return spec,td
 source=Path(R.read(run/'manifest.json')['worktree']);source_td=Path(d.get('aggregate_turn_dir',str(run/'turn-01'))).resolve();R.need(source_td.is_relative_to(run) and (source_td/'aggregate.sha').read_text().strip()==sha,'frozen aggregate revision differs')
 # Browser-free isolated source preparation can overlap cheap tiers. No lane,
 # registry, queue or native report is admitted by this preparation receipt.
 import base_cache as B
 B.candidate_identity(source,sha);prepdir=root/'shared/corrected-final-source-preparations'/sha;prepdir.mkdir(parents=True,exist_ok=True);cache=prepdir/'prepared.json'
 if cache.exists():tree=Path(R.read(cache)['tree']);B.candidate_identity(tree,sha)
 else:
  env=dict(os.environ,DEBT_A=str(root),DEBT_ITEM='final-gate',DEBT_TURN_DIR=str(td));r=subprocess.run(['bash',str(root/'debt-campaign/lane.sh'),'base-tree',sha,str(td)],env=env,capture_output=True,text=True,timeout=900);W.immutable(prepdir/'source-preparation.json',dict(rc=r.returncode,stdout=r.stdout,stderr=r.stderr));R.need(r.returncode==0,'isolated frozen source preparation failed');tree=Path(r.stdout.strip().splitlines()[-1]);B.candidate_identity(tree,sha);W.immutable(cache,dict(sha=sha,tree=str(tree),browser_started=False,ts=time.time()))
 rows=G.latest_by_name(G.rows(source_td),G.tree_key(source));actual={tier:[r for r in rows if r.get('tier')==tier]for tier in ['typecheck','unit','debt']}
 R.need(all(actual.values()) and all(r.get('rc')==0 and not any(r.get(k)for k in ['pending','skipped','override'])for rs in actual.values()for r in rs),'aggregate cheap gates still pending/failed')
 R.need(not td.exists(),'retained partial prepublication preparation requires diagnosed continuation');td.mkdir(parents=True)
 W.immutable(td/'frozen-source-preparation.json',R.read(cache));H.native_list(root,tree,td,sha)
 refs={}
 for tier,rs in actual.items():
  p=td/('aggregate-'+tier+'-native.jsonl');p.write_text(''.join(json.dumps(x)+'\n'for x in rs));refs[tier]=W.ref(p)
 W.immutable(td/'cheap-gates.json',refs);unit=R.configuration(root)['job_prefix']+'corrected-full-'+sha[:12]+'.service'
 spec=dict(schema=1,owner_authorized=True,prepublication=True,integration_run=str(run),source_approval=W.ref(desc),preparation=W.ref(root/'shared/failed-final-preparation.json'),cheap_gates=W.ref(td/'cheap-gates.json'),lane='5',batch_files=4,memory_max_bytes=C.CAP,floor_mb=6500,unit=unit,sha=sha,tree=str(tree),turn_dir=str(td),queue_id=R.configuration(root)['queue_prefix']+sha,out=str(td/'native-results.json'),list=W.ref(td/'list.json'),specs=W.ref(td/'specs.txt'))
 if d.get('readonly_parallel_authority'):
  R.artifact(root,d['readonly_parallel_authority']);spec['readonly_parallel_authority']=d['readonly_parallel_authority']
 if d.get('warmup_dependencies'):spec['warmup_dependencies']=d['warmup_dependencies']
 validate(root,spec,state=state);lane3_available(root,spec,state);W.immutable(td/'spec.json',spec)
 seconds=R.obj(root,d['measured_seconds']) if d.get('measured_seconds') else {};files=(td/'specs.txt').read_text().splitlines();seconds={k:v for k,v in seconds.items()if k in files};plan=S.prepare_plan(root,td/'spec.json',seconds);W.immutable(td/'shard-plan.json',plan)
 branch='debt/corrected-final-'+sha[:12]
 with contextlib.ExitStack()as stack:
  for path in H.locks(root):h=stack.enter_context(path.open('a'));fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB)
  R.need(not ap.exists(),'foreign full authority already installed');lane3_available(root,spec,state);st=R.read(root/'debt-campaign/state.json');it=st['items']['final-gate'];R.need(state(unit)=='inactive','native full already live/unknown')
  for t in it.get('turns',[]):R.need(not t.get('unit')or state(t['unit']if t['unit'].endswith('.service')else t['unit']+'.service')=='inactive','old final owner remains live/unknown')
  subprocess.run(['git','-C',str(root/'repo.git'),'branch',branch,sha],check=True);W.immutable(td/'before-state.json',st)
  it.update(lane='5',branch=branch,status='waiting-gates',gate_wait=dict(dir=str(td),units=[unit],started=time.time(),deadline=time.time()+10800,ready=False));it.setdefault('turns',[]).append(dict(n='corrected-'+sha[:12],unit=unit.removesuffix('.service'),dir=str(td),outcome='waiting',mode='verify',lane='5',started=time.time(),summary='frozen prepublication full; publication and closure pending'))
  W.atomic(root/'debt-campaign/state.json',st);W.atomic(ap,dict(schema=1,approved=True,approved_by='coordinator',spec=W.ref(td/'spec.json'),**{k:spec[k]for k in ['sha','unit','lane','queue_id']}));W.atomic(root/'shared/corrected-final-shards-authority.json',dict(schema=1,approved=True,approved_by='coordinator',plan=W.ref(td/'shard-plan.json')))
 script=td/'native-job.sh';script.write_text('#!/usr/bin/env bash\nset -euo pipefail\npython3 '+shlex.quote(str(root/'debt-campaign/corrected_handoff.py'))+' --root '+shlex.quote(str(root))+' --run '+shlex.quote(str(run))+' --execute '+shlex.quote(str(td/'spec.json'))+'\n')
 W.immutable(td/'source-gate-provenance.json',dict(sha=sha,cheap_gates=spec['cheap_gates'],prepublication=True));W.immutable(td/'prepared.json',dict(spec=W.ref(td/'spec.json'),unit=unit,step=unit.removeprefix(R.configuration(root)['job_prefix']).removesuffix('.service'),branch=branch,old_source_complete=False,required_pending=True));return spec,td
