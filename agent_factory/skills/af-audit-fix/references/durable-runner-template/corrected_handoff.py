#!/usr/bin/env python3
"""Bounded native corrected-full handoff after verified joint area retirement."""
from pathlib import Path
import argparse,contextlib,fcntl,json,os,shlex,subprocess,sys,time,traceback
import final_repair as R,corrected_final as C,repair_watch as W

def locks(root):
 return [root/'debt-campaign/campaign.lock',root/'shared/hotspots.lock',root/'shared/final-browser-leases.lock',root/'shared/final.lock']
def native_list(root,tree,td,sha):
 import base_cache as B
 B.candidate_identity(tree,sha);files=subprocess.check_output(['git','-C',str(tree),'ls-tree','-r','--name-only',sha,'--',R.configuration(root)['project_dir'].rstrip('/')+'/'+R.configuration(root)['browser_spec_dir'].rstrip('/')+'/'],text=True).splitlines();files=[f.removeprefix(R.configuration(root)['project_dir'].rstrip('/')+'/')for f in files if f.endswith('.spec.ts')];R.need(files,'full spec collection empty');(td/'specs.txt').write_text('\n'.join(files)+'\n')
 cmd='eval "$(bash '+shlex.quote(str(root/'debt-campaign/lane.sh'))+' env 5)"\ncd '+shlex.quote(str(tree/R.configuration(root)['project_dir']))+'\nnode_modules/.bin/playwright test --config '+shlex.quote(R.configuration(root)['playwright_config'])+' --list --reporter=json '+shlex.join(files)
 with (td/'list.json').open('x') as out,(td/'list.stderr').open('x') as err:r=subprocess.run(['bash','-c',cmd],stdout=out,stderr=err,timeout=120,env=dict(os.environ,DEBT_A=str(root),DEBT_ITEM='final-gate',DEBT_TURN_DIR=str(td)))
 R.need(r.returncode==0,'fresh full browser-free collection failed');F,_=R.modules(root);F.census(R.read(td/'list.json'));B.candidate_identity(tree,sha)

