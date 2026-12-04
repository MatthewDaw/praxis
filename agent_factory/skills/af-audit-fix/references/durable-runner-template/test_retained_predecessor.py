import json,sys,unittest
from pathlib import Path
from unittest.mock import patch
import final_supersession as S,corrected_prepublication as P,final_repair as R
import test_superseded_repair as Fixtures

class RetainedPredecessor(unittest.TestCase):
 def setUp(self):
  self.f=Fixtures.SupersededRepair('test_partial_failed_census_admits_publication_without_old_complete_or_pass');self.f.setUp();self.addCleanup(self.f.doCleanups);self.b=b=self.f.b;self.r=b.r
  plan=json.loads((self.r/'oldturn/partial-plan.json').read_text());plan['lanes']={'4':'old-four.service','5':'old-five.service'};b.save('oldturn/partial-plan.json',plan);self.f.manifest['original_plan']=b.ref('oldturn/partial-plan.json');self.f.reseal()
  old=self.f.oldproof;exported=R.exported_failures(b.old,None,b.nq['required_test_ids'],{self.f.failed:'failed',self.f.unknown:'unreported',self.f.skip:'unreported'});b.save('preparation-failed.json',exported);prep=dict(version=1,approved=True,approved_by='coordinator',old_sha=b.old,old_final=old,old_gate_receipts=b.d['old_gate_receipts'],failed_ids=b.ref('preparation-failed.json'));b.save('shared/failed-final-preparation.json',prep)
  self.spec=dict(prepublication=True,sha=b.new,tree=str(self.r/'repo.git'),turn_dir=str(self.r/'newturn'),unit='sample-job-final-corrected.service',preparation=b.ref('shared/failed-final-preparation.json'));b.save('native-spec.json',self.spec);self.approval=dict(spec=b.ref('native-spec.json'))
  self.data=dict(sha=b.old,tree=str(self.r/'repo.git'),turn_dir=str(self.r/'oldturn'),parent_unit=b.oldp['parent_unit'],browser_supersession=old['partial_supersession']);b.save('shared/early-audit-overlap.json',self.data)
  registry=dict(owner='final-gate',lanes=plan['lanes'],**{k:self.data[k]for k in ['sha','tree','turn_dir','parent_unit']});b.save('newturn/corrected-source-transfer/old-registry.json',registry);b.save('newturn/corrected-source-transfer/old-reservations.json',dict(lanes={'5':dict(owner='sample campaign')}))
  b.save('newturn/corrected-source-transfer/prepared.json',dict(spec=self.approval['spec'],partial_supersession=old['partial_supersession'],old_registry=b.ref('newturn/corrected-source-transfer/old-registry.json'),old_reservations=b.ref('newturn/corrected-source-transfer/old-reservations.json')));b.save('newturn/corrected-source-transfer/claimed.json',dict(spec=self.approval['spec'],sha=b.new,unit=self.spec['unit'],lane='5',predecessor_sha=b.old,old_partial_complete=False));b.save('shared/final-browser-leases.json',dict(owner='final-gate',sha=b.new,tree=self.spec['tree'],turn_dir=self.spec['turn_dir'],parent_unit=self.spec['unit'],lanes={'5':self.spec['unit'],'3':'actual-child.service'}))
  F,_=R.modules(self.r)
  for p in [patch.dict(sys.modules,{'final_supersession':S}),patch.object(P.C,'authority',return_value=(self.approval,self.spec)),patch.object(P.C,'authorization',return_value=True),patch.object(F,'unit_state',side_effect=b.state)]:p.start();self.addCleanup(p.stop)
 def check(self):return S.selected(self.r,self.data,R.configuration(self.r))
 def test_real_old_native_preparation_survives_new_owned_registry_without_completion(self):
  manifest=self.check();self.assertFalse(manifest['complete']);facts=R.preparation_ready(self.r,self.b.state);self.assertFalse(facts['allows_publication']);self.assertEqual(facts['expected_cases'],3);self.assertEqual(len(facts['failed_test_ids']),2);self.assertTrue(self.b.ready());self.assertFalse(self.b.closed())
 def test_missing_successor_authority_refuses(self):
  with patch.object(P.C,'authorization',return_value=False):self.assertRaises(ValueError,self.check)
 def test_missing_claimed_transfer_refuses(self):
  (self.r/'newturn/corrected-source-transfer/claimed.json').unlink();self.assertRaises(OSError,self.check)
 def test_old_registry_snapshot_byte_drift_refuses(self):self.b.save('newturn/corrected-source-transfer/old-registry.json',{});self.assertRaises(ValueError,self.check)
 def test_native_old_report_drift_refuses(self):self.b.save('oldturn/partial4.json',{});self.assertRaises(ValueError,self.check)
 def test_old_native_owner_live_refuses(self):self.b.states[self.b.oldp['parent_unit']]='active';self.assertRaises(ValueError,self.check)
 def test_claim_cannot_mark_old_partial_complete(self):
  p=self.r/'newturn/corrected-source-transfer/claimed.json';d=json.loads(p.read_text());d['old_partial_complete']=True;p.write_text(json.dumps(d));self.assertRaises(ValueError,self.check)
 def test_foreign_predecessor_refuses(self):self.data['sha']='c'*40;self.assertRaises(ValueError,self.check)
 def test_only_exact_registered_new_native_parent_may_be_live_during_initial_transfer(self):
  turn=dict(dir=self.spec['turn_dir'],mode='verify',outcome='waiting')
  with patch.object(P,'ownership',return_value=({},[])):self.assertTrue(P.initial_native_owner(self.r,self.data,turn,self.spec['unit'],self.b.state))
 def test_an_old_or_foreign_live_model_never_gets_native_owner_exception(self):
  turn=dict(dir=self.spec['turn_dir'],mode='verify',outcome='waiting')
  with patch.object(P,'ownership',return_value=({},[])) as owner:self.assertFalse(P.initial_native_owner(self.r,self.data,turn,'foreign.service',self.b.state));owner.assert_not_called()
 def test_unregistered_or_unsafe_native_owner_refuses_initial_transfer(self):
  turn=dict(dir=self.spec['turn_dir'],mode='verify',outcome='waiting')
  with patch.object(P,'ownership',side_effect=ValueError('unsafe native contract')):self.assertFalse(P.initial_native_owner(self.r,self.data,turn,self.spec['unit'],self.b.state))

if __name__=='__main__':unittest.main()
