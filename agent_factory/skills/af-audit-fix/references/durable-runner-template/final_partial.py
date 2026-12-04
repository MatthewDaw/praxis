"""Release an independently settled frozen shard without closing its full gate.

Only the sealed original shard is retired. Other registered collectors remain
protected; subsequent ordinary repair jobs may use the released lane. Native
reports, the original lease/plan and every required final obligation survive.
"""
import contextlib,fcntl,json,re,time
from pathlib import Path
import unit_content as U

def cfg(root):
 import early_audit as E
 return E.config(root)

def recovery_leases(root,c):
 import early_audit as E
 return E._adapter(root,c).recovery_leases()

def terminal(job,td):
 path=Path(job['log']).resolve();U.require(path.is_relative_to(td),'foreign shard log')
 match=re.search(r'\n?EXIT=(\d+)\s*$',path.read_text());U.require(match,'missing terminal shard receipt');return path,int(match[1])

def inspect(root,data,lane='4',*,admission=False):
 import early_audit as E,final_browser as F,base_cache as B,gate_compare as G
 root=Path(root).resolve();c=cfg(root);wanted=set(c['browser_lanes']);d=E.validate(root,data);td=Path(d['turn_dir']).resolve();lease=U.read(root/'shared/final-browser-leases.json')
 U.require(len(wanted)==2 and lane==c['browser_lanes'][0] and d.get('phase')=='active' and 'browser_recovery_request' in d,'explicit active recovery handoff required')
 U.require(E.obligation(root,d['sha'])['status']!='done','required full final no longer pending')
 U.require(all(lease.get(k)==d.get(k) for k in ('sha','tree','turn_dir','parent_unit')) and set(lease['lanes'])==wanted,'frozen lease differs')
 jobs={}
 for p in (td/'jobs').glob('*.json'):
  row=U.read(p);unit=row.get('unit');U.require(unit not in jobs and Path(row.get('turn_dir','')).resolve()==td and re.fullmatch(re.escape(c['job_prefix'])+r'[a-z0-9-]+\.service',unit or ''),'foreign/duplicate registration');jobs[unit]=(row,p)
 selected=[lease['parent_unit'],lease['lanes'][lane]]+[x['unit'] for x in lease.get('recovery_jobs',[]) if x.get('lane')==lane]
 proof=[]
 for unit in selected:
  U.require(unit in jobs and F.unit_state(unit)=='inactive','settled shard producer live or unknown')
  log,rc=terminal(jobs[unit][0],td);U.require(rc==0 if unit!=lease['parent_unit'] else rc!=0,'settled shard terminal result differs');proof.extend([U.artifact(log),U.artifact(jobs[unit][1])])
 directory=Path(lease['readiness'][lane]).resolve().parent;U.require(directory.is_relative_to(td),'foreign native plan')
 plan_path=directory/'plan.json';fresh_path=directory/'fresh-list.json';plan=U.read(plan_path);expected=F.census(U.read(fresh_path))
 U.require(all(plan.get(k)==lease.get(k) for k in ('sha','tree','turn_dir','parent_unit','lanes')) and plan.get('expected_cases')==len(expected),'native plan differs')
 groups=plan['files'];files=[f for group in groups.values() for f in group];U.require(set(groups)==wanted and len(files)==len(set(files)),'overlapping file assignment')
 report_path=directory/('lane'+lane+'-results.json');meta_path=Path(str(report_path)+'.meta.json');meta=U.read(meta_path)
 U.require(meta.get('complete') is True and meta.get('sha')==d['sha'] and meta.get('fingerprint')==B.fingerprint('playwright',Path(d['tree'])),'incomplete/source-drifted shard')
 report=G.load(report_path);selected_ids={i for i in expected if F.SPEC_ROOT+i.split('::',1)[0] in groups[lane]}
 U.require(set(report)==selected_ids and all(v in G.PASS|G.BAD|G.SKIP for v in report.values()),'settled native census missing/extra/unknown')
 proof.extend(U.artifact(p) for p in [plan_path,fresh_path,report_path,meta_path])
 if admission:
  state=U.read(root/c['campaign_dir']/'state.json')['items']['final-gate']
  U.require(not any(t.get('outcome')=='running' for t in state.get('turns',[])),'final owner model still running')
  for turn in state.get('turns',[]):
   if str(turn.get('lane'))==lane and turn.get('unit'):
    unit=turn['unit'];unit=unit if unit.endswith('.service') else unit+'.service';U.require(unit.startswith(c['model_prefix']) and F.unit_state(unit)=='inactive','settled lane owner model live/unknown')
  U.require(F.unit_state(c['browser_stack_units'][lane])=='inactive' and not (root/'lanes'/lane/'debt-saved').exists(),'settled shard stack not restored/inactive')
  for unit in c['normal_gate_units']:
   U.require(F.unit_state(unit)=='inactive','normal gate live/unknown')
  windows=U.read(root/'shared/final-recheck.json').get('windows',{});U.require(lane not in windows,'settled lane audit window live')
  owners=recovery_leases(root,c);U.require(not owners.get('errors') and lane not in owners.get('protected',owners.get('active',{})),'foreign recovery owner')
 return dict(schema=1,lane=lane,sha=d['sha'],tree=d['tree'],turn_dir=str(td),parent_unit=d['parent_unit'],unit=lease['lanes'][lane],cases=len(report),failed=sum(v in G.BAD for v in report.values()),positive_skips=sum(expected[i]=='passed' and v in G.SKIP for i,v in report.items()),proof=proof,required_final_pending=True,fresh_gate_pass=False)

