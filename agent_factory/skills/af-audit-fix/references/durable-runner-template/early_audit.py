"""Explicit owner-authorized cheap-gated publication while the complete final gate stays pending.

Sites supply config/early-audit.json and an adapter for their EXISTING audit-tree
preparation/recovery census. Nothing starts with missing configuration or proof.
The normal serialized campaign tick calls drive(..., campaign_locked=True).
"""
import argparse,contextlib,fcntl,importlib,json,os,re,subprocess,time
from pathlib import Path

def read(path):return json.loads(Path(path).read_text())
def atomic(path,data):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_name(path.name+'.tmp')
 with tmp.open('w') as stream:stream.write(json.dumps(data,indent=1)+'\n');stream.flush();os.fsync(stream.fileno())
 os.replace(tmp,path)
 fd=os.open(path.parent,os.O_DIRECTORY)
 try:os.fsync(fd)
 finally:os.close(fd)
def config(root):
 root=Path(root);d=read(root/'config/early-audit.json')
 if not isinstance(d,dict):raise ValueError('malformed early audit configuration')
 for key in ('repo','landing_tree','landing_ref','debt_ref','campaign_dir','job_prefix','audit_unit','adapter'):
  if not isinstance(d.get(key),str) or not d[key]:raise ValueError('explicit early audit configuration missing '+key)
 lanes=d.get('browser_lanes');audit=d.get('audit_lane')
 if not isinstance(lanes,list) or len(lanes)!=2 or len(set(lanes))!=2 or audit in lanes or any(not isinstance(n,str) or not n.isdecimal() for n in [*lanes,audit]):raise ValueError('two distinct browser lanes and one independent audit lane required')
 if d.get('repair_lane') not in lanes:raise ValueError('repair lane must remain browser-owned until release')
 if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',d['audit_unit']):raise ValueError('invalid normal audit unit')
 locks=d.get('publication_locks')
 if not isinstance(locks,list) or not {'landing.lock','work.lock','landing-tree.lock'}<=set(locks) or any(not isinstance(n,str) or Path(n).name!=n for n in locks):raise ValueError('explicit normal publication and actual lane locks required')
 for lane in d.get('recheck_lanes',[]):
  if 'recheck-'+str(lane)+'.lock' not in locks:raise ValueError('actual audit lane lock omitted')
 if audit not in [str(n) for n in d.get('recheck_lanes',[])]:raise ValueError('selected audit worker lane missing from lock census')
 return d
def _adapter(root,cfg):
 adapter=importlib.import_module(cfg['adapter']).for_root(Path(root))
 for name in ('recovery_leases','prepare_audit_trees','repair_only','publication_idle','audit_worker_argv'):
  if not callable(getattr(adapter,name,None)):raise ValueError('normal site adapter missing '+name)
 return adapter
def git(root,cfg,*args):return subprocess.check_output(['git','-C',str(Path(root)/cfg['repo']),*args],text=True).strip()
def obligation(root,sha):
 latest={}
 for line in (Path(root)/'shared/consolidation-queue.jsonl').read_text().splitlines():
  if not line.strip():continue
  row=json.loads(line)
  if not isinstance(row,dict) or not isinstance(row.get('id'),str):raise ValueError('malformed consolidation queue')
  latest[row['id']]=row
 row=latest.get('debt-final-gate-'+sha)
 if not row or row.get('required') is not True or row.get('status') not in ('queued','running','done'):raise ValueError('required source-bound full final obligation absent')
 if row['status']=='done':
  ev=row.get('evidence')
  if row.get('landed_sha')!=sha or not isinstance(ev,list) or not ev:raise ValueError('final closure missing source/evidence')
  for item in ev:
   if not isinstance(item,str) or not Path(item).is_file() or not Path(item).read_bytes():raise ValueError('final closure evidence unreadable')
 return row
def validate(root,data,source=True):
 cfg=config(root)
 if not isinstance(data,dict) or data.get('version')!=1 or data.get('owner')!='final-gate' or data.get('phase') not in ('armed','active'):raise ValueError('invalid early overlap owner/phase')
 if not re.fullmatch('[a-f0-9]{40}',data.get('sha','')) or any(data.get(k)!=cfg[k] for k in ('browser_lanes','audit_lane','audit_unit')):raise ValueError('source/lane contract differs')
 if not re.fullmatch(re.escape(cfg['job_prefix'])+r'[a-z0-9-]+\.service',data.get('parent_unit','')):raise ValueError('invalid registered final parent')
 obligation(root,data['sha'])
 if source:
  import base_cache,final_browser,gate_order
  base_cache.candidate_identity(data['tree'],data['sha']);final_browser.check_cheap(Path(data['tree']),Path(data['turn_dir']))
  if gate_order.tree_key(data['tree'])!=data['cheap_tree_key']:raise ValueError('cheap source changed')
  subprocess.run(['git','-C',str(Path(root)/cfg['repo']),'merge-base','--is-ancestor',data['sha'],cfg['landing_ref']],check=True,capture_output=True)
 return data
