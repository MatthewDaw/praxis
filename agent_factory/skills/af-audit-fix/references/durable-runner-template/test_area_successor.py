from pathlib import Path
import json,sys,types,unittest
from unittest.mock import patch
from test_area_retirement import AreaRetirement

class SuccessorRetirement(AreaRetirement):
 def setUp(self):
  super().setUp()
  self.proof={'schema':1,'integration_run':str(self.run),'unit':'sample-full-shard.service','sha':self.b.new,'sealed':True}
  self.replacement={'owner':'debt-campaign','item':'final-gate','recovery_unit':self.proof['unit'],'source_sha':self.b.new,'corrected_full_successor':self.proof}
  self.calls_successor=[]
  def successor(root,lane,entry):
   self.calls_successor.append((lane,entry))
   if entry.get('corrected_full_successor',{}).get('sealed') is not True:raise ValueError('unsealed successor')
   return self.replacement
  self.fake=types.SimpleNamespace(successor=successor)
  self.addCleanup(patch.stopall)
  patch.dict(sys.modules,{'corrected_prepublication':self.fake}).start()
 def attach(self):
  d=json.loads((self.r/'shared/lane-reservations.json').read_text());d['lanes']['3']['corrected_full_successor']=self.proof;self.b.save('shared/lane-reservations.json',d)
 def test_before_retirement_admits_exact_successor_without_releasing_original(self):
  self.attach();self.assertTrue(self.ready());self.assertEqual(self.calls_successor[-1][0],'3');self.assertIn('3',json.loads((self.r/'shared/recovery-leases.json').read_text()));self.assertFalse(self.b.closed())
 def test_completed_retirement_keeps_only_exact_successor(self):
  self.completed();self.b.save('shared/lane-reservations.json',{'lanes':{'3':self.replacement}});self.assertTrue(self.ready());self.assertFalse(self.b.closed())
 def test_completed_retirement_cannot_keep_original_owner_with_successor_field(self):
  self.completed();self.b.save('shared/lane-reservations.json',{'lanes':{'3':{'recovery_unit':self.unit,'corrected_full_successor':self.proof}}});self.assertFalse(self.ready())
 def test_unsealed_successor_refuses(self):self.proof['sealed']=False;self.attach();self.assertFalse(self.ready())
 def test_foreign_integration_run_refuses(self):self.proof['integration_run']=str(self.r/'foreign');self.attach();self.assertFalse(self.ready())
 def test_nonancestral_successor_source_refuses(self):self.proof['sha']='0'*40;self.attach();self.assertFalse(self.ready())
 def test_successor_cannot_reuse_original_producer_unit(self):self.proof['unit']='sample-producer-competition.service';self.replacement['recovery_unit']=self.proof['unit'];self.attach();self.assertFalse(self.ready())
 def test_successor_cannot_reuse_integrator_unit(self):self.proof['unit']=self.unit;self.replacement['recovery_unit']=self.unit;self.attach();self.assertFalse(self.ready())
 def test_validator_cannot_return_different_proof(self):
  self.attach();self.replacement['corrected_full_successor']={**self.proof,'sealed':False};self.assertFalse(self.ready())
 def test_no_original_lease_may_survive_completed_transaction(self):
  self.completed();self.b.save('shared/lane-reservations.json',{'lanes':{'3':self.replacement}});self.b.save('shared/recovery-leases.json',{'3':{'unit':self.unit}});self.assertFalse(self.ready())