def released(root,data):
 result=set()
 for lane,artifact in data.get('browser_partial_releases',{}).items():
  receipt=U.read(U.checked_artifact(artifact));U.require(receipt==inspect(root,data,lane),'settled shard seal/source changed')
  for proof in receipt['proof']:U.checked_artifact(proof)
  result.add(lane)
 return result

def publish(root,data,*,campaign_locked=False):
 import early_audit as E
 U.require(campaign_locked is True,'normal campaign serialization required');root=Path(root).resolve();lane=cfg(root)['browser_lanes'][0];marker=root/'shared/early-audit-overlap.json';reservations=root/'shared/lane-reservations.json'
 settled=lane in released(root,data)
 with contextlib.ExitStack() as stack:
  for name in ['final-browser-leases.lock','work.lock','land.lock','final.lock']:
   lock=stack.enter_context((root/'shared'/name).open('a'));fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  U.require(U.read(marker)==data,'overlap ownership moved');receipt=inspect(root,data,lane,admission=not settled);old=U.read(reservations)
  U.require((lane not in old['lanes'] and settled) or old['lanes'].get(lane,{}).get('owner') in ('debt','debt agents','debt-campaign','campaign'),'settled lane reservation foreign/missing')
  if settled:
   E.atomic(reservations,dict(old,lanes={n:row for n,row in old['lanes'].items() if n!=lane}));return data
  backup=root/'shared/deploy-backups'/('settled-shard4-'+str(time.time_ns()));backup.mkdir(parents=True)
  for name,path in [('marker.json',marker),('reservations.json',reservations)]: (backup/name).write_bytes(path.read_bytes())
  U.atomic(backup/'partial-release4.json',receipt)
  event=dict(receipt=U.artifact(backup/'partial-release4.json'),reservations=U.artifact(backup/'reservations.json'),observed_ts=time.time())
  with (root/'shared/settled-lane-hold-events.jsonl').open('a') as stream:stream.write(json.dumps(event)+'\n');stream.flush()
  updated=dict(data,browser_partial_releases={lane:U.artifact(backup/'partial-release4.json')})
  E.atomic(marker,updated) # guard/proof first, reservation second; retry is safe
  E.atomic(reservations,dict(old,lanes={n:row for n,row in old['lanes'].items() if n!=lane}))
  return updated
