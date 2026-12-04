"""Seal an explicitly superseded partial native census; retain every final obligation.

This is a failed/incomplete predecessor, never final completion or PASS. The
source-bound pending lane5 owner prevents audit admission until corrected-final
ownership transfers under the same final-lease lock. Native evidence is immutable.
"""
import time,re
from pathlib import Path
import unit_content as U

def classify(expected,observed):
 import gate_compare as G
 U.require(set(observed)<=set(expected),'native census has foreign identities')
 U.require(all(v in G.PASS|G.BAD|G.SKIP for v in observed.values()),'unknown native status')
 bad=sorted(i for i,v in observed.items() if v in G.BAD)
 skips=sorted(i for i,v in observed.items() if expected[i]=='passed' and v in G.SKIP)
 missing=sorted(set(expected)-set(observed))
 required={i:dict(expected_status=expected[i],native_status=observed.get(i,'unreported'),reason='native failure' if i in bad else 'unexpected positive skip' if i in skips else 'unreported') for i in sorted(set(bad)|set(skips)|{i for i in missing if expected[i]=='passed'})}
 return dict(expected_ids=sorted(expected),census_ids=sorted(expected),observed_ids=sorted(observed),unreported_ids=missing,known_bad=bad,positive_skips=skips,expected_statuses=expected,positive_required_test_ids=required)

def inspect(root,data,cfg):
 import early_audit as E,final_browser as F,base_cache as B,gate_compare as G,final_reconciliation as Q,final_partial as P
 root=Path(root).resolve();site=E.config(root);settled,pending=site['browser_lanes'];d=E.validate(root,data);td=Path(d['turn_dir']).resolve();lease=U.read(root/'shared/final-browser-leases.json')
 U.require(d.get('phase')=='active' and E.obligation(root,d['sha'])['status']!='done','pending active predecessor required')
 U.require(all(lease.get(k)==d.get(k) for k in ('sha','tree','turn_dir','parent_unit')) and set(lease['lanes'])=={settled,pending},'predecessor lease differs')
 U.require(settled in P.released(root,d),'settled lane4 proof required')
 request=d['browser_supersession_request'];authority=U.read(U.checked_artifact(request['authority']));journal=U.read(U.checked_artifact(request['journal']))
 U.require(authority.get('owner_authorized') is True and authority.get('sha')==d['sha'] and authority.get('never_old_complete') is True,'explicit source-bound supersession authority missing')
 jobs=Q.inactive_jobs(td,F);unit=request['unit'];U.require(unit in jobs and authority.get('unit')==unit,'stopped collector owner differs')
 U.require(any(r.get('unit')==unit and r.get('lane')==pending and r.get('source')==d['sha'] for r in lease.get('recovery_jobs',[])),'stopped collector registration differs')
 proof=[request['authority'],request['journal']];stopped=jobs[unit];start=float(stopped['started']);events=[(int(r['__REALTIME_TIMESTAMP'])/1e6,r.get('message','')) for r in journal.get(unit,{}).get('rows',[])]
 U.require(any(abs(ts-start)<5 and m.startswith('Started '+unit) for ts,m in events),'stopped collector journal start differs')
 U.require(any(ts>=float(authority['ts']) and m.startswith('Stopped '+unit) for ts,m in events),'explicit stopped collector terminal proof missing')
 U.require(F.unit_state(site['browser_stack_units'][pending])=='inactive' and not (root/'lanes'/pending/'debt-saved').exists(),'old lane5 stack not restored/inactive')
 state=U.read(root/'debt-campaign/state.json')['items']['final-gate']
 for turn in state.get('turns',[]):
  U.require(turn.get('outcome')!='running','final owner model still running')
  if turn.get('unit'):
   model=turn['unit'];model=model if model.endswith('.service') else model+'.service'
   if F.unit_state(model)!='inactive':
    import corrected_prepublication as C
    U.require(C.initial_native_owner(root,d,turn,model,F.unit_state),'final owner model live/unknown')
 directory=Path(lease['readiness'][settled]).resolve().parent;U.require(directory.is_relative_to(td) and directory==Path(lease['readiness'][pending]).resolve().parent,'foreign native plan')
 plan_path=directory/'plan.json';fresh_path=directory/'fresh-list.json';plan=U.read(plan_path);expected=F.census(U.read(fresh_path));groups=plan['files'];files=[f for g in groups.values() for f in g]
 U.require(all(plan.get(k)==lease.get(k) for k in ('sha','tree','turn_dir','parent_unit','lanes')) and plan.get('expected_cases')==len(expected) and set(groups)=={settled,pending} and len(files)==len(set(files)),'original full selection differs')
 fp=B.fingerprint('playwright',Path(d['tree']));proof.extend([U.artifact(plan_path),U.artifact(fresh_path)]);merged={};reports={}
 for lane in (settled,pending):
  selected=lease['lanes'][lane] if lane==settled else unit;report=directory/('lane'+settled+'-results.json') if lane==settled else Path(request['report']).resolve();U.require(report.is_relative_to(td),'foreign native report')
  meta_path=Path(str(report)+'.meta.json');meta=U.read(meta_path);U.require(meta.get('sha')==d['sha'] and meta.get('fingerprint')==fp and meta.get('source') in ('live','mixed','cache'),'native source/fingerprint differs')
  result=G.load(report)
  if lane==settled:U.require(meta.get('complete') is True and Q.terminal(jobs[selected],td)[1]==0,'settled shard incomplete')
  else:
   U.require(meta.get('complete') is False and not meta.get('runner_error') and result.pop('(report errors)',None)=='error','retained partial checkpoint sentinel differs')
   U.require(meta.get('completed_batches')==authority.get('completed_batches'),'partial checkpoint changed')
  for identity,status in result.items():
   U.require(identity in expected and identity not in merged and F.SPEC_ROOT+identity.split('::',1)[0] in groups[lane],'foreign/duplicate native identity')
   merged[identity]=status
  log=Path(jobs[selected]['log']).resolve();U.require(log.is_relative_to(td),'foreign collector log');reports[lane]=dict(unit=selected,report=U.artifact(report),metadata=U.artifact(meta_path),log=U.artifact(log));proof.extend(reports[lane][k] for k in ('report','metadata','log'))
  U.require(len({i.split('::',1)[0] for i in result})==meta.get('specs') if lane==settled else len({i.split('::',1)[0] for i in result})==meta.get('hits',0)+meta.get('ran_missing',0),'checkpoint native file census differs')
 old5=directory/('lane'+pending+'-results.json');oldmeta=Path(str(old5)+'.meta.json');old=U.read(oldmeta);U.require(old.get('sha')==d['sha'] and old.get('fingerprint')==fp,'original failed source differs');proof.extend([U.artifact(old5),U.artifact(oldmeta)])
 proof.extend(Q.failed_original(jobs[lease['lanes'][pending]],d['browser_recovery_request']['replacements'][pending]['journal'],td,old))
 for path in (td/'jobs').glob('*.json'):
  row=U.read(path);proof.append(U.artifact(path))
  if row['unit'] not in (unit,lease['lanes'][pending]):proof.append(U.artifact(Q.terminal(row,td)[0]))
 U.require(Q.terminal(jobs[d['parent_unit']],td)[1]!=0,'successful predecessor follows normal completion')
 result=dict(schema=1,mode='superseded-partial',sha=d['sha'],tree=d['tree'],turn_dir=str(td),parent_unit=d['parent_unit'],fingerprint=fp,original_plan=U.artifact(plan_path),fresh_list=U.artifact(fresh_path),reports=reports,proof=proof,complete=False,native_complete=False,fresh_gate_pass=False,required_final_pending=True,pending_checkpoint_sentinel={'identity':'(report errors)','status':'error','meaning':'incomplete native checkpoint; retained in raw report'})
 result.update(classify(expected,merged));return result