def authorization(root,sha,tree,td=None):
 p=Path(root)/'shared/early-audit-overlap.json'
 if not p.exists():return False
 data=read(p)
 if data.get('browser_supersession') or data.get('phase')=='released' or data.get('browser_retirement',{}).get('phase') in ('prepared','retired'):return False
 data=validate(root,data)
 if data['sha']!=sha or Path(data['tree']).resolve()!=Path(tree).resolve() or (td is not None and Path(data['turn_dir']).resolve()!=Path(td).resolve()):raise ValueError('early overlap source/turn differs')
 return True
def protected(root,source=True):
 p=Path(root)/'shared/early-audit-overlap.json';out={'protected':set(),'errors':[]}
 if not p.exists():return out
 try:
  data=read(p);cfg=config(root);out['protected'].add(cfg['audit_lane'])
  if data.get('phase')=='released':
   import final_browser
   if final_browser.unit_state(cfg['audit_unit'])=='inactive':out['protected'].clear()
   return out
  validate(root,data,source)
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
  if not out['protected']:
   try:out['protected'].update(read(Path(root)/'shared/lane-reservations.json').get('lanes',{}))
   except (OSError,ValueError,TypeError):pass
   if not out['protected']:out['protected'].update(('4','5','7'))
  out['errors'].append(str(exc))
 return out
def work_hold(root):
 p=Path(root)/'shared/early-audit-overlap.json'
 if not p.exists():return False
 try:
  data=read(p)
  if data.get('phase')=='released':return False
  cfg=config(root)
  if data.get('phase') not in ('armed','active'):return True
  return cfg['repair_lane'] in read(Path(root)/'shared/lane-reservations.json').get('lanes',{})
 except (OSError,ValueError,TypeError,AttributeError):return True
def release(root):
 p=Path(root)/'shared/early-audit-overlap.json'
 if not p.exists():return
 data=read(p);cfg=config(root)
 if data.get('phase') not in ('armed','active','released'):raise ValueError('invalid early release')
 reservations=Path(root)/'shared/lane-reservations.json'
 if reservations.exists() and cfg['repair_lane'] in read(reservations).get('lanes',{}):raise ValueError('repair stack still reserved')
 data.update(phase='released',released_ts=time.time());atomic(p,data)