class ActualSuccessorRetirement(AreaRetirement):
 """Exercise actual successor authority modules, including sealed plan validation."""
 def setUp(self):
  super().setUp()
  import corrected_shards as S,corrected_prepublication as P,repair_watch as W
  self.P=P;self.W=W;self.S=S;b=self.b
  listed=b.listdata();listed['suites']+=json.loads(json.dumps(listed['suites']).replace('a.spec.ts','b.spec.ts'))
  b.save('full/list.json',listed);b.save('full/specs.txt','e2e/safety-net/specs/a.spec.ts\ne2e/safety-net/specs/b.spec.ts\n',raw=True)
  approval=dict(schema=1,approved=True,approved_by='coordinator',sha=b.new,lane3_dedicated_to_corrected_full=True,no_future_lane3_jobs=True,integrator_browser_lane='2')
  b.save('integration/corrected-prepublication-source.json',approval)
  self.spec=dict(schema=1,prepublication=True,owner_authorized=True,lane='5',sha=b.new,tree=str(self.r/'isolated-full-source'),turn_dir=str(self.r/'full'),queue_id='sample-final-'+b.new,unit='sample-job-final-corrected-full.service',integration_run=str(self.run),source_approval=b.ref('integration/corrected-prepublication-source.json'),list=b.ref('full/list.json'),specs=b.ref('full/specs.txt'),out=str(self.r/'full/native.json'))
  b.save('full/spec.json',self.spec);plan=S.prepare_plan(self.r,self.r/'full/spec.json');self.plan=plan;b.save('full/shard-plan.json',plan)
  b.save('shared/corrected-final-authority.json',dict(schema=1,approved=True,approved_by='coordinator',spec=b.ref('full/spec.json'),**{k:self.spec[k]for k in ['sha','unit','lane','queue_id']}))
  b.save('shared/corrected-final-shards-authority.json',dict(schema=1,approved=True,approved_by='coordinator',plan=b.ref('full/shard-plan.json')))
  b.save('shared/final-browser-leases.json',dict(owner='final-gate',sha=b.new,tree=self.spec['tree'],turn_dir=self.spec['turn_dir'],parent_unit=self.spec['unit'],lanes=plan['units'],recovery_jobs=[]))
  self.proof=dict(schema=1,unit=plan['units']['3'],sha=b.new,tree=self.spec['tree'],turn_dir=self.spec['turn_dir'],parent_unit=self.spec['unit'],spec=b.ref('full/spec.json'),authority=b.ref('shared/corrected-final-shards-authority.json'),integration_run=str(self.run),source_approval=self.spec['source_approval'])
  reservations=json.loads((self.r/'shared/lane-reservations.json').read_text());reservations['lanes']['3']['corrected_full_successor']=self.proof;b.save('shared/lane-reservations.json',reservations)
 def completed(self):
  import area_retirement as R
  admission=R.validate(self.r,self.run,self.ret,source_validator=self.source,aggregate_validator=self.aggregate,gate_census=self.gates,unit_state=self.b.state)
  successors=admission['successor_reservations'];super().completed();self.b.save('shared/lane-reservations.json',dict(lanes=successors))
 def test_actual_successor_admits_and_preserves_original_lease(self):
  before=(self.r/'shared/recovery-leases.json').read_bytes();self.assertTrue(self.ready());self.assertEqual((self.r/'shared/recovery-leases.json').read_bytes(),before)
  import area_retirement as R
  proof=R.validate(self.r,self.run,self.ret,source_validator=self.source,aggregate_validator=self.aggregate,gate_census=self.gates,unit_state=self.b.state)
  self.assertEqual(proof['successor_reservations']['3']['recovery_unit'],self.plan['units']['3']);self.assertFalse(self.b.closed())
 def test_actual_successor_completed_transaction_retains_exact_child(self):
  successor=self.P.successor(self.r,'3',{'corrected_full_successor':self.proof});self.completed();self.b.save('shared/lane-reservations.json',dict(lanes={'3':successor}));self.assertTrue(self.ready());self.assertFalse(self.b.closed())
 def test_actual_completed_transaction_cannot_delete_registered_collector_reservation(self):
  self.completed();self.b.save('shared/lane-reservations.json',dict(lanes={}));self.assertFalse(self.ready())
 def test_actual_pending_transaction_cannot_omit_registered_successor_field(self):
  reservations=json.loads((self.r/'shared/lane-reservations.json').read_text());reservations['lanes']['3'].pop('corrected_full_successor');self.b.save('shared/lane-reservations.json',reservations);self.assertFalse(self.ready())
 def test_actual_successor_mutated_spec_refuses(self):self.b.save('full/spec.json',{});self.assertFalse(self.ready())
 def test_actual_successor_mutated_plan_refuses(self):self.b.save('full/shard-plan.json',{});self.assertFalse(self.ready())
 def test_actual_successor_mutated_approval_refuses(self):self.b.save('integration/corrected-prepublication-source.json',{});self.assertFalse(self.ready())
 def test_actual_successor_foreign_registry_refuses(self):
  registry=json.loads((self.r/'shared/final-browser-leases.json').read_text());registry['lanes']['3']='sample-job-final-foreign.service';self.b.save('shared/final-browser-leases.json',registry);self.assertFalse(self.ready())
 def test_actual_successor_foreign_metadata_sha_refuses(self):
  reservations=json.loads((self.r/'shared/lane-reservations.json').read_text());reservations['lanes']['3']['corrected_full_successor']['sha']=self.b.old;self.b.save('shared/lane-reservations.json',reservations);self.assertFalse(self.ready())
 def test_actual_successor_foreign_lane_refuses(self):
  self.assertRaises(ValueError,self.P.successor,self.r,'2',{'corrected_full_successor':self.proof})

if __name__=='__main__':unittest.main()