def prepare(root,run,*,state):
 root=Path(root).resolve();run=Path(run).resolve();approval=root/'shared/corrected-final-authority.json'
 if approval.exists():
  _,prepared=C.authority(root)
  if prepared.get('prepublication'):return prepared,Path(prepared['turn_dir'])
 if (run/'corrected-prepublication-source.json').exists():
  import corrected_prepublication as P
  return P.prepare(root,run,state=state)
 root=Path(root).resolve();run=Path(run).resolve();req=R.read(run/'approved-request.json');transition,_=R.artifact(root,req['failed_final_repair_transition']);d,old,q,failed,expected=R.validate(root,transition,state=state);sha=d['aggregate_sha'];tree=Path(d['aggregate_tree']);manifest=R.read(run/'manifest.json')
 R.git(root,'merge-base','--is-ancestor',sha,R.configuration(root)['target_branch']);R.need(state(manifest['unit'])=='inactive','integrator still active/unknown');D=run.parent.parent;sys.path.insert(0,str(D));from launch_integrator import gate_jobs
 R.need(not gate_jobs(R.configuration(root).get('area_job_prefix',R.configuration(root)['job_prefix'])+manifest['job_item']+'-'),'aggregate jobs live/unknown')
 td=root/'debt-campaign/turns/final-gate'/('corrected-'+sha[:12]);unit=R.configuration(root)['job_prefix']+'corrected-full-'+sha[:12]+'.service';step=unit.removeprefix(R.configuration(root)['job_prefix']).removesuffix('.service')
 spec=dict(schema=1,owner_authorized=True,lane='5',batch_files=4,memory_max_bytes=C.CAP,floor_mb=6500,unit=unit,sha=sha,tree=str(tree),turn_dir=str(td),queue_id=q['id'],transition=W.ref(transition),retirement_request=W.ref(run/'retirement-request.json'),retirement_result=W.ref(run/'retirement-result.json'),retirement_exit=W.ref(run/'finish-exit.json'),out=str(td/'native-results.json'))
 C.retirement(root,spec,d,state)
 if (td/'spec.json').exists():
  existing=R.read(td/'spec.json');R.need(all(existing.get(k)==v for k,v in spec.items()) and (td/'prepared.json').exists(),'retained partial preparation needs precise diagnosed continuation');R.need(R.read(root/'shared/corrected-final-authority.json').get('spec')==W.ref(td/'spec.json'),'prepared authority drift');return existing,td
 R.need(not td.exists(),'retained failed preparation needs precise diagnosed continuation');td.mkdir(parents=True);native_list(root,tree,td,sha);F,_=R.modules(root);newexpected=F.census(R.read(td/'list.json'));R.need(set(expected)<=set(newexpected) and all(expected[k]!='passed' or newexpected[k]=='passed'for k in expected),'new source omitted/weakened original full identities');spec.update(list=W.ref(td/'list.json'),specs=W.ref(td/'specs.txt'))
 W.immutable(td/'spec.json',spec);W.immutable(td/'source-gate-provenance.json',dict(sha=sha,source_receipts=d['aggregate_gate_receipts'],not_fresh_cheap_execution=True,validation='normal ordered exact-source native-receipt reuse commands'))
 branch='debt/corrected-final-'+sha[:12]
 with contextlib.ExitStack() as stack:
  for path in locks(root):
   f=stack.enter_context(path.open('a'));fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  C.retirement(root,spec,d,state);R.validate(root,transition,state=state);st=R.read(root/'debt-campaign/state.json');it=st['items']['final-gate']
  for turn in it.get('turns',[]):
   u=turn.get('unit');R.need(not u or state(u if u.endswith('.service') else u+'.service')=='inactive','original final model active/unknown')
  R.need(state(unit)=='inactive','corrected job already live/unknown')
  refs=subprocess.run(['git','-C',str(root/'repo.git'),'rev-parse','--verify',branch],capture_output=True,text=True)
  if refs.returncode:subprocess.run(['git','-C',str(root/'repo.git'),'branch',branch,sha],check=True)
  else:R.need(refs.stdout.strip()==sha,'corrected immutable branch differs')
  authority=dict(schema=1,approved=True,approved_by='coordinator',spec=W.ref(td/'spec.json'),**{k:spec[k]for k in ['sha','unit','lane','queue_id']});ap=root/'shared/corrected-final-authority.json';R.need(not ap.exists()or R.read(ap)==authority,'foreign corrected source authority')
  W.immutable(td/'before-state.json',st);rows=R.queue(root);W.immutable(td/'before-queue.json',list(rows.values()));q=rows[spec['queue_id']];R.need(q['status']=='queued','corrected required row already consumed')
  it.update(lane='5',branch=branch,status='waiting-gates',gate_wait=dict(dir=str(td),units=[unit],started=time.time(),deadline=time.time()+10800,ready=False,recovery_receipt=str(td/'source-gate-provenance.json')));it.setdefault('turns',[]).append(dict(n='corrected-'+sha[:12],unit=unit.removesuffix('.service'),dir=str(td),outcome='waiting',mode='verify',lane='5',started=time.time(),summary='new exact-source full required; no native PASS inferred'))
  rows[q['id']]=dict(q,status='running',unit=unit,helper_dir=str(td));W.atomic(root/'debt-campaign/state.json',st);qp=root/'shared/consolidation-queue.jsonl';tmp=qp.with_name('.'+qp.name+'.corrected-handoff');tmp.write_text(''.join(json.dumps(r)+'\n'for r in rows.values()));tmp.replace(qp)
  W.atomic(ap,authority)
 script='#!/usr/bin/env bash\nset -euo pipefail\npython3 '+shlex.quote(str(root/'debt-campaign/corrected_handoff.py'))+' --root '+shlex.quote(str(root))+' --run '+shlex.quote(str(run))+' --execute '+shlex.quote(str(td/'spec.json'))+'\n';(td/'native-job.sh').write_text(script)
 W.immutable(td/'prepared.json',dict(spec=W.ref(td/'spec.json'),unit=unit,step=step,branch=branch,old_source_complete=False,required_pending=True));return spec,td