def prepare(root,args):
 import base_cache,final_browser,gate_order
 root=Path(root);cfg=config(root);tree=Path(args.tree).resolve();td=Path(args.turn_dir).resolve()
 base_cache.candidate_identity(tree,args.sha);final_browser.check_cheap(tree,td)
 if not getattr(args,'landing_from',None) and git(root,cfg,'rev-parse',cfg['landing_ref'])!=args.sha:raise ValueError('exact cheap-gated publication required')
 if not (root/'shared/deliberate-pause.json').is_file():raise ValueError('prepare must precede pause lift')
 item=read(root/cfg['campaign_dir']/'state.json')['items']['final-gate']
 if item.get('status')=='done':raise ValueError('full final must remain pending')
 dirs={str(Path(t['dir']).resolve()) for t in item.get('turns',[])}
 if item.get('gate_wait',{}).get('dir'):dirs.add(str(Path(item['gate_wait']['dir']).resolve()))
 if str(td) not in dirs:raise ValueError('unowned final turn')
 marker=root/'shared/early-audit-overlap.json'
 if marker.exists():raise ValueError('retained overlap attempt requires inspection')
 if not re.fullmatch('[a-z0-9-]+',args.parent_step):raise ValueError('invalid final parent step')
 data=dict(version=1,owner='final-gate',phase='armed',sha=args.sha,tree=str(tree),turn_dir=str(td),parent_unit=cfg['job_prefix']+args.parent_step+'.service',browser_lanes=cfg['browser_lanes'],audit_lane=cfg['audit_lane'],audit_unit=cfg['audit_unit'],cheap_tree_key=gate_order.tree_key(tree),created_ts=time.time())
 queue=root/'shared/consolidation-queue.jsonl'
 with (root/'shared/hotspots.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX);old=queue.read_text() if queue.exists() else '';rows=[json.loads(line) for line in old.splitlines() if line.strip()]
  row=dict(id='debt-final-gate-'+args.sha,required=True,status='running',source='campaign-early-final',sha=args.sha,unit=data['parent_unit'],helper_dir=str(td),evidence=[])
  if any(r['id']==row['id'] for r in rows):raise ValueError('retained required obligation already exists')
  tmp=queue.with_name(queue.name+'.tmp')
  with tmp.open('w') as stream:stream.write(old+('' if not old or old.endswith('\n') else '\n')+json.dumps(row)+'\n');stream.flush();os.fsync(stream.fileno())
  os.replace(tmp,queue);fd=os.open(queue.parent,os.O_DIRECTORY);os.fsync(fd);os.close(fd)
 if getattr(args,'landing_from',None):publish(root,args,data)
 atomic(marker,data);return data
def publish(root,args,data):
 import final_browser,base_cache
 root=Path(root);cfg=config(root);adapter=_adapter(root,cfg);old=args.landing_from
 if not re.fullmatch('[a-f0-9]{40}',old):raise ValueError('full expected old landing required')
 with contextlib.ExitStack() as stack:
  for name in cfg['publication_locks']:
   lock=stack.enter_context((root/'shared'/name).open('a'));fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  obligation(root,data['sha']);base_cache.candidate_identity(data['tree'],data['sha']);final_browser.check_cheap(Path(data['tree']),Path(data['turn_dir']))
  if git(root,cfg,'rev-parse',cfg['landing_ref'])!=old:raise ValueError('landing CAS moved')
  subprocess.run(['git','-C',str(root/cfg['repo']),'merge-base','--is-ancestor',old,data['sha']],check=True,capture_output=True)
  if adapter.publication_idle() is not True:raise ValueError('normal publication/writer units live or unknown')
  fr=read(root/'shared/final-pass.json')
  if any(fr.get('windows',{}).values()):raise ValueError('prior audit windows not empty')
  for name in ('stack-hold.json','sweep-hold.json'):
   p=root/'shared'/name
   if p.exists() and float(read(p).get('until',time.time()+1))>time.time():raise ValueError('publication hold active')
  landing=root/cfg['landing_tree']
  def wt(*cmd):return subprocess.check_output(['git','-C',str(landing),*cmd],text=True).strip()
  if wt('symbolic-ref','--short','HEAD')!=cfg['landing_ref'] or wt('rev-parse','HEAD')!=old or wt('status','--porcelain'):raise ValueError('attached landing checkout not clean exact old source')
  main=git(root,cfg,'rev-parse',cfg['debt_ref'])
  if main!=data['sha']:
   if main!=getattr(args,'debt_main_from',None):raise ValueError('debt branch CAS moved')
   if 'branch refs/heads/'+cfg['debt_ref'] in git(root,cfg,'worktree','list','--porcelain').splitlines():raise ValueError('debt branch checked out; move actual clean worktree first')
   subprocess.run(['git','-C',str(root/cfg['repo']),'update-ref','refs/heads/'+cfg['debt_ref'],data['sha'],main],check=True)
  subprocess.run(['git','-C',str(landing),'merge','--ff-only',data['sha']],check=True,capture_output=True)
  if wt('rev-parse','HEAD')!=data['sha'] or wt('status','--porcelain'):raise ValueError('published attached checkout inconsistent')
  atomic(Path(data['turn_dir'])/'early-publication-receipt.json',dict(sha=data['sha'],old_landing=old,old_debt_main=main,ts=time.time(),pending_full_gate=True,locks=cfg['publication_locks'],queue_id='debt-final-gate-'+data['sha']))
def activate(root,*,campaign_locked=False):
 import final_browser
 root=Path(root);cfg=config(root);adapter=_adapter(root,cfg);marker=root/'shared/early-audit-overlap.json'
 with contextlib.ExitStack() as stack:
  if not campaign_locked:
   lock=stack.enter_context((root/cfg['campaign_dir']/'campaign.lock').open('a'));fcntl.flock(lock,fcntl.LOCK_EX)
  data=validate(root,read(marker));state=read(root/cfg['campaign_dir']/'state.json')
  if data['phase']!='armed' or git(root,cfg,'rev-parse',cfg['landing_ref'])!=data['sha']:raise ValueError('armed exact initial landing required')
  lease=read(root/'shared/final-browser-leases.json')
  if any(lease.get(k)!=data[k] for k in ('sha','tree','turn_dir','parent_unit')) or set(lease.get('lanes',{}))!=set(cfg['browser_lanes']):raise ValueError('actual exact two-lane browser lease required')
  proof=final_browser.protected(root,state)
  if proof['errors'] or proof['protected']!=set(cfg['browser_lanes']):raise ValueError('browser ownership unknown')
  registered=[read(p) for p in (Path(data['turn_dir'])/'jobs').glob('*.json')]
  for unit in (data['parent_unit'],*lease['lanes'].values()):
   if not any(row.get('unit')==unit and Path(row.get('turn_dir','')).resolve()==Path(data['turn_dir']).resolve() for row in registered) or final_browser.unit_state(unit)!='active':raise ValueError('registered parent and both shard jobs must be live')
  idle=cfg.get('audit_idle_units')
  if not isinstance(idle,list) or cfg['audit_unit'] not in idle:raise ValueError('explicit selected audit stack/worker/supervisor census required')
  if any(final_browser.unit_state(unit)!='inactive' for unit in idle):raise ValueError('selected audit lane live or unknown')
  ready=lease.get('readiness')
  if not isinstance(ready,dict) or set(ready)!=set(lease['lanes']):raise ValueError('both browser stacks require completed warmup receipts')
  for lane,path in ready.items():
   receipt_path=Path(path).resolve()
   if not receipt_path.is_relative_to(Path(data['turn_dir']).resolve()):raise ValueError('browser readiness receipt outside owned turn')
   receipt=read(receipt_path)
   if receipt.get('ready') is not True or any(receipt.get(k)!=v for k,v in {'sha':data['sha'],'tree':data['tree'],'lane':lane,'parent_unit':data['parent_unit'],'unit':lease['lanes'][lane]}.items()):raise ValueError('browser readiness source/owner differs')
   if not isinstance(receipt.get('prepared_ts'),(int,float)):raise ValueError('browser preparation timestamp missing')
   final_browser.stack_ready(root,lane,Path(data['tree']),data['sha'])
  if final_browser.available_memory_mb()<6500:raise ValueError('below audit stack warmup floor')
  if adapter.repair_only() is not True or read(root/'shared/final-pass.json').get('mode')!='rounds':raise ValueError('normal repair-only rounds required')
  recovery=adapter.recovery_leases();reservations=read(root/'shared/lane-reservations.json');lanes=reservations['lanes']
  if recovery['errors'] or not set(recovery['active'])<=set(lanes) or not set([*cfg['browser_lanes'],cfg['audit_lane']])<=set(lanes):raise ValueError('recovery/reservation census unknown')
  if lanes[cfg['audit_lane']].get('owner') not in ('debt','debt agents','debt-campaign','campaign'):raise ValueError('selected audit lane foreign-owned')
  ok,why=adapter.prepare_audit_trees(state,{})
  if not ok:raise ValueError('normal audit trees wait: '+str(why))
  pause=root/'shared/deliberate-pause.json';read(pause);backup=root/'shared/deploy-backups'/('early-audit-overlap-'+str(time.time_ns()));backup.mkdir(parents=True)
  import lane_handoff
  with lane_handoff.idle_lane_lock(root,cfg['audit_lane']):
   if read(root/'shared/lane-reservations.json')!=reservations:raise ValueError('reservations moved during preparation')
   (backup/'lane-reservations.json').write_bytes((root/'shared/lane-reservations.json').read_bytes());(backup/'deliberate-pause.json').write_bytes(pause.read_bytes())
   atomic(root/'shared/reverify-held.json',dict(ts=time.time(),tip=data['sha'],by='explicit early overlap authorization',resample_carried=0))
   data.update(phase='active',activated_ts=time.time(),backup=str(backup));atomic(marker,data)
   atomic(root/'shared/lane-reservations.json',dict(reservations,lanes={k:v for k,v in lanes.items() if k!=cfg['audit_lane']}));os.replace(pause,backup/'deliberate-pause.lifted.json')
  host=os.environ.get('AUDIT_HOST_MANAGER','');command=['systemd-run','--user']+(['--machine='+host] if host else [])+['--unit='+cfg['audit_unit'].removesuffix('.service'),'--collect','-p','MemoryMax=4G','-p','RuntimeMaxSec=21600','-p','Nice=5','python3',str(Path(__file__)), '--root',str(root),'worker']
  if subprocess.run(command,capture_output=True,text=True).returncode:raise ValueError('normal selected audit worker launch failed; pending ownership retained')
 return data
def drive(root,*,dry=False,campaign_locked=False):
 marker=Path(root)/'shared/early-audit-overlap.json'
 if not marker.exists():return None
 try:
  data=read(marker)
  if not isinstance(data,dict):raise ValueError('malformed early marker')
  if data.get('phase')=='released':return {'phase':'released','why':'normal resume released repair stack'}
  validate(root,data,source=False)
  if data['phase']=='armed':
   if dry:return {'phase':'armed','why':'dry run; admission not executed'}
   activate(root,campaign_locked=campaign_locked)
  import final_browser
  cfg=config(root)
  if not dry and data['phase']=='active':
   if cfg.get('result_stream_unit'):ensure_stream(root,cfg)
   if cfg.get('retire_failed_browser_resources') is True:
    if data.get('browser_supersession'):
     import final_supersession
     final_supersession.selected(root,data,cfg)
     return {'phase':'pending-corrected-final','why':'sealed partial predecessor; pending required corrected full'}
    import early_resources
    if data.get('browser_recovery_request'):
     import final_partial
     data=final_partial.publish(root,data,campaign_locked=campaign_locked)
    if data.get('browser_recovery_request') and not data.get('browser_reconciliation'):
     import final_reconciliation
     jobs=[read(path) for path in (Path(data['turn_dir'])/'jobs').glob('*.json')]
     if jobs and all(final_browser.unit_state(job['unit'])=='inactive' for job in jobs):
      with (Path(root)/'shared/final-browser-leases.lock').open('a') as lock:
       fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
       data=final_reconciliation.publish(root,data,cfg,data['browser_recovery_request'],campaign_locked=campaign_locked,lease_locked=True)
    early_resources.retire(root,data,cfg,_adapter(root,cfg).recovery_leases,campaign_locked=campaign_locked)
  live=final_browser.unit_state(cfg['audit_unit'])
  return {'phase':'active' if live=='active' else 'not-ready','why':'normal audit worker census: '+live}
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:return {'phase':'not-ready','why':str(exc)[:400]}
def ensure_stream(root,cfg):
 import final_browser
 unit=cfg['result_stream_unit']
 if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',unit):raise ValueError('invalid declared result stream unit')
 state=final_browser.unit_state(unit)
 if state=='active':return
 if state!='inactive':raise ValueError('result stream census unknown')
 host=os.environ.get('AUDIT_HOST_MANAGER','')
 cmd=['systemd-run','--user']+(['--machine='+host] if host else [])+['--unit='+unit.removesuffix('.service'),'--collect','-p','MemoryMax=900M','-p','RuntimeMaxSec=21600','python3',str(Path(__file__).with_name('early_stream.py')),str(root)]
 if subprocess.run(cmd,capture_output=True,text=True).returncode:raise ValueError('result stream launch failed')

def worker(root):
 root=Path(root);cfg=config(root);adapter=_adapter(root,cfg);until=time.time()+21000
 while time.time()<until:
  data=read(root/'shared/early-audit-overlap.json')
  if data.get('phase')!='active':return
  validate(root,data)
  if (root/'shared/deliberate-pause.json').exists() or cfg['audit_lane'] in read(root/'shared/lane-reservations.json').get('lanes',{}):raise ValueError('pause or selected lane ownership restored')
  argv=adapter.audit_worker_argv(cfg['audit_lane'])
  if not isinstance(argv,list) or not argv or any(not isinstance(x,str) for x in argv):raise ValueError('explicit normal single-lane audit argv required')
  subprocess.run(argv,check=True);time.sleep(20)
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--root',default=os.environ.get('AUDIT_RUNNER_ROOT','.'));commands=parser.add_subparsers(dest='cmd',required=True)
 p=commands.add_parser('prepare');p.add_argument('--sha',required=True);p.add_argument('--tree',required=True);p.add_argument('--turn-dir',required=True);p.add_argument('--parent-step',required=True);p.add_argument('--landing-from');p.add_argument('--debt-main-from')
 commands.add_parser('activate');commands.add_parser('worker');args=parser.parse_args()
 if args.cmd=='worker':worker(args.root)
 else:print(json.dumps(prepare(args.root,args) if args.cmd=='prepare' else activate(args.root),indent=1))
if __name__=='__main__':
 try:main()
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:raise SystemExit('early overlap refused: '+str(exc))
