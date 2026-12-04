import copy,json,tempfile,time
import settled_lane as S,efficiency as Q
from pathlib import Path
from unittest.mock import patch
import final_partial as P,early_audit as E,final_browser as F,base_cache as B

def scenario(bad=None):
 with tempfile.TemporaryDirectory() as temp:
  root=Path(temp);sh=root/'shared';sh.mkdir();td=root/'turn';(td/'jobs').mkdir(parents=True);native=td/'native';native.mkdir();(root/'debt-campaign').mkdir();(root/'lanes/4').mkdir(parents=True)
  def put(p,d):p.write_text(json.dumps(d))
  sha='a'*40;parent='debt-job-final-gate-parent.service';child='debt-job-final-gate-four.service';five='debt-job-final-gate-five.service';new='debt-job-final-gate-recovery.service'
  d=dict(phase='active',sha=sha,tree=str(root/'tree'),turn_dir=str(td),parent_unit=parent,browser_recovery_request=dict(schema=1,replacements={}))
  put(sh/'early-audit-overlap.json',d);(sh/'consolidation-queue.jsonl').write_text(json.dumps(dict(id='debt-final-gate-'+sha,required=True,status='running'))+'\n');queue=(sh/'consolidation-queue.jsonl').read_bytes()
  lease=dict(d,owner='final-gate',lanes={'4':child,'5':five},readiness={n:str(native/('ready'+n+'.json')) for n in ['4','5']},recovery_jobs=[dict(unit=new,lane='5',source=sha,original_unit=five)]);put(sh/'final-browser-leases.json',lease)
  for i,unit in enumerate([parent,child,new]):
   log=td/(str(i)+'.log');log.write_text('EXIT='+('1' if unit==parent else '0')+'\n');put(td/'jobs'/(str(i)+'.json'),dict(unit=unit,turn_dir=str(td),log=str(log)))
  put(root/'debt-campaign/state.json',dict(items={'final-gate':dict(turns=[dict(unit='mvpvu-debt-turn-final-gate-20',outcome='waiting',lane='4')])}));put(sh/'final-recheck.json',dict(windows={'7':['case']}))
  reservations=dict(lanes={n:dict(owner='debt agents') for n in ['2','3','4','5']});put(sh/'lane-reservations.json',reservations);before=(sh/'lane-reservations.json').read_bytes()
  listed=dict(suites=[dict(specs=[dict(file=name,title='case',tests=[dict(projectName='',expectedStatus='passed')]) for name in ['a.ts','b.ts']])]);expected=F.census(listed);put(native/'fresh-list.json',listed)
  plan={k:lease[k] for k in ['sha','tree','turn_dir','parent_unit','lanes']};plan.update(expected_cases=2,files={'4':['e2e/safety-net/specs/a.ts'],'5':['e2e/safety-net/specs/b.ts']});put(native/'plan.json',plan)
  report=native/'lane4-results.json';put(report,{next(iter(expected)):'skipped' if bad=='positive-skip' else 'failed'});meta=dict(sha=sha,fingerprint='fp',complete=True,ts=time.time()-180);put(Path(str(report)+'.meta.json'),meta)
  if bad=='partial':meta['complete']=False;put(Path(str(report)+'.meta.json'),meta)
  if bad=='source':meta['sha']='b'*40;put(Path(str(report)+'.meta.json'),meta)
  if bad=='missing':put(report,{})
  if bad=='foreign-owner':reservations['lanes']['4']['owner']='foreign';put(sh/'lane-reservations.json',reservations);before=(sh/'lane-reservations.json').read_bytes()
  def state(unit):
   if unit==new:return 'active'
   if bad=='live-model' and unit.startswith('mvpvu-debt-turn-'):return 'active'
   if bad=='unknown-child' and unit==child:return 'unknown'
   if bad=='live-stack' and unit=='mvpvu-audit-1128-lane@4.service':return 'active'
   return 'inactive'
  with patch.object(P,'cfg',return_value=dict(browser_lanes=['4','5'],job_prefix='debt-job-final-gate-',model_prefix='mvpvu-debt-turn-final-gate-',campaign_dir='debt-campaign',browser_stack_units={'4':'mvpvu-audit-1128-lane@4.service','5':'mvpvu-audit-1128-lane@5.service'},normal_gate_units=['mvpvu-audit-1128-autoland.service','mvpvu-audit-1128-autoland2.service'])),patch.object(E,'validate',side_effect=lambda root,data,**kw:data),patch.object(F,'unit_state',side_effect=state),patch.object(B,'fingerprint',return_value='fp'),patch.object(P,'recovery_leases',return_value=dict(protected={'2','3'},errors=[])):
   try:updated=P.publish(root,d,campaign_locked=True)
   except (ValueError,OSError,KeyError):
    assert bad not in (None,'positive-skip');assert (sh/'lane-reservations.json').read_bytes()==before;return
   assert bad in (None,'positive-skip');assert P.released(root,updated)=={'4'}
   assert set(P.U.read(sh/'lane-reservations.json')['lanes'])=={'2','3','5'}
   assert (sh/'consolidation-queue.jsonl').read_bytes()==queue and P.U.read(sh/'final-browser-leases.json')==lease
   assert P.U.read(Path(updated['browser_partial_releases']['4']['path']))['positive_skips']==int(bad=='positive-skip')
   assert P.publish(root,updated,campaign_locked=True)==updated,'idempotence'
   archive=Path(updated['browser_partial_releases']['4']['path']).parent
   event=dict(receipt=updated['browser_partial_releases']['4'],reservations=P.U.artifact(archive/'reservations.json'),observed_ts=time.time())
   (sh/'settled-lane-hold-events.jsonl').write_text(json.dumps(event)+'\n')
   assert len(S.collect(root,time.time()-3600,time.time()))==1,'sealed settled hold diagnostic missed'
   data=dict(turns=[],chunks=[],ledger=[],logs=[],capacity=[],engine=[],lanes={},settled_lane_holds=S.collect(root,time.time()-3600,time.time()))
   assert any('SETTLED_LANE_HOLD' in flag for flag in Q.analyze(data,3600,time.time())['flags']),'settled lane hold FLAG missed'
   put(report,{next(iter(expected)):'passed'})
   try:P.released(root,updated)
   except ValueError:pass
   else:raise AssertionError('tampered raw report admitted')
   assert not S.collect(root,time.time()-3600,time.time()),'tampered settled hold flagged'
for bad in [None,'positive-skip','partial','source','missing','foreign-owner','live-model','unknown-child','live-stack']:scenario(bad)
print('settled shard release: PASS (complete disjoint exact-source proof, inactive producer/model/stack, independent live5 preserved, queue/raw retention, positive-skip unresolved, idempotence/tamper/foreign/partial negatives)')
