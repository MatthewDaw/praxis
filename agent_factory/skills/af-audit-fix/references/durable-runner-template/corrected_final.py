"""Owned sole-lane corrected-source full final using the normal candidate runner.
No old-source verdict is changed and no queue/branch/lease is mutated here.
Coordinator first installs the exact source/required-final/lane5 ownership contract.
"""
from pathlib import Path
import argparse,contextlib,fcntl,hashlib,json,os,re,shlex,subprocess,time
import final_repair as R
CAP=6*1024**3

def ownership(root,spec,*,state,require_lease=True,require_active=True,allow_completed=False):
 if spec.get('prepublication') is True:
  import corrected_prepublication as P
  return P.ownership(root,spec,state=state,require_lease=require_lease,require_active=require_active,allow_completed=allow_completed)
 root=Path(root).resolve();cfg=R.configuration(root)
 R.need(spec.get('schema')==1 and spec.get('owner_authorized') is True,'explicit corrected final authority required')
 R.need(spec.get('lane')=='5' and spec.get('batch_files')==4 and spec.get('memory_max_bytes')==CAP,'sole5 bounded6G/fourfile contract required')
 R.need(type(spec.get('floor_mb')) is int and spec['floor_mb']>=6500,'unchanged host memory floor required')
 unit=spec['unit'];R.need(re.fullmatch(re.escape(cfg['job_prefix'])+r'[a-z0-9-]+\.service',unit),'only exact owned normal final unit may run')
 td=Path(spec['turn_dir']).resolve();tree=Path(spec['tree']).resolve();R.need(td.is_relative_to(root) and tree.is_relative_to(root),'foreign corrected source/evidence path')
 R.owned_turn(root,td);jobs=[R.read(p) for p in (td/'jobs').glob('*.json')];R.need(any(x.get('unit')==unit and Path(x.get('turn_dir','')).resolve()==td for x in jobs),'normal self job not registered')
 R.need(state(unit) in (('active',) if require_active else ('active','inactive')),'new normal final job ownership unknown')
 transition,_=R.artifact(root,spec['transition']);d,old,q,_,expected_old=R.validate(root,transition,state=state)
 R.need(spec['sha']==d['aggregate_sha']==q['sha'] and (q.get('status') in ('queued','running') or allow_completed and q.get('status')=='done' and R.retained_obligation_closed(root,old,state=state)) and q.get('required') is True and spec.get('queue_id')==q['id'],'exact pending required corrected final differs')
 item=R.read(root/cfg['campaign_dir']/'state.json')['items']['final-gate'];R.need(str(item.get('lane'))=='5' and (item.get('status')!='done' or allow_completed and q.get('status')=='done'),'normal driver must explicitly assign final-gate lane5')
 R.need(R.git(root,'rev-parse',item['branch'])==spec['sha'],'normal owning branch differs from corrected final')
 if require_lease:
  lease=R.read(root/'shared/corrected-final-lease.json');R.need(all(lease.get(k)==spec.get(k) for k in ['sha','tree','turn_dir','unit','lane','queue_id']),'corrected final lease/source differs')
  reservation=R.read(root/'shared/lane-reservations.json')['lanes'].get('5',{});R.need((reservation.get('recovery_unit')==unit and reservation.get('item')=='final-gate') or allow_completed and q.get('status')=='done','sole5 reservation is not this exact final owner')
 F,G=R.modules(root);project=tree/cfg['project_dir'];spec_dir=cfg['browser_spec_dir'];R.need(not Path(cfg['project_dir']).is_absolute() and '..' not in Path(cfg['project_dir']).parts and spec_dir and not Path(spec_dir).is_absolute() and '..' not in Path(spec_dir).parts,'invalid project/spec configuration');expected=F.census(R.obj(root,spec['list']));files=R.artifact(root,spec['specs'])[1].decode().splitlines()
 R.need(files and len(files)==len(set(files)),'empty/duplicate full source selectors')
 R.need(set(expected_old)<=set(expected) and all(expected_old[k]!='passed' or expected[k]=='passed' for k in expected_old),'corrected full selection omitted/weakened original census')
 R.need(set(q['required_test_ids'])<=set(expected),'required old failure/positive skip identity omitted')
 R.need(all(f.startswith(spec_dir.rstrip('/')+'/') and '..' not in Path(f).parts and (project/f).is_file() for f in files),'select existing full source spec files')
 retirement(root,spec,d,state)
 selected={k.split('::',1)[0] for k in expected};R.need(len(selected)==len(files) and all(any(f.endswith('/'+k) or f==k for f in files) for k in selected),'full file/list identity census differs')
 return expected,files

def contract(root,spec,*,state,self_group,available_mb):
 R.need(self_group.endswith('/'+spec['unit']),'only exact owned normal final self cgroup may run')
 R.need(available_mb>=spec['floor_mb'],'unchanged host memory floor not met')
 return ownership(root,spec,state=state)

