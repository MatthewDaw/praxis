import tempfile,time,unittest
from pathlib import Path
import sweep_boundary as B
import unit_content as U
class Boundary(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);(self.root/'shared').mkdir();self.now=1000;self.fr=dict(mode='rounds',phase='sweep',tip='a'*40,run='run',round=3,run_cases=['a','b','c'],run_neighbors=['d'],cases={'a':dict(build='a'*40,run='run',round=3,verdict='passed'),'b':dict(build='a'*40,run='run',round=3,verdict='failed')},passed={'a':dict(build='a'*40)},stalls={'c':[dict(round=3)]})
  self.req=dict(id='slice',status='requested',owner_authorized=True,mode='after-current-turn',created=900,expires=1100,sha=self.fr['tip'],run='run',round=3,lanes=['6','7']);self.put()
  self.census=dict(models_inactive=True,claims_released=True,controllers_inactive=True,pending_submissions=False,canonical_locks_free=True)
 def tearDown(self):self.temp.cleanup()
 def put(self):U.atomic(self.root/'shared/final-pass.json',self.fr);U.atomic(self.root/'shared/sweep-publication-boundary.json',self.req)
 def test_exact_owner_fence(self):
  self.assertTrue(B.held(self.root,lane=6,build=self.fr['tip'],stamp=self.now));self.assertFalse(B.held(self.root,lane=4,stamp=self.now));self.assertFalse(B.held(self.root,lane=6,build='b'*40,stamp=self.now))
 def test_expiry_and_unapproved_fail_open(self):
  for change in [dict(expires=999),dict(expires=5000),dict(owner_authorized=False),dict(sha='b'*40),dict(run='other'),dict(status='released')]:
   original=self.req;self.req=dict(original,**change);self.put();self.assertFalse(B.held(self.root,stamp=self.now));self.req=original
 def test_fix_keeps_fence(self):
  self.fr['phase']='fix';self.put();self.assertTrue(B.held(self.root,stamp=self.now))
 def test_partial_retains_all_unknown_and_verdicts(self):
  before=repr(self.fr);out,event=B.transition(self.fr,self.req,census=self.census,stamp=self.now)
  self.assertEqual(out['phase'],'fix');self.assertEqual(out['windows'],{});self.assertEqual(set(out['publication_deferred']),{'c','d'});self.assertEqual(out['cases'],self.fr['cases']);self.assertEqual(out['stalls'],self.fr['stalls']);self.assertEqual(out['passed'],self.fr['passed']);self.assertEqual(before,repr(self.fr));self.assertFalse(event['complete']);self.assertFalse(event['fresh_gate_pass']);self.assertEqual(event['observed_ids'],['a','b'])
 def test_old_same_source_verdicts_are_unchecked(self):
  for field,value in [('run','old-run'),('round',2)]:
   stale=dict(self.fr,cases={'a':dict(self.fr['cases']['a'],**{field:value})})
   out,event=B.transition(stale,self.req,census=self.census,stamp=self.now)
   self.assertEqual(event['observed_ids'],[])
   self.assertEqual(set(out['publication_deferred']),{'a','b','c','d'})
 def test_unknown_or_active_census_refuses(self):
  for key in self.census:
   with self.assertRaises(ValueError):B.transition(self.fr,self.req,census=dict(self.census,**{key:not self.census[key]}),stamp=self.now)
 def test_source_drift_refuses(self):
  with self.assertRaises(ValueError):B.transition(dict(self.fr,tip='b'*40),self.req,census=self.census,stamp=self.now)
 def test_renewal_requires_active_fresh_source_owner(self):
  facts=dict(predecessor_sha=self.req['sha'],unit='owned-integrator.service',source_bound=True,active=True,heartbeat_ts=self.now-5,progress_ts=self.now-10)
  renewed=B.renewal(self.req,facts,stamp=self.now,not_after=2000);self.assertEqual(renewed['extension_owner'],facts['unit'])
  for change in [dict(active=False),dict(source_bound=False),dict(heartbeat_ts=self.now-91),dict(progress_ts=self.now-181),dict(predecessor_sha='b'*40)]:
   with self.assertRaises(ValueError):B.renewal(self.req,dict(facts,**change),stamp=self.now,not_after=2000)
  with self.assertRaises(ValueError):B.renewal(dict(self.req,expires=self.now-1),facts,stamp=self.now,not_after=2000)
  with self.assertRaises(ValueError):B.renewal(dict(self.req,extension_owner='foreign.service'),facts,stamp=self.now,not_after=2000)
if __name__=='__main__':unittest.main()
