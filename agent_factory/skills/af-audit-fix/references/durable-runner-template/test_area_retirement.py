from pathlib import Path
import hashlib,json,unittest
import test_final_repair as Fixtures
import area_retirement as R
class AreaRetirement(unittest.TestCase):
 def setUp(self):
  self.b=Fixtures.RepairRoute('test_complete_failed_census_admits_publication_but_never_completion');self.b.setUp();self.addCleanup(self.b.doCleanups);b=self.b;self.r=b.r;self.run=b.run;self.calls=[];self.active=[]
  cfg=json.loads((self.r/'shared/final-repair-config.json').read_text());cfg['area_job_prefix']='sample-area-job-';b.save('shared/final-repair-config.json',cfg);b.d['configuration']=b.ref('shared/final-repair-config.json')
  sources=[]
  for area,lane in [('permission','2'),('competition','3')]:
   p=b.save('sources/'+area+'/integration-readiness.json',{'source_sha':b.new});unit='sample-producer-'+area+'.service';b.states[unit]='inactive';b.save('sources/'+area+'/manifest.json',{'unit':unit,'lane':lane});sources.append({'area':area,'sha':b.new,'proof_path':str(p),'proof_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'required_ids':['area-'+area]})
  approval={'approved':True,'target_branch':'sample-landing','sources':sources,'lane':'2'};b.save('integration/source-approved-request.json',approval);b.d['approved_request']=b.ref('integration/source-approved-request.json');b.save('integration/approved-request.json',{**approval,'failed_final_repair_transition':b.ref('transition.json')});b.reseal();b.g('branch','-f','sample-landing',b.new)
  self.unit='sample-integrator-joint.service';b.states[self.unit]='inactive';b.save('integration/manifest.json',{'unit':self.unit,'job_item':'permission'});script=b.save('integration/finish.py','# retained bounded transaction\n',raw=True);gate=b.save('integration/aggregate-gates.json',{'aggregate_sha':b.new})
  self.ret={'aggregate_sha':b.new,'finish_script':str(script),'finish_script_sha256':hashlib.sha256(script.read_bytes()).hexdigest(),'request_path':str(self.run/'approved-request.json'),'request_sha256':hashlib.sha256((self.run/'approved-request.json').read_bytes()).hexdigest(),'gate_manifest':str(gate),'retired_lanes':['2','3'],'required_ids':['area-permission','area-competition']};self.save_ret()
  b.save('shared/recovery-leases.json',{'2':{'unit':self.unit},'3':{'unit':'sample-producer-competition.service'}});b.save('shared/lane-reservations.json',{'lanes':{'2':{'recovery_unit':self.unit},'3':{'recovery_unit':'sample-producer-competition.service'}}})
 def save_ret(self):
  b=self.b;p=b.save('integration/retirement-request.json',self.ret);b.save('integration/result.json',{'status':'ready-for-retirement','aggregate_sha':b.new,'gate_manifest':self.ret['gate_manifest'],'retirement_request_sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
 def source(self,d,repo):
  self.calls.append(('source',str(d)));area=Path(d).name;return {'sha':self.b.new,'required_ids':['area-'+area]}
 def aggregate(self,path,repo,sha):self.calls.append(('aggregate',sha));self.assertEqual(sha,self.b.new)
 def gates(self,prefix):return [x for x in self.active if x.startswith(prefix)]
 def ready(self):return R.ready(self.r,self.run,self.ret,source_validator=self.source,aggregate_validator=self.aggregate,gate_census=self.gates,unit_state=self.b.state)
 def test_joint_published_area_can_retire_both_lanes_while_global_final_pending(self):
  self.assertTrue(self.ready());self.assertEqual(len([x for x in self.calls if x[0]=='source']),2);self.assertFalse(self.b.closed());self.assertEqual(self.b.nq['status'],'queued')
 def test_unpublished_aggregate_cannot_retire(self):self.b.g('branch','-f','sample-landing',self.b.old);self.assertFalse(self.ready())
 def test_live_or_unknown_integrator_cannot_retire(self):
  for s in ['active','unknown']:self.b.states[self.unit]=s;self.assertFalse(self.ready())
 def test_live_or_unknown_source_cannot_retire(self):
  for s in ['active','unknown']:self.b.states['sample-producer-competition.service']=s;self.assertFalse(self.ready())
 def test_source_or_integrator_gate_job_blocks(self):self.active=['sample-area-job-competition-fresh.service'];self.assertFalse(self.ready())
 def test_source_proof_hash_drift_blocks(self):self.b.save('sources/competition/integration-readiness.json',{});self.assertFalse(self.ready())
 def test_source_validator_failure_blocks(self):self.source=lambda *a:(_ for _ in ()).throw(ValueError('required semantic proof failed'));self.assertFalse(self.ready())
 def test_aggregate_validator_failure_blocks(self):self.aggregate=lambda *a:(_ for _ in ()).throw(ValueError('formal merged gate failed'));self.assertFalse(self.ready())
 def test_transaction_hash_drift_blocks(self):self.b.save('integration/finish.py','other transaction',raw=True);self.assertFalse(self.ready())
 def test_retirement_request_hash_drift_blocks(self):self.ret['retired_lanes']=['2'];self.b.save('integration/retirement-request.json',self.ret);self.assertFalse(self.ready())
 def test_cannot_omit_approved_source_lane_even_with_resealed_request(self):self.ret['retired_lanes']=['2'];self.save_ret();self.assertFalse(self.ready())
 def test_cannot_retire_foreign_lane(self):self.ret['retired_lanes'].append('4');self.save_ret();self.assertFalse(self.ready())
 def test_cannot_close_pending_global_final_as_area_queue(self):self.ret['required_ids'].append(self.b.nq['id']);self.save_ret();self.assertFalse(self.ready())
 def test_foreign_source_lane_ownership_blocks(self):self.b.save('shared/recovery-leases.json',{'2':{'unit':self.unit},'3':{'unit':'foreign'}});self.assertFalse(self.ready())
 def test_missing_required_corrected_final_blocks(self):self.b.nq['required']=False;self.b.qsave();self.assertFalse(self.ready())
 def test_source_request_cannot_change_after_publication(self):
  d=json.loads((self.run/'approved-request.json').read_text());d['sources']=d['sources'][:1];self.b.save('integration/approved-request.json',d);self.ret['request_sha256']=hashlib.sha256((self.run/'approved-request.json').read_bytes()).hexdigest();self.save_ret();self.assertFalse(self.ready())
 def completed(self):
  b=self.b;b.save('integration/finish-exit.json',{'rc':0});b.save('integration/retirement-result.json',{'aggregate_sha':b.new,'retired_lanes':['2','3']});b.save('shared/recovery-leases.json',{});b.save('shared/lane-reservations.json',{'lanes':{}})
  rows=[b.oq,b.nq]+[{'id':i,'required':True,'status':'done','landed_sha':b.new,'evidence':['actual-retirement']} for i in self.ret['required_ids']];b.save('shared/consolidation-queue.jsonl',''.join(json.dumps(x)+'\n' for x in rows),raw=True)
 def test_completed_area_transaction_idempotently_verifies_with_global_pending(self):self.completed();self.assertTrue(self.ready());self.assertFalse(self.b.closed())
 def test_completed_transaction_cannot_keep_reserved_source_lane(self):self.completed();self.b.save('shared/lane-reservations.json',{'lanes':{'3':{'recovery_unit':'sample-producer-competition.service'}}});self.assertFalse(self.ready())
 def test_completed_transaction_cannot_hide_pending_area_id(self):
  self.completed();rows=[json.loads(x) for x in (self.r/'shared/consolidation-queue.jsonl').read_text().splitlines()];rows[-1]['status']='running';self.b.save('shared/consolidation-queue.jsonl',''.join(json.dumps(x)+'\n' for x in rows),raw=True);self.assertFalse(self.ready())

if __name__=='__main__':unittest.main()
