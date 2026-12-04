"""Original failed parent exit must never orphan its registered live replacement."""
import importlib.util,json,sys,tempfile
from pathlib import Path
from unittest.mock import patch
import final_browser as F,early_resources as R,base_cache as B
if '--old' in sys.argv:
 for name in ['final_browser','early_resources']:
  spec=importlib.util.spec_from_file_location(name,Path(__file__).parent.parent/('before-'+name+'.py'))
  module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  if name=='final_browser':F=module
  else:R=module
with tempfile.TemporaryDirectory() as temp:
 root=Path(temp);td=root/'turn';(td/'jobs').mkdir(parents=True);(root/'shared').mkdir()
 parent='debt-job-final-gate-parent.service';old='debt-job-final-gate-old.service';new='debt-job-final-gate-recovery.service';sha='a'*40
 def put(path,value):path.write_text(json.dumps(value))
 for i,unit in enumerate([parent,old,new]):put(td/'jobs'/f'{i}.json',dict(unit=unit,turn_dir=str(td)))
 lease=dict(owner='final-gate',sha=sha,tree=str(root/'tree'),turn_dir=str(td),parent_unit=parent,lanes={'5':old},recovery_jobs=[dict(unit=new,lane='5',source=sha,original_unit=old)])
 marker=dict(phase='active',browser_recovery_request=dict(schema=1,replacements={}))
 p=root/'shared/final-browser-leases.json';put(p,lease);put(root/'shared/early-audit-overlap.json',marker);(root/'shared/deliberate-pause.json').write_text('{}')
 st={'items':{'final-gate':dict(kind='final-gate',branch='debt/final-gate',turns=[dict(dir=str(td))])}}
 before=p.read_bytes()
 with patch.object(B,'candidate_identity'),patch.object(F.subprocess,'check_output',return_value=sha+'\n'):
  live=F.protected(root,st,lambda unit:'active' if unit==new else 'inactive')
  assert live['protected']=={'5'} and not live['errors'],'live replacement orphaned after original parent exited'
  unknown=F.protected(root,st,lambda unit:'unknown' if unit==new else 'inactive')
  assert unknown['protected'] and unknown['errors'],'unknown replacement released'
  assert not F.protected(root,st,lambda unit:'inactive')['protected'],'terminal recovery retained forever'
  for field,value in [('source','b'*40),('lane','4'),('original_unit',new),('unit','foreign.service')]:
   changed=json.loads(json.dumps(lease));changed['recovery_jobs'][0][field]=value;put(p,changed)
   result=F.protected(root,st,lambda unit:'inactive');assert result['protected'] and result['errors'],field
  put(p,lease);(td/'jobs/2.json').unlink()
  assert F.protected(root,st,lambda unit:'inactive')['errors'],'missing registration admitted'
  put(td/'jobs/2.json',dict(unit=new,turn_dir=str(td)));put(td/'jobs/duplicate.json',dict(unit=new,turn_dir=str(td)))
  assert F.protected(root,st,lambda unit:'inactive')['errors'],'duplicate registration admitted'
  put(p,lease);assert p.read_bytes()==before,'ownership mutated by read-only census'
 assert R.continuation_hold(root),'recovery reconciliation must precede final continuation'
 marker['phase']='released';put(root/'shared/early-audit-overlap.json',marker);assert not R.continuation_hold(root),'released overlap remains held'
print('recovery protection: PASS (live/unknown replacement ownership, original exit, malformed/foreign/missing/duplicate fail closed; continuation waits; no mutations)')