def execute(root,run,spec_path):
 spec=R.read(spec_path);td=Path(spec['turn_dir']);tree=Path(spec['tree']);F,_=R.modules(root);import gate_order as G,base_cache as B
 for _ in range(60):
  if any(R.read(p).get('unit')==spec['unit']for p in (td/'jobs').glob('*.json')):break
  time.sleep(1)
 else:raise ValueError('normal native job registration absent')
 end=time.monotonic()+1200
 while C.available_mb()<spec['floor_mb']:
  R.need(time.monotonic()<end,'unchanged memory admission floor did not clear');time.sleep(10)
 d=R.obj(root,spec['preparation'] if spec.get('prepublication') else spec['transition']);provenance=R.read(td/'source-gate-provenance.json')
 for tier in ['typecheck','unit','debt']:
  name='corrected-exact-source-'+tier+'-reuse';R.need(G.begin(name,tier,str(tree),td=td)==0,'normal exact-source reuse order refused');rc=1
  try:
   B.candidate_identity(tree,spec['sha'])
   if spec.get('prepublication'):
    import corrected_prepublication as P
    P.cheap(root,spec)
   else:R.gates(root,provenance['source_receipts'],spec['sha'],d['aggregate_turn_dir'],True)
   rc=0
  finally:G.end(name,rc,td=td)
 R.need(G.begin('corrected-native-full','browser',str(tree),td=td)==0,'normal full browser order refused');rc=1;cleanup=None
 try:
  if spec.get('prepublication'):
   import corrected_shards as S
   rc=S.run(root,spec_path)
  else:rc=C.run(root,spec_path)
 except Exception:traceback.print_exc();rc=1
 finally:
  lease=root/'shared/corrected-final-lease.json'
  if spec.get('prepublication'):
   clean=[R.read(td/('shard-'+n+'-cleanup.json')) for n in ['5','3'] if (td/('shard-'+n+'-cleanup.json')).exists()]
   if len(clean)==2:W.immutable(td/'cleanup.json',dict(rc=0 if all(x.get('rc')==0 for x in clean) else 1,shards=['5','3']))
  if lease.exists() and R.read(lease).get('unit')==spec['unit'] and not spec.get('prepublication'):
   result=subprocess.run(['bash',str(root/'debt-campaign/lane.sh'),'down','5'],capture_output=True,text=True,timeout=120,env=dict(os.environ,DEBT_A=str(root),DEBT_ITEM='final-gate',DEBT_TURN_DIR=str(td)));cleanup=dict(rc=result.returncode,stdout=result.stdout,stderr=result.stderr);W.immutable(td/'cleanup.json',cleanup)
   if result.returncode:rc=1
  G.end('corrected-native-full',rc,td=td)
 return rc

def collect(root,spec,td,*,state):
 published_transition=None
 if spec.get('prepublication'):
  req=R.read(Path(spec['integration_run'])/'approved-request.json');published_transition=R.artifact(root,req['failed_final_repair_transition'])[0];d,old,q,_,_=R.validate(root,published_transition,state=state)
  R.need(d['aggregate_sha']==spec['sha'] and q['id']==spec['queue_id'],'published aggregate differs from frozen full source')
  run=Path(spec['integration_run']);published=dict(spec,prepublication=False,transition=W.ref(published_transition),retirement_request=W.ref(run/'retirement-request.json'),retirement_result=W.ref(run/'retirement-result.json'),retirement_exit=W.ref(run/'finish-exit.json'));C.retirement(root,published,d,state)
  with contextlib.ExitStack() as stack:
   for path in locks(Path(root)):h=stack.enter_context(path.open('a'));fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB)
   rows=R.queue(root);q=rows[spec['queue_id']];R.need(q.get('status') in ('queued','running') and q.get('unit') in (None,spec['unit']),'published full obligation has another native owner')
   if q.get('unit')!=spec['unit']:
    W.immutable(td/'before-published-native-binding.json',list(rows.values()));rows[q['id']]=dict(q,status='running',unit=spec['unit'],helper_dir=str(td));qp=Path(root)/'shared/consolidation-queue.jsonl';tmp=qp.with_name('.'+qp.name+'.native-binding');tmp.write_text(''.join(json.dumps(r)+'\n'for r in rows.values()));tmp.replace(qp)
 F,G=R.modules(root);R.need(state(spec['unit'])=='inactive','native full still active/unknown');jobpath=td/'jobs'/(spec['unit'].removeprefix(R.configuration(root)['job_prefix']).removesuffix('.service')+'.json');job=R.read(jobpath);R.need(Path(job['turn_dir']).resolve()==td,'native job turn differs');R.need(Path(job['log']).read_text().rstrip().endswith('EXIT=0'),'native full failed; actual report retained');R.need(R.read(td/'cleanup.json').get('rc')==0,'native stack trap not restored')
 import base_cache as B
 out=Path(spec['out']);meta=R.read(str(out)+'.meta.json');R.need(meta.get('sha')==spec['sha'] and meta.get('fingerprint')==B.fingerprint('playwright',Path(spec['tree'])) and meta.get('complete') is True,'native full source/completion differs')
 expected=F.census(R.obj(root,spec['list']) if spec.get('prepublication') else R.read(td/'corrected-fresh-list.json'));merged=F.union(expected,[(G.load(out),meta)]);q=R.queue(root)[spec['queue_id']];R.need(set(q['required_case_census'])<=set(expected) and all(merged.get(k)in G.PASS for k in q['required_test_ids'])and not any(v in G.BAD for v in merged.values()),'required corrected full not positive')
 timing=td/'gate-timings.jsonl';import gate_order as O
 receipts=[dict(name=r['name'],tier=r['tier'],artifact=W.ref(timing))for r in O.latest_by_name(O.rows(td),O.tree_key(spec['tree']))];R.gates(root,receipts,spec['sha'],td,True)
 reports=[dict(unit=spec['unit'],report=W.ref(out),meta=W.ref(str(out)+'.meta.json'),job=W.ref(jobpath),log=W.ref(job['log']),script=W.ref(job['script']))]
 if spec.get('prepublication'):
  import corrected_shards as S
  _,reports=S.collect_reports(root,spec,state=state)
 proof=dict(turn_dir=str(td),parent_unit=spec['unit'],fingerprint=meta['fingerprint'],list=spec['list'] if spec.get('prepublication') else W.ref(td/'corrected-fresh-list.json'),gate_receipts=receipts,reports=reports);W.immutable(td/'native-final-proof.json',proof);R.census(root,proof,spec['sha'],state)
 with contextlib.ExitStack() as stack:
  for path in locks(root):
   f=stack.enter_context(path.open('a'));fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  transition=R.read(published_transition) if published_transition else R.obj(root,spec['transition']);rows=R.queue(root);old=rows[R.configuration(root)['queue_prefix']+transition['old_sha']];R.need(rows[spec['queue_id']].get('unit')==spec['unit'],'new required final owner changed');W.immutable(td/'before-completion-queue.json',list(rows.values()));rows[spec['queue_id']]=dict(rows[spec['queue_id']],status='done',landed_sha=spec['sha'],evidence=[str(td/'native-final-proof.json')],repair_final_proof=W.ref(td/'native-final-proof.json'));qp=root/'shared/consolidation-queue.jsonl';tmp=qp.with_name('.'+qp.name+'.native-complete');tmp.write_text(''.join(json.dumps(r)+'\n'for r in rows.values()));tmp.replace(qp)
  R.need(R.retained_obligation_closed(root,old,state=state),'native retained obligation closure refused');st=R.read(root/'debt-campaign/state.json');W.immutable(td/'before-completion-state.json',st);it=st['items']['final-gate'];R.need(it.get('gate_wait',{}).get('dir')==str(td),'normal final-gate owner drift');it.update(status='done',gate_sha=spec['sha'],landed_sha=spec['sha']);it.pop('gate_wait',None);st['items']['merge-landing'].update(status='done',landed_sha=spec['sha'],summary='verified corrected full source is ancestor of target; original failed final retained');W.atomic(root/'debt-campaign/state.json',st)
  res=R.read(root/'shared/lane-reservations.json');R.need(res.get('lanes',{}).get('5',{}).get('recovery_unit')==spec['unit'],'corrected reservation changed');W.immutable(td/'before-completion-reservations.json',res);res['lanes'].pop('5')
  if spec.get('prepublication'):
   _,plan,_=S.authority(root);R.need(res['lanes'].get('3',{}).get('recovery_unit')==plan['units']['3'],'corrected shard3 reservation changed');res['lanes'].pop('3')
  W.atomic(root/'shared/lane-reservations.json',res)
 W.immutable(td/'completed.json',dict(sha=spec['sha'],unit=spec['unit'],complete=True,native_cases=len(expected),old_failed_source_not_done=True,ts=time.time()));return {'status':'complete','sha':spec['sha'],'native_cases':len(expected)}

