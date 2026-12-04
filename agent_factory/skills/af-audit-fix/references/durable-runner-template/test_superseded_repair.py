import copy,json,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import final_repair as R
import test_final_repair as Fixtures
class SupersededRepair(unittest.TestCase):
 def setUp(self):
  self.b=b=Fixtures.RepairRoute('test_complete_failed_census_admits_publication_but_never_completion');b.setUp();self.addCleanup(b.doCleanups);self.root=b.r
  listed={'suites':[{'title':f,'file':f,'specs':[{'title':title,'file':f,'tests':[{'projectName':'','expectedStatus':status}]}]} for f,title,status in [('a.spec.ts','known failed','passed'),('b.spec.ts','unreported positive','passed'),('c.spec.ts','inherited planned skip','skipped')]]};F,G=R.modules(b.r);self.expected=F.census(listed);self.failed=next(k for k in self.expected if k.startswith('a.spec'));self.unknown=next(k for k in self.expected if k.startswith('b.spec'));self.skip=next(k for k in self.expected if k.startswith('c.spec'))
  b.save('oldturn/partial-list.json',listed);b.save('oldturn/partial4.json',{self.failed:'failed'});b.save('oldturn/partial4.meta.json',{'sha':b.old,'fingerprint':'test-exact-fingerprint','complete':True,'source':'live'});b.save('oldturn/partial5.json',{'(report errors)':'error'});b.save('oldturn/partial5.meta.json',{'sha':b.old,'fingerprint':'test-exact-fingerprint','complete':False,'source':'live','unreported_files':['b.spec.ts','c.spec.ts']})
  plan={'sha':b.old,'tree':str(b.r/'repo.git'),'turn_dir':str(b.r/'oldturn'),'parent_unit':b.oldp['parent_unit'],'expected_cases':3,'files':{'4':['e2e/safety-net/specs/a.spec.ts'],'5':['e2e/safety-net/specs/b.spec.ts','e2e/safety-net/specs/c.spec.ts']}};b.save('oldturn/partial-plan.json',plan)
  self.manifest={'schema':1,'mode':'superseded-partial','sha':b.old,'tree':str(b.r/'repo.git'),'turn_dir':str(b.r/'oldturn'),'parent_unit':b.oldp['parent_unit'],'complete':False,'fresh_gate_pass':False,'required_final_pending':True,'expected_ids':sorted(self.expected),'observed_ids':[self.failed],'unreported_ids':sorted([self.unknown,self.skip]),'known_bad':[self.failed],'positive_skips':[],'positive_required_test_ids':{self.failed:{'expected_status':'passed','native_status':'failed','reason':'native failure'},self.unknown:{'expected_status':'passed','native_status':'unreported','reason':'unreported'}},'pending_checkpoint_sentinel':True,'original_plan':b.ref('oldturn/partial-plan.json'),'fresh_list':b.ref('oldturn/partial-list.json'),'reports':{n:{'unit':b.oldp['reports'][0]['unit'],'report':b.ref('oldturn/partial'+n+'.json'),'metadata':b.ref('oldturn/partial'+n+'.meta.json'),'log':b.oldp['reports'][0]['log']} for n in ['4','5']},'proof':[b.ref('oldturn/jobs/parent.json'),b.ref('oldturn/parent.log'),b.oldp['reports'][0]['job'],b.oldp['reports'][0]['script']]}
  self.oldproof={'turn_dir':str(b.r/'oldturn'),'parent_unit':b.oldp['parent_unit'],'fingerprint':'test-exact-fingerprint','list':b.ref('oldturn/partial-list.json')};b.d['old_final']=self.oldproof
  b.save('newturn/list.json',listed);b.newp['list']=b.ref('newturn/list.json');b.save('newturn/report.json',{k:'passed' if v=='passed' else 'skipped' for k,v in self.expected.items()});b.newp['reports'][0]['report']=b.ref('newturn/report.json')
  b.nq.update(required_test_ids=sorted([self.failed,self.unknown]),required_case_census=sorted(self.expected),required_positive_ids=sorted([self.failed,self.unknown]),unreported_ids=sorted([self.unknown,self.skip]));b.save('failed.json',{'old_sha':b.old,'replacement_sha':b.new,'test_ids':b.nq['required_test_ids'],'required_positive_ids':b.nq['required_positive_ids'],'unreported_ids':b.nq['unreported_ids']});b.d['failed_ids']=b.ref('failed.json');self.reseal()
  self.inspector=patch.dict(sys.modules,{'final_supersession':SimpleNamespace(inspect=lambda *a:self.manifest)});self.inspector.start();self.addCleanup(self.inspector.stop)
 def reseal(self):
  b=self.b;b.save('oldturn/superseded.json',self.manifest);self.oldproof['partial_supersession']=b.ref('oldturn/superseded.json');marker={'sha':b.old,'browser_supersession':self.oldproof['partial_supersession']};b.save('oldturn/partial-marker.json',marker);b.save('shared/early-audit-overlap.json',marker);self.oldproof['marker']=b.ref('oldturn/partial-marker.json');b.reseal()
 def test_partial_failed_census_admits_publication_without_old_complete_or_pass(self):self.assertTrue(self.b.ready());self.assertFalse(self.b.closed());self.assertFalse(self.manifest['complete']);self.assertEqual(self.b.oq['status'],'running')
 def test_every_unreported_identity_retained_but_only_expected_positives_force_pass(self):self.assertNotIn(self.skip,self.b.nq['required_test_ids']);self.assertIn(self.skip,self.b.nq['required_case_census']);self.assertIn(self.skip,self.b.nq['unreported_ids']);self.assertTrue(self.b.ready())
 def test_actual_full_replacement_can_close_with_inherited_planned_skip(self):self.b.finish();self.assertTrue(self.b.closed());self.assertNotEqual(self.b.oq['status'],'done')
 def test_unreported_positive_skipped_on_replacement_never_closes(self):
  self.b.finish();report=json.loads((self.root/'newturn/report.json').read_text());report[self.unknown]='skipped';self.b.save('newturn/report.json',report);self.b.newp['reports'][0]['report']=self.b.ref('newturn/report.json');self.b.save('new-final-proof.json',self.b.newp);self.b.nq['repair_final_proof']=self.b.ref('new-final-proof.json');self.b.qsave();self.assertFalse(self.b.closed())
 def test_cannot_drop_unreported_positive(self):self.b.nq['required_test_ids']=[self.failed];self.b.qsave();self.assertFalse(self.b.ready())
 def test_cannot_drop_unreported_planned_skip_from_census(self):self.b.nq['required_case_census'].remove(self.skip);self.b.qsave();self.assertFalse(self.b.ready())
 def test_cannot_drop_unreported_planned_skip_from_unknown_export(self):self.b.nq['unreported_ids'].remove(self.skip);self.b.qsave();self.assertFalse(self.b.ready())
 def test_cannot_mark_partial_native_complete(self):self.b.save('oldturn/partial5.meta.json',{'sha':self.b.old,'fingerprint':'test-exact-fingerprint','complete':True,'source':'live'});self.manifest['reports']['5']['metadata']=self.b.ref('oldturn/partial5.meta.json');self.reseal();self.assertFalse(self.b.ready())
 def test_source_metadata_drift_refuses_even_when_resealed(self):self.b.save('oldturn/partial5.meta.json',{'sha':self.b.new,'fingerprint':'test-exact-fingerprint','complete':False,'source':'live'});self.manifest['reports']['5']['metadata']=self.b.ref('oldturn/partial5.meta.json');self.reseal();self.assertFalse(self.b.ready())
 def test_unknown_or_live_old_recovery_refuses(self):
  for state in ['active','unknown']:self.b.states[self.b.oldp['parent_unit']]=state;self.assertFalse(self.b.ready())
 def test_known_native_bad_cannot_disappear(self):self.manifest['known_bad']=[];self.reseal();self.assertFalse(self.b.ready())
 def test_unreported_native_id_cannot_disappear(self):self.manifest['unreported_ids']=[self.unknown];self.reseal();self.assertFalse(self.b.ready())
 def test_planned_skip_cannot_be_forced_positive_by_manifest(self):self.manifest['positive_required_test_ids'][self.skip]={'expected_status':'skipped','native_status':'unreported','reason':'unreported'};self.reseal();self.assertFalse(self.b.ready())
 def test_current_native_supersession_validator_refusal_blocks(self):
  with patch.dict(sys.modules,{'final_supersession':SimpleNamespace(inspect=lambda *a:(_ for _ in ()).throw(ValueError('actual source/job/plan differs')))}):self.assertFalse(self.b.ready())
 def test_partial_marker_cannot_use_unsealed_approval(self):self.b.save('shared/early-audit-overlap.json',{});self.assertFalse(self.b.ready())
 def test_partial_preparation_exports_all_unknown_and_keeps_global_pending(self):
  b=self.b;b.save('partial-preparation-failed.json',R.exported_failures(b.old,None,b.nq['required_test_ids'],{self.failed:'failed',self.unknown:'unreported',self.skip:'unreported'}));b.save('shared/failed-final-preparation.json',{'version':1,'approved':True,'approved_by':'coordinator','old_sha':b.old,'old_final':self.oldproof,'old_gate_receipts':b.d['old_gate_receipts'],'failed_ids':b.ref('partial-preparation-failed.json')});result=R.preparation_ready(b.r,b.state);self.assertFalse(result['old_native_complete']);self.assertEqual(result['unreported_ids'],sorted([self.skip,self.unknown]));self.assertFalse(result['allows_publication'])
 def test_explicit_empty_original_oom_log_is_retained_without_faking_output(self):
  import hashlib
  p=self.b.save('oldturn/original-oom-empty.log','',raw=True);self.manifest['proof'].append({'path':str(p),'sha256':hashlib.sha256(b'').hexdigest(),'bytes':0,'retained_original_failed_log':True});self.reseal();self.assertTrue(self.b.ready());self.assertEqual(p.read_bytes(),b'')
 def test_ordinary_empty_native_artifact_cannot_use_failed_log_exception(self):
  p=self.b.save('oldturn/empty-native.json','',raw=True);self.manifest['reports']['5']['report']=self.b.ref('oldturn/empty-native.json');self.reseal();self.assertFalse(self.b.ready())

 def test_reviewable_proposal_path_validates_without_live_authority_write(self):
  b=self.b;b.save('proposal-failed.json',R.exported_failures(b.old,None,b.nq['required_test_ids'],{self.failed:'failed',self.unknown:'unreported',self.skip:'unreported'}));p=b.save('reviewable-proposal.json',{'version':1,'approved':True,'approved_by':'coordinator','old_sha':b.old,'old_final':self.oldproof,'old_gate_receipts':b.d['old_gate_receipts'],'failed_ids':b.ref('proposal-failed.json')});result=R.preparation_ready(b.r,b.state,descriptor_path=p);self.assertFalse(result['allows_publication']);self.assertFalse((b.r/'shared/failed-final-preparation.json').exists())
 def test_foreign_preparation_proposal_path_refuses(self):
  with self.assertRaises(ValueError):R.preparation_ready(self.b.r,self.b.state,descriptor_path=self.b.r.parent/'foreign-proposal.json')

if __name__=='__main__':unittest.main()
