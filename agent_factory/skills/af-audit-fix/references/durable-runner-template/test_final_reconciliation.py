import json,tempfile,sys,importlib.util
from pathlib import Path
from unittest.mock import patch
import final_reconciliation as Q,early_resources as R,early_audit as E,final_browser as F,base_cache as B,gate_compare as G
if '--old-module' in sys.argv:
 spec=importlib.util.spec_from_file_location('old_resource_control',Path(__file__).with_name('before-early_resources.py'));R=importlib.util.module_from_spec(spec);spec.loader.exec_module(R)

def scenario(bad=None):
 with tempfile.TemporaryDirectory() as temp:
  root=Path(temp);sh=root/'shared';sh.mkdir();td=root/'turn';(td/'jobs').mkdir(parents=True);run=td/'native';run.mkdir();(root/'campaign').mkdir();(sh/'ops-notes.md').write_text('')
  def put(p,d):p.write_text(json.dumps(d))
  sha='a'*40;units={'4':'job-final-four.service','5':'job-final-five.service'};parent='job-final-parent.service';new='job-final-recovery.service'
  d=dict(phase='active',sha=sha,tree=str(root/'tree'),turn_dir=str(td),parent_unit=parent,browser_lanes=['4','5'],audit_unit='audit7.service');put(sh/'early-audit-overlap.json',d)
  queue=dict(id='debt-final-gate-'+sha,required=True,status='running');(sh/'consolidation-queue.jsonl').write_text(json.dumps(queue)+'\n');qbefore=(sh/'consolidation-queue.jsonl').read_bytes()
  reservations={'lanes':{n:{'owner':'debt agents'} for n in ['2','3','4','5','8']}};put(sh/'lane-reservations.json',reservations);before=(sh/'lane-reservations.json').read_bytes()
  lease=dict(d,owner='final-gate',lanes=units,readiness={n:str(run/('ready'+n+'.json')) for n in units},recovery_jobs=[dict(unit=new,source=sha,lane='5',original_unit=units['5'])]);put(sh/'final-browser-leases.json',lease)
  for i,unit in enumerate([parent,*units.values(),new]):
   log=td/(str(i)+'.log');log.write_text('' if unit==units['5'] else 'collector terminal\nEXIT='+('1' if unit==parent else '0')+'\n');put(td/'jobs'/(str(i)+'.json'),dict(unit=unit,turn_dir=str(td),log=str(log),started=1000))
  put(root/'campaign/state.json',{'items':{'final-gate':{'turns':[{'unit':'owner-final-1','outcome':'waiting'}]}}})
  listed={'suites':[{'title':'','specs':[{'file':name,'title':'case','tests':[{'projectName':'desktop','expectedStatus':'passed'}]} for name in ['a.spec.ts','b.spec.ts']]}]};put(run/'fresh-list.json',listed);expected=F.census(listed);keys=list(expected)
  plan={k:lease[k] for k in ('sha','tree','turn_dir','parent_unit','lanes')};plan.update(files={'4':['e2e/safety-net/specs/a.spec.ts'],'5':['e2e/safety-net/specs/b.spec.ts']},expected_cases=2);put(run/'plan.json',plan)
  for n,key in zip(units,expected):
   p=run/('lane'+n+'-results.json');put(p,{key:'passed' if n=='4' else 'failed'});put(Path(str(p)+'.meta.json'),dict(sha=sha,fingerprint='fp',source='live',complete=n=='4',ts=1050))
  result=td/'recovered.json';put(result,{keys[1]:'skipped' if bad=='positive-skip' else 'failed'});put(Path(str(result)+'.meta.json'),dict(sha=sha,fingerprint='fp',complete=True,source='mixed'))
  journal=root/'journal.json';put(journal,{units['5']:{'rows':[dict(__REALTIME_TIMESTAMP='1000000000',message='Started '+units['5']+' - collector'),dict(__REALTIME_TIMESTAMP='1100000000',message=units['5']+": Failed with result 'oom-kill'.")]}})
  request=dict(schema=1,replacements={'5':dict(unit=new,report=str(result),journal=Q.U.artifact(journal))});d['browser_recovery_request']=request;put(sh/'early-audit-overlap.json',d)
  cfg=dict(browser_lanes=['4','5'],campaign_dir='campaign',job_prefix='job-final-',model_prefix='owner-final-',browser_stack_units={'4':'audit-lane4.service','5':'audit-lane5.service'},normal_gate_units=['audit-gate.service'])
  def state(unit):return 'active' if bad=='live-recovery' and unit==new else 'unknown' if bad=='unknown-owner' and unit==units['5'] else 'inactive'
  if bad=='unselected-no-terminal':
   log=td/'incomplete-attempt.log';log.write_text('no terminal receipt');put(td/'jobs/extra.json',dict(unit='job-final-earlier.service',turn_dir=str(td),log=str(log),started=1000))
  if bad=='missing':put(result,{})
  if bad=='foreign-meta':put(Path(str(result)+'.meta.json'),dict(sha='b'*40,fingerprint='fp',source='mixed',complete=True))
  if bad=='partial':put(Path(str(result)+'.meta.json'),dict(sha=sha,fingerprint='fp',source='mixed',complete=False))
  if bad=='no-OOM':put(journal,{units['5']:{'rows':[]}});request['replacements']['5']['journal']=Q.U.artifact(journal);put(sh/'early-audit-overlap.json',d)
  if bad=='unregistered':(td/'jobs/3.json').unlink()
  if bad=='foreign-file':put(result,{'foreign.spec.ts::case::desktop':'failed'})
  if bad=='journal-start':j=Q.U.read(td/'jobs/2.json');j['started']=1200;put(td/'jobs/2.json',j)
  if bad=='source-drift':plan['sha']='c'*40;put(run/'plan.json',plan)
  with patch.object(E,'validate',side_effect=lambda root,data,**kw:data),patch.object(F,'unit_state',side_effect=state),patch.object(B,'fingerprint',return_value='fp'):
   try:
    updated=Q.publish(root,d,cfg,request,campaign_locked=True,lease_locked=True)
    if bad=='tamper':put(result,{keys[1]:'passed'})
    receipt=R.retire(root,updated,cfg,lambda:{'active':{'2':{},'3':{}},'protected':{'2','3'},'errors':[]},campaign_locked=True)
   except (ValueError,OSError,KeyError):
    assert bad not in (None,'positive-skip'),bad;assert (sh/'lane-reservations.json').read_bytes()==before;assert (sh/'consolidation-queue.jsonl').read_bytes()==qbefore;return
  manifest=Q.U.read(Path(updated['browser_reconciliation']['path']));assert manifest['unresolved_obligations'][keys[1]]['required'] is True and manifest['unresolved_obligations'][keys[1]]['status']=='unresolved';assert manifest['unresolved_obligations'][keys[1]]['native_status']==('skipped' if bad=='positive-skip' else 'failed')
  assert bad in (None,'positive-skip'),bad;assert receipt['phase']=='retired' and receipt['full_cases']==2;assert receipt['positive_skips']==(1 if bad=='positive-skip' else 0)
  assert set(Q.U.read(sh/'lane-reservations.json')['lanes'])=={'2','3','8'};assert (sh/'consolidation-queue.jsonl').read_bytes()==qbefore
  assert (td/'2.log').read_bytes()==b'' and Q.U.read(run/'lane5-results.json.meta.json')['complete'] is False,'original OOM evidence changed'
  assert R.continuation_hold(root) and Q.U.read(sh/'early-audit-overlap.json')['phase']=='active'
for bad in [None,'positive-skip','live-recovery','unknown-owner','missing','foreign-meta','partial','no-OOM','unregistered','foreign-file','journal-start','source-drift','tamper','unselected-no-terminal']:scenario(bad)
print('recovery reconciliation: PASS (exact complete failed native union, sealed OOM lineage and selected new collector, inactive-only retirement; original evidence/queue/recovery preserved; source/foreign/partial/live/tamper negatives)')