def authority(root,spec_path=None):
 root=Path(root).resolve();approval=R.read(root/'shared/corrected-final-authority.json')
 R.need(approval.get('schema')==1 and approval.get('approved') is True and approval.get('approved_by')=='coordinator','explicit sealed corrected-source authority required')
 path,_=R.artifact(root,approval['spec']);spec=R.read(path)
 R.need(spec_path is None or path==Path(spec_path).resolve(),'corrected final authority names another spec')
 R.need(all(approval.get(k)==spec.get(k) for k in ['sha','unit','lane','queue_id']),'corrected authority source/owner differs')
 return approval,spec

def authorization(root,sha,tree,turn_dir,*,state=None):
 """Registered corrected final owns only5 while ordinary audit repairs continue."""
 try:
  root=Path(root).resolve();F,_=R.modules(root);state=state or F.unit_state;approval,spec=authority(root)
  R.need(spec['sha']==sha and Path(spec['tree']).resolve()==Path(tree).resolve() and Path(spec['turn_dir']).resolve()==Path(turn_dir).resolve(),'corrected source authorization differs')
  lease=R.read(root/'shared/corrected-final-lease.json');R.need(lease.get('spec')==approval['spec'],'corrected native lease is not authority-bound')
  registry=R.read(root/'shared/final-browser-leases.json');lanes={'5':spec['unit']}
  if spec.get('prepublication'):
   import corrected_shards as S
   _,plan,_=S.authority(root);lanes=plan['units']
  R.need(registry.get('owner')=='final-gate' and registry.get('sha')==sha and registry.get('tree')==spec['tree'] and registry.get('turn_dir')==spec['turn_dir'] and registry.get('parent_unit')==spec['unit'] and registry.get('lanes')==lanes and registry.get('recovery_jobs',[])==[],'corrected native frozen registry differs')
  ownership(root,spec,state=state,require_active=False,allow_completed=True)
  import base_cache as B
  B.candidate_identity(Path(tree),sha);F.check_cheap(Path(tree),Path(turn_dir));return True
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):return False

def atomic(path,data):
 path=Path(path);temporary=path.with_name('.'+path.name+'.corrected-'+str(os.getpid()));temporary.write_text(json.dumps(data,indent=2)+'\n');temporary.replace(path)