def selected(root,data,cfg):
 current=U.read(Path(root)/'shared/final-browser-leases.json')
 if current.get('sha')!=data.get('sha'):
  import corrected_prepublication as P
  return P.retained_predecessor(root,data)
 manifest=U.read(U.checked_artifact(data['browser_supersession']));fresh=inspect(root,data,cfg)
 U.require(all(manifest.get(k)==v for k,v in fresh.items()),'sealed supersession proof changed')
 for proof in manifest['proof']:
  if proof.get('retained_original_failed_log'):
   import hashlib
   p=Path(proof['path']);U.require(p.stat().st_size==proof['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==proof['sha256'],'failed original log changed')
  else:U.checked_artifact(proof)
 return manifest

def pending(root,data,lease,cfg):
 import early_audit as E
 pending=E.config(root)['browser_lanes'][1]
 p=data.get('pending_corrected_final');U.require(isinstance(p,dict) and p.get('schema')==1 and p.get('lane')==pending and p.get('status')=='pending' and p.get('predecessor_sha')==lease.get('sha')==data.get('sha') and p.get('proof')==data.get('browser_supersession'),'pending corrected full ownership differs')
 selected(root,data,cfg);reservation=U.read(Path(root)/'shared/lane-reservations.json')['lanes'][pending];U.require(reservation.get('owner') in ('debt','debt agents','debt-campaign','campaign'),'pending final reservation missing/foreign');return True

def publish(root,data,cfg,*,campaign_locked=False,lease_locked=False):
 import early_audit as E
 U.require(campaign_locked is True and lease_locked is True,'serialized campaign and final lease ownership required');root=Path(root);manifest=inspect(root,data,cfg);U.require(inspect(root,data,cfg)==manifest,'supersession changed before publication')
 directory=Path(data['turn_dir'])/('superseded-partial-'+str(time.time_ns()));directory.mkdir();U.atomic(directory/'manifest.json',manifest);artifact=U.artifact(directory/'manifest.json');marker=root/'shared/early-audit-overlap.json';U.require(U.read(marker)==data,'marker ownership moved')
 updated=dict(data,browser_supersession=artifact,pending_corrected_final=dict(schema=1,lane=E.config(root)['browser_lanes'][1],predecessor_sha=data['sha'],status='pending',full_census=manifest['fresh_list'],proof=artifact));E.atomic(marker,updated);return updated
