import copy,unittest,json,tempfile
from pathlib import Path
from unittest.mock import patch
import final_recovery as R
class RecoveryTests(unittest.TestCase):
 def setUp(self):
  self.lease=dict(owner='final-gate',sha='a'*40,tree='/run/tree',turn_dir='/run/turn',parent_unit='job-parent.service',lanes={'4':'job-old4.service','5':'job-old5.service'},recovery_jobs=[dict(unit='job-recovery.service',source='a'*40,lane='5')]);self.plan=dict(self.lease,files={'4':['a.ts'],'5':['b.ts','c.ts']});self.spec={k:self.lease[k] for k in ('sha','tree','turn_dir','parent_unit')};self.spec.update(schema=1,owner_authorized=True,memory_max_bytes=R.CAP_BYTES,batch_files=4,floor_mb=6500,unit='job-recovery.service',lane='5',files=['b.ts','c.ts']);self.facts=dict(available_mb=8000,parent_state='active',old_state='inactive',self_group='/owned/job-recovery.service',ready=True)
 def call(self):return R.contract(self.spec,self.plan,self.lease,**self.facts)
 def test_actual_entire_selection_bounded_and_registered(self):self.assertEqual(self.call(),['b.ts','c.ts'])
 def test_never_claims_product_completion(self):self.assertNotIn('done',self.spec);self.assertEqual(R.CAP_BYTES,6442450944)
 def test_live_unknown_owners_and_partial_ready_refuse(self):
  for key,value in [('parent_state','inactive'),('parent_state','unknown'),('old_state','active'),('old_state','unknown'),('ready',False),('self_group','/foreign/job-else.service'),('available_mb',6499)]:
   with self.subTest(key=key,value=value):
    old=self.facts[key];self.facts[key]=value
    with self.assertRaises(ValueError):self.call()
    self.facts[key]=old
 def test_source_selection_caps_authorization_refuse(self):
  for key,value in [('sha','b'*40),('files',['b.ts']),('memory_max_bytes',4*1024**3),('batch_files',12),('owner_authorized',False),('floor_mb',6499),('unit','foreign.service')]:
   with self.subTest(key=key,value=value):
    old=self.spec[key];self.spec[key]=value
    with self.assertRaises(ValueError):self.call()
    self.spec[key]=old
 def test_missing_registration_refuses(self):
  self.lease['recovery_jobs']=[]
  with self.assertRaises(ValueError):self.call()
 def test_run_uses_exact_normal_cache_after_self_cap(self):
  import base_cache as B,final_browser as F
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);td=root/'turn';td.mkdir();tree=root/'tree';tree.mkdir();(root/'shared').mkdir();(td/'jobs').mkdir()
   for d in [self.spec,self.plan,self.lease]:d.update(tree=str(tree),turn_dir=str(td))
   (root/'shared/consolidation-queue.jsonl').write_text(json.dumps(dict(id='debt-final-gate-'+self.spec['sha'],required=True,status='running'))+'\n');R.U.atomic(root/'shared/final-browser-leases.json',self.lease);R.U.atomic(td/'jobs/new.json',dict(unit=self.spec['unit'],turn_dir=str(td)))
   R.U.atomic(td/'plan.json',self.plan);R.U.atomic(td/'original.json',{'retained-case':'failed'});R.U.atomic(td/'original.json.meta.json',dict(sha=self.spec['sha'],fingerprint='fp',complete=False))
   self.spec.update(original_plan=R.U.artifact(td/'plan.json'),original_report=R.U.artifact(td/'original.json'),original_metadata=R.U.artifact(td/'original.json.meta.json'),out=str(td/'new.json'));R.U.atomic(td/'request.json',self.spec)
   calls=[]
   def resolve(args,log,runner):
    self.assertEqual(calls,['cap']);self.assertFalse(args.no_cache);self.assertEqual(args.specs,['b.ts','c.ts']);self.assertEqual(B.PLAYWRIGHT_BATCH_FILES,4);calls.append('native-cache');return 1,dict(complete=False)
   original=(td/'original.json').read_bytes()
   with patch.object(B,'candidate_identity'),patch.object(B,'fingerprint',return_value='fp'),patch.object(F,'check_cheap'),patch.object(F,'stack_ready'),patch.object(F,'unit_state',side_effect=lambda unit:'active' if unit==self.spec['parent_unit'] else 'inactive'),patch.object(R,'available_mb',return_value=8000),patch.object(R,'self_group',return_value='/owned/'+self.spec['unit']),patch.object(R.subprocess,'run',side_effect=lambda argv,**kw:calls.append('cap')),patch.object(R.subprocess,'check_output',return_value=str(R.CAP_BYTES)),patch.object(B,'resolve_candidate',side_effect=resolve),patch.object(B,'PLAYWRIGHT_BATCH_FILES',12):
    self.assertEqual(R.run(root,td/'request.json'),1)
   self.assertEqual(calls,['cap','native-cache']);self.assertEqual((td/'original.json').read_bytes(),original)
   proof=R.U.read(td/'new.json.recovery.json');self.assertTrue(proof['product_final_pending']);self.assertFalse(proof['native_collection_complete'])
if __name__=='__main__':unittest.main()
