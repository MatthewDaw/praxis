import unittest
from recheck_stall_budget import seconds
class Budget(unittest.TestCase):
 def call(self,**changes):
  x=dict(base=360,remaining=['A'],units=[dict(sub_checks=['A'],estimated_minutes=11.5)],assigned=['A'],started=1000,reference=1000,now=1400,activity=1390,deadline=3000);x.update(changes);return seconds(**x)
 def test_estimated_journey_gets_its_canonical_estimate(self):self.assertEqual(self.call(),690)
 def test_stale_activity_keeps_original_six_minutes(self):self.assertEqual(self.call(activity=1200),360)
 def test_unknown_missing_or_duplicate_units_keeps_original(self):
  for units in [[],[{}],[dict(sub_checks=['B'],estimated_minutes=11.5)],[dict(sub_checks=['A','A'],estimated_minutes=11.5)],[dict(sub_checks=['A'],estimated_minutes=11.5)]*2]:self.assertEqual(self.call(units=units),360)
 def test_no_remaining_or_foreign_assignment_does_not_extend(self):
  self.assertEqual(self.call(assigned=['B']),360);self.assertEqual(self.call(remaining=[]),0)
 def test_partial_unit_estimates_are_proportional(self):self.assertEqual(self.call(units=[dict(sub_checks=['A','B','C','D'],estimated_minutes=11.5)]),360)
 def test_fixed_hard_runtime_cannot_be_renewed_by_activity(self):self.assertEqual(self.call(reference=2300,now=2400,activity=2400),20)
 def test_owner_deadline_caps_extension(self):self.assertEqual(self.call(deadline=1500),500)
 def test_short_case_keeps_six_minute_cap(self):self.assertEqual(self.call(units=[dict(sub_checks=['A'],estimated_minutes=2)]),360)
 def test_multiple_checks_keep_existing_per_check_baseline(self):self.assertEqual(self.call(remaining=['A','B'],assigned=['A','B'],units=[dict(sub_checks=['A','B'],estimated_minutes=11.5)]),720)
 def test_nonfinite_bool_negative_estimates_refuse(self):
  for estimate in [True,-1,0,float('nan'),float('inf'),61]:self.assertEqual(self.call(units=[dict(sub_checks=['A'],estimated_minutes=estimate)]),360)
 def test_future_activity_or_start_refuses(self):
  self.assertEqual(self.call(activity=1500),360);self.assertEqual(self.call(started=1500),360)
if __name__=='__main__':unittest.main()

class Authority(unittest.TestCase):
 def setUp(self):
  import tempfile,json,hashlib,os
  from pathlib import Path
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.now=1400
  def write(name,value):
   p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value));return p
  self.write=write;self.turn=self.root/'lanes/7/turns/123';self.turn.mkdir(parents=True);self.cp=dict(state='running',case_ids=['A'],last_started=1000,last_turn=str(self.turn),unit_ids=['U'])
  self.cfg=dict(build='a'*40,praxis={'run':'aux'},cases=['A']);self.fr=dict(phase='sweep',round=14,tip='a'*40,windows={'7':['A']},aux_runs=[dict(run='aux',lane=7,registered=True,ids=['A'])]);write('lanes/7/turns/123/assignment.json',dict(build='a'*40,run='aux',lane=7,case_ids=['A']));events=write('lanes/7/turns/123/events.jsonl',{});os.utime(events,(1390,1390));inv=write('inventory/inventory.units.json',dict(units=[dict(unit_id='U',sub_checks=['A'],estimated_minutes=11.5)]));self.control=dict(schema=1,owner_authorized=True,purpose='bounded-canonical-case-estimate',created=900,expires=3000,source='a'*40,lanes=[7],rounds=[14],inventory_sha256=hashlib.sha256(inv.read_bytes()).hexdigest());write('shared/final-recheck-estimate-guard.json',self.control)
 def call(self):
  from recheck_stall_budget import allowance
  return allowance(self.root,7,self.cfg,self.fr,self.cp,['A'],1000,self.now)
 def test_real_shape_registered_aux_window(self):self.assertEqual(self.call(),690)
 def test_missing_control_keeps_default(self):
  (self.root/'shared/final-recheck-estimate-guard.json').unlink();self.assertEqual(self.call(),360)
 def test_foreign_source_and_unregistered_window_keep_default(self):
  self.cfg['build']='b'*40;self.assertEqual(self.call(),360);self.cfg['build']='a'*40;self.fr['aux_runs'][0]['registered']=False;self.assertEqual(self.call(),360)
 def test_expired_or_indefinite_authority_keeps_default(self):
  for expiry in (1400,10000):
   self.control['expires']=expiry;self.write('shared/final-recheck-estimate-guard.json',self.control);self.assertEqual(self.call(),360)
 def test_changed_canonical_estimate_or_assignment_keeps_default(self):
  self.write('inventory/inventory.units.json',dict(units=[]));self.assertEqual(self.call(),360)
 def test_model_cannot_extend_by_local_unit_copy(self):
  self.write('lanes/7/turns/123/unit.json',dict(estimated_minutes=600));self.assertEqual(self.call(),690)