def claim(root,spec_path,*,state,self_group):
 """Transfer honest pending5 ownership to this NEW registered source job only."""
 root=Path(root).resolve();approval,spec=authority(root,spec_path);R.need(self_group.endswith('/'+spec['unit']),'only registered self job may claim corrected5')
 cfg=R.configuration(root);td=Path(spec['turn_dir']).resolve();transfer=td/'corrected-source-transfer';registry_path=root/'shared/final-browser-leases.json';reservations_path=root/'shared/lane-reservations.json';lease_path=root/'shared/corrected-final-lease.json'
 with contextlib.ExitStack() as stack:
  for name in [root/cfg['campaign_dir']/'campaign.lock',root/'shared/hotspots.lock',root/'shared/final-browser-leases.lock',root/'shared/final.lock']:
   handle=stack.enter_context(name.open('a'));fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
  ownership(root,spec,state=state,require_lease=False)
  transition=R.obj(root,spec['preparation'] if spec.get('prepublication') else spec['transition']);oldproof=transition['old_final'];R.need(oldproof.get('partial_supersession'),'explicit superseded-partial predecessor required for transfer')
  registry=R.read(registry_path);reservations=R.read(reservations_path);reservation=reservations['lanes'].get('5',{})
  if transfer.exists():
   prepared=R.read(transfer/'prepared.json');R.need(prepared.get('spec')==approval['spec'] and prepared.get('partial_supersession')==oldproof['partial_supersession'],'prior transfer preparation differs');R.artifact(root,prepared['old_registry']);R.artifact(root,prepared['old_reservations'])
   allowed_registry=[R.obj(root,prepared['old_registry']),{'owner':'final-gate','sha':spec['sha'],'tree':spec['tree'],'turn_dir':spec['turn_dir'],'parent_unit':spec['unit'],'lanes':{'5':spec['unit']},'recovery_jobs':[]}]
   R.need(registry in allowed_registry,'foreign native registry during transfer recovery')
  else:
   marker=R.read(root/'shared/early-audit-overlap.json');pending=marker.get('pending_corrected_final',{})
   R.need(pending.get('schema')==1 and pending.get('lane')=='5' and pending.get('predecessor_sha')==transition['old_sha'] and pending.get('status')=='pending' and pending.get('proof')==oldproof['partial_supersession'],'honest pending corrected5 hold absent')
   R.need(registry.get('sha')==transition['old_sha'] and registry.get('turn_dir')==oldproof['turn_dir'] and registry.get('parent_unit')==oldproof['parent_unit'],'old native predecessor ownership differs')
   R.need(reservation.get('owner') in cfg['reservation_owners'] and not reservation.get('recovery_unit'),'pending5 reservation foreign')
   import final_supersession as S
   selected=S.selected(root,marker,cfg);R.need(selected==R.obj(root,oldproof['partial_supersession']),'actual superseded predecessor proof changed')
   transfer.mkdir();(transfer/'old-registry.json').write_bytes(registry_path.read_bytes());(transfer/'old-reservations.json').write_bytes(reservations_path.read_bytes())
   refs={name:{'path':str(transfer/file),'sha256':hashlib.sha256((transfer/file).read_bytes()).hexdigest()} for name,file in [('old_registry','old-registry.json'),('old_reservations','old-reservations.json')]};atomic(transfer/'prepared.json',dict(spec=approval['spec'],partial_supersession=oldproof['partial_supersession'],**refs))
  old_reservations=R.obj(root,R.read(transfer/'prepared.json')['old_reservations']);old_reservation=old_reservations['lanes']['5'];new_reservation=dict(old_reservation,recovery_unit=spec['unit'],item='final-gate',source_sha=spec['sha'])
  R.need(reservation in [old_reservation,new_reservation],'foreign reservation during corrected transfer')
  expected_lease={k:spec[k] for k in ['sha','tree','turn_dir','unit','lane','queue_id']};expected_lease['spec']=approval['spec']
  if lease_path.exists():R.need(R.read(lease_path)==expected_lease,'foreign corrected source lease')
  atomic(lease_path,expected_lease)
  atomic(registry_path,{'owner':'final-gate','sha':spec['sha'],'tree':spec['tree'],'turn_dir':spec['turn_dir'],'parent_unit':spec['unit'],'lanes':{'5':spec['unit']},'recovery_jobs':[]})
  atomic(reservations_path,dict(reservations,lanes={**reservations['lanes'],'5':new_reservation}))
  ownership(root,spec,state=state);receipt=dict(sha=spec['sha'],unit=spec['unit'],lane='5',spec=approval['spec'],predecessor_sha=transition['old_sha'],old_partial_complete=False)
  if (transfer/'claimed.json').exists():R.need(all(R.read(transfer/'claimed.json').get(k)==v for k,v in receipt.items()),'completed transfer receipt differs')
  else:atomic(transfer/'claimed.json',dict(receipt,ts=time.time()))
 return spec

def retirement(root,spec,transition,state):
 """Sealed completed area transaction; newly owned audit reuse is permitted."""
 if spec.get('prepublication'):
  import corrected_prepublication as P
  P.validate(root,spec,state=state);return
 ret=R.obj(root,spec['retirement_request']);receipt=R.obj(root,spec['retirement_result']);done=R.obj(root,spec['retirement_exit'])
 R.need(done.get('rc')==0 and ret.get('aggregate_sha')==receipt.get('aggregate_sha')==spec['sha'],'exact completed aggregate retirement required')
 run=Path(transition['integration_run']).resolve()
 R.need(R.artifact(root,spec['retirement_request'])[0]==run/'retirement-request.json' and R.artifact(root,spec['retirement_result'])[0]==run/'retirement-result.json' and R.artifact(root,spec['retirement_exit'])[0]==run/'finish-exit.json','retirement artifacts not from exact integration run')
 approval=R.obj(root,transition['approved_request']);lanes=[];ids=set();leases=R.read(Path(root)/'shared/recovery-leases.json');reservations=R.read(Path(root)/'shared/lane-reservations.json')['lanes']
 for source in approval['sources']:
  p=Path(source['proof_path']).resolve();R.artifact(root,{'path':str(p),'sha256':source['proof_sha256']});producer=R.read(p.parent/'manifest.json');lane=str(producer['lane']);lanes.append(lane);ids.update(source['required_ids'])
  R.need(state(producer['unit'])=='inactive','source producer active or unknown after retirement')
  R.need(leases.get(lane,{}).get('unit')!=producer['unit'] and reservations.get(lane,{}).get('recovery_unit')!=producer['unit'],'source producer still owns lane')
 R.need(set(ret.get('retired_lanes',[]))==set(receipt.get('retired_lanes',[]))==set(lanes) and len(lanes)==len(set(lanes)),'retired area lane census differs')
 R.need(set(ret.get('required_ids',[]))==ids and spec['queue_id'] not in ids,'retirement must close only source area IDs')
 rows=R.queue(root)
 R.need(all(rows.get(i,{}).get('required') is True and rows[i].get('status')=='done' and rows[i].get('landed_sha')==spec['sha'] and rows[i].get('evidence') for i in ids),'area queue not genuinely retired before final')
 R.git(root,'merge-base','--is-ancestor',spec['sha'],R.configuration(root)['target_branch'])