def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,required=True);ap.add_argument('--run',type=Path,required=True);ap.add_argument('--execute',type=Path);ap.add_argument('--seconds',type=int,default=10800);a=ap.parse_args();root=a.root.resolve();run=a.run.resolve();R.need(run.is_relative_to(root),'foreign run')
 if a.execute:raise SystemExit(execute(root,run,a.execute))
 F,_=R.modules(root);end=time.monotonic()+min(a.seconds,10800)
 while time.monotonic()<end:
  try:
   spec,td=prepare(root,run,state=F.unit_state);receipt=td/'job-launch.json'
   if not receipt.exists():
    R.need(F.unit_state(spec['unit'])=='inactive','native startup state uncertain; retain ownership');step=R.read(td/'prepared.json')['step'];result=subprocess.run(['bash',str(root/'debt-campaign/job.sh'),step,str(td/'native-job.sh')],env=dict(os.environ,DEBT_A=str(root),DEBT_ITEM='final-gate',DEBT_TURN_DIR=str(td)),capture_output=True,text=True,timeout=45);W.immutable(receipt,dict(rc=result.returncode,stdout=result.stdout,stderr=result.stderr,unit=spec['unit']));R.need(result.returncode==0,'normal corrected native launch failed; retained no retry')
   if F.unit_state(spec['unit'])=='inactive':result=collect(root,spec,td,state=F.unit_state);W.atomic(run.parent/'corrected-handoff-status.json',result);print(json.dumps(result));return
   result=dict(status='native-running',sha=spec['sha'],unit=spec['unit'],turn_dir=str(td),ts=time.time())
  except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:result=dict(status='waiting-or-retained-failure',reason=str(exc),ts=time.time())
  W.atomic(run.parent/'corrected-handoff-status.json',result);time.sleep(20)
 print(json.dumps(dict(status='bounded-expiry',native_pass_inferred=False)))
if __name__=='__main__':main()
