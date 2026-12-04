import copy,json,unittest
from unittest.mock import patch
import integration_core as I
import final_repair as R
import test_final_repair as Fixtures
class RepairAdapters(unittest.TestCase):
 def setUp(self):
  self.b=Fixtures.RepairRoute('test_complete_failed_census_admits_publication_but_never_completion');self.b.setUp();self.addCleanup(self.b.doCleanups);self.root=self.b.r
 def args(self):return dict(census_known=True,owner_unit='integrator.service',expected_owner_unit='integrator.service',owner_state='active',aggregate_sha=self.b.new,aggregate_verified=True,expected_tip=self.b.old,observed_tip=self.b.old,owner_pause=False,stamp=1000,final_transition_closed=False)
 def test_actual_sealed_failed_native_route_can_publish_while_global_pending(self):
  facts=I.read_failed_publication(self.root,self.b.run,self.b.state);self.assertEqual(I.publication_plan({'phase':'fix'},{},**self.args(),repair_publication=facts)['status'],'ready');self.assertFalse(I.corrected_full_final_closed(self.root,self.b.state));self.assertFalse(self.b.closed())
 def test_pending_full_without_sealed_route_stays_blocked(self):self.assertEqual(I.publication_plan({'phase':'fix'},{},**self.args())['status'],'waiting-full-final-closure')
 def test_route_fact_drift_or_active_windows_refuse(self):
  facts=I.read_failed_publication(self.root,self.b.run,self.b.state)
  for k,v in [('validated',False),('aggregate_sha',self.b.old),('publication_base_sha',self.b.new),('full_final_pending',False),('old_row_retained',False),('required_replacement',False),('old_native_lineage_verified',False),('failed_ids',[]),('expected_cases',0),('transition_sha256','bad')]:
   self.assertEqual(I.publication_plan({'phase':'fix'},{},**self.args(),repair_publication={**facts,k:v})['status'],'waiting-full-final-closure')
  self.assertEqual(I.publication_plan({'phase':'sweep'},{},**self.args(),repair_publication=facts)['status'],'waiting-boundary')
 def test_native_meta_drift_refuses_reader(self):
  self.b.save('oldturn/report.meta.json',{})
  with self.assertRaises(ValueError):I.read_failed_publication(self.root,self.b.run,self.b.state)
 def test_actual_global_closure_only_after_real_corrected_full_and_campaign_merge(self):
  self.b.finish();s=json.loads((self.root/'debt-campaign/state.json').read_text());s['items']['final-gate']['status']='done';s['items']['merge-landing']['status']='done';self.b.save('debt-campaign/state.json',s);self.assertTrue(I.corrected_full_final_closed(self.root,self.b.state));self.b.states[self.b.newp['parent_unit']]='unknown';self.assertFalse(I.corrected_full_final_closed(self.root,self.b.state))
 def test_actual_complete_failed_source_admits_isolation_only(self):
  b=self.b;b.save('failed-preparation.json',{'old_sha':b.old,'test_ids':b.nq['required_test_ids']});b.save('shared/failed-final-preparation.json',{'version':1,'approved':True,'approved_by':'coordinator','old_sha':b.old,'old_final':b.oldp,'old_gate_receipts':b.oldp['gate_receipts'],'failed_ids':b.ref('failed-preparation.json')});facts=I.read_failed_preparation(self.root,b.state)
  producer=dict(source_sha=b.new,verified_source_sha=b.new,source_dirty=False,production_ready=True,positive_characterization=True,producer_state='inactive',live_jobs=[],census_known=True,required_ids=['area'],obligation_catalog=['family'],verified_obligations=['family'])
  items={'final-gate':{'status':'running'},'merge-landing':{'status':'pending'}}
  self.assertEqual(I.preparation_admission(items,[producer],census_known=True,failed_snapshot=facts),[])
  self.assertTrue(I.preparation_admission(items,[producer],census_known=True,failed_snapshot={**facts,'allows_publication':True}));self.assertFalse(self.b.closed())

 def pipeline(self):
  import pipeline_core
  for row in [self.b.oq,self.b.nq]:row.update(key='sample:'+row['id'],reason='required final',cases=[],files=[])
  self.b.qsave();return pipeline_core.Pipeline(self.root,{'clean':{'consolidation':{'repo':'repo.git','landing_branch':'sample-landing'}}})
 def test_real_generic_queue_guard_blocks_pending_then_accepts_actual_replacement(self):
  p=self.pipeline();F,_=R.modules(self.root)
  with patch.object(F,'unit_state',side_effect=self.b.state):
   self.assertTrue(p.consolidation_blockers());self.b.finish();self.assertEqual(p.consolidation_blockers(),[])
 def test_real_generic_queue_guard_rejects_illegal_old_done_shortcut(self):
  p=self.pipeline();self.b.finish();self.b.oq.update(status='done',landed_sha=self.b.new,evidence=[str(self.root/'new-final-proof.json')]);self.b.qsave();F,_=R.modules(self.root)
  with patch.object(F,'unit_state',side_effect=self.b.state):self.assertTrue(any('retained failed final' in x for x in p.consolidation_blockers()))
 def test_real_generic_queue_guard_requires_matching_target_configuration(self):
  p=self.pipeline();self.b.finish();p.cfg['clean']['consolidation']['landing_branch']='sample-published-shadow';F,_=R.modules(self.root)
  with patch.object(F,'unit_state',side_effect=self.b.state):self.assertTrue(p.consolidation_blockers())
if __name__=='__main__':unittest.main()