def available_mb():return int(next(x.split()[1] for x in Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))//1024

def run(root,spec_path):
 root=Path(root).resolve();spec=R.read(spec_path);F,G=R.modules(root)
 import base_cache as B
 group=Path('/proc/self/cgroup').read_text().strip().split(':')[-1]
 if (root/'shared/corrected-final-authority.json').exists():spec=claim(root,spec_path,state=F.unit_state,self_group=group)
 expected,files=contract(root,spec,state=F.unit_state,self_group=group,available_mb=available_mb())
 cfg=R.configuration(root);tree=Path(spec['tree']);td=Path(spec['turn_dir']);R.need(B.PROJ==cfg['project_dir'] and B.PW.rstrip('/')+'/playwright.config.ts'==cfg['playwright_config'],'normal runner project/config differs');B.candidate_identity(tree,spec['sha']);F.check_cheap(tree,td)
 out=Path(spec['out']).resolve();R.need(out.is_relative_to(td) and not out.exists() and not Path(str(out)+'.meta.json').exists(),'new normal output paths required')
 env=dict(os.environ,DEBT_A=str(root),DEBT_ITEM='final-gate',DEBT_TURN_DIR=str(td))
 fresh=td/'corrected-fresh-list.json'
 cmd='eval "$(bash '+shlex.quote(str(root/R.configuration(root)['campaign_dir']/'lane.sh'))+' env 5)"\ncd '+shlex.quote(str(tree/cfg['project_dir']))+'\nnode_modules/.bin/playwright test --config '+shlex.quote(cfg['playwright_config'])+' --list --reporter=json '+shlex.join(files)
 with fresh.open('x') as listed,(td/'corrected-fresh-list.stderr').open('x') as err:
  result=subprocess.run(['bash','-c',cmd],env=env,stdout=listed,stderr=err,timeout=120)
 R.need(result.returncode==0 and F.census(R.read(fresh))==expected,'fresh exact-source full collection differs')
 # New job only, not a foreign/live-final correction. Cap remains finite and all
 # admission floors remain unchanged before and after its own source warmup.
 manager=R.configuration(root).get('systemd_manager',[]);R.need(isinstance(manager,list) and all(isinstance(x,str) for x in manager),'invalid manager arguments')
 subprocess.run(['systemctl','--user',*manager,'set-property','--runtime',spec['unit'],'MemoryMax=6G'],check=True)
 cap=subprocess.check_output(['systemctl','--user',*manager,'show',spec['unit'],'-p','MemoryMax','--value'],text=True).strip();R.need(cap==str(CAP),'owned cap not applied')
 with (td/'corrected-warmup.log').open('x') as log:subprocess.run(['bash',str(root/R.configuration(root)['campaign_dir']/'lane.sh'),'up','5',str(tree)],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
 F.stack_ready(root,'5',tree,spec['sha']);contract(root,spec,state=F.unit_state,self_group=group,available_mb=available_mb())
 B.candidate_identity(tree,spec['sha']);F.check_cheap(tree,td)
 (td/'corrected-admission.json').write_text(json.dumps({'sha':spec['sha'],'unit':spec['unit'],'lane':'5','memory_max_bytes':int(cap),'postwarmup_available_mb':available_mb(),'fresh_list_sha256':__import__('hashlib').sha256(fresh.read_bytes()).hexdigest(),'ts':time.time()},sort_keys=True))
 B.PLAYWRIGHT_BATCH_FILES=4
 args=argparse.Namespace(tree=str(tree),sha=spec['sha'],lane='5',specs=files,out=str(out),item='final-gate',kind='playwright',workspace='',no_cache=False,lookup_only=False)
 rc,summary=B.resolve_candidate(args,lambda value:print(value,flush=True),lambda kind,tree,ws,files,lane:B.run_playwright(tree,files,lane,lambda value:print(value,flush=True),'final-gate',prepare=False))
 R.need(rc==0 and summary.get('complete') is True,'normal corrected full collection incomplete')
 meta=R.read(str(out)+'.meta.json');R.need(meta.get('sha')==spec['sha'] and meta.get('source') in ('live','mixed','cache') and meta.get('fingerprint')==B.fingerprint('playwright',tree),'native final source/fingerprint differs')
 merged=F.union(expected,[(G.load(out),meta)]);R.need(not any(v in G.BAD for v in merged.values()),'corrected full final still has native failures')
 q=R.queue(root)[spec['queue_id']];R.need(all(merged.get(k) in G.PASS for k in q['required_test_ids']),'old required failed/skipped-positive identity not actually passed')
 B.candidate_identity(tree,spec['sha']);return 0

if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--root',required=True);ap.add_argument('--spec',required=True);a=ap.parse_args();raise SystemExit(run(a.root,a.spec))
