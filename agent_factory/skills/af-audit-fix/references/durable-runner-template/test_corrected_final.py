import copy,json,unittest
from pathlib import Path
from unittest.mock import patch
import corrected_final as C
import test_area_retirement as A
import test_final_repair as Fixtures
class CorrectedFinal(unittest.TestCase):
 def setUp(self):
  original=Fixtures.RepairRoute.listdata
  def listing(obj):
   data=original(obj);suite=data['suites'][0];suite['file']=suite['title']='e2e/safety-net/specs/a.spec.ts'
   for spec in suite['specs']:spec['file']=suite['file']
   return data
  self.a=A.AreaRetirement('test_joint_published_area_can_retire_both_lanes_while_global_final_pending')
  with patch.object(Fixtures.RepairRoute,'listdata',listing):self.a.setUp()
  self.addCleanup(self.a.doCleanups);self.b=b=self.a.b;self.r=b.r;cfg=json.loads((self.r/'shared/final-repair-config.json').read_text());cfg.update(project_dir='sample-app',browser_spec_dir='e2e/safety-net/specs',playwright_config='e2e/safety-net/playwright.config.ts');b.save('shared/final-repair-config.json',cfg);b.d['configuration']=b.ref('shared/final-repair-config.json');b.reseal();self.unit='sample-job-final-corrected.service';b.states[self.unit]='active'
  b.save('newturn/jobs/corrected.json',{'unit':self.unit,'turn_dir':str(self.r/'newturn')})
  state=json.loads((self.r/'debt-campaign/state.json').read_text());state['items']['final-gate'].update(lane='5',branch='sample-landing');b.save('debt-campaign/state.json',state)
  b.save('integration/finish-exit.json',{'rc':0});b.save('integration/retirement-result.json',{'aggregate_sha':b.new,'retired_lanes':['2','3']})
  rows=[b.oq,b.nq]+[{'id':i,'required':True,'status':'done','landed_sha':b.new,'evidence':['retirement']} for i in self.a.ret['required_ids']];b.save('shared/consolidation-queue.jsonl',''.join(json.dumps(x)+'\n' for x in rows),raw=True)
  b.save('shared/recovery-leases.json',{'5':{'unit':self.unit}});b.save('shared/lane-reservations.json',{'lanes':{'5':{'recovery_unit':self.unit,'item':'final-gate'}}})
  b.save('repo.git/sample-app/e2e/safety-net/specs/a.spec.ts','// collection fixture\n',raw=True)
  b.save('newturn/specs.txt','e2e/safety-net/specs/a.spec.ts\n',raw=True)
  self.spec={'schema':1,'owner_authorized':True,'lane':'5','batch_files':4,'memory_max_bytes':C.CAP,'floor_mb':6500,'unit':self.unit,'sha':b.new,'tree':str(self.r/'repo.git'),'turn_dir':str(self.r/'newturn'),'queue_id':b.nq['id'],'transition':b.ref('transition.json'),'list':b.ref('newturn/list.json'),'specs':b.ref('newturn/specs.txt'),'retirement_request':b.ref('integration/retirement-request.json'),'retirement_result':b.ref('integration/retirement-result.json'),'retirement_exit':b.ref('integration/finish-exit.json')}
  b.save('shared/corrected-final-lease.json',self.spec)
 def check(self):return C.contract(self.r,self.spec,state=self.b.state,self_group='/user.slice/'+self.unit,available_mb=9000)
 def refuses(self):
  with self.assertRaises((ValueError,KeyError,OSError)):self.check()
 def test_accepts_exact_pending_full_on_sole5_after_area_retirement(self):self.assertEqual(len(self.check()[0]),2);self.assertFalse(self.b.closed())
 def test_audit_lane4_and_reused_source_lane_do_not_block(self):
  self.b.states['sample-audit.service']='active';self.b.save('shared/recovery-leases.json',{'3':{'unit':'sample-audit.service'}});self.assertEqual(len(self.check()[0]),2)
 def test_later_verified_target_descendant_does_not_invalidate_isolated_final(self):
  b=self.b;b.g('branch','sample-owner',b.new);data=json.loads((self.r/'debt-campaign/state.json').read_text());data['items']['final-gate']['branch']='sample-owner';b.save('debt-campaign/state.json',data)
  b.save('repo.git/runtime.txt','later verified repair',raw=True);b.g('add','runtime.txt');b.g('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','later repair');b.g('branch','-f','sample-landing',b.g('rev-parse','HEAD'));self.assertEqual(len(self.check()[0]),2)
 def test_unrelated_target_cannot_satisfy_publication_ancestry(self):self.b.g('branch','-f','sample-landing',self.b.old);self.refuses()

 def test_no_owner_authority_refuses(self):self.spec['owner_authorized']=False;self.refuses()
 def test_other_lane_refuses(self):self.spec['lane']='4';self.refuses()
 def test_unbounded_or_altered_cap_refuses(self):self.spec['memory_max_bytes']=0;self.refuses()
 def test_changed_batch_contract_refuses(self):self.spec['batch_files']=8;self.refuses()
 def test_lowered_floor_refuses(self):self.spec['floor_mb']=6400;self.refuses()
 def test_actual_low_memory_refuses(self):
  with self.assertRaises(ValueError):C.contract(self.r,self.spec,state=self.b.state,self_group='/'+self.unit,available_mb=6499)
 def test_foreign_self_cgroup_refuses(self):
  with self.assertRaises(ValueError):C.contract(self.r,self.spec,state=self.b.state,self_group='/foreign.service',available_mb=9000)
 def test_self_job_unknown_refuses(self):self.b.states[self.unit]='unknown';self.refuses()
 def test_source_sha_refuses(self):self.spec['sha']=self.b.old;self.refuses()
 def test_driver_lane_refuses(self):
  data=json.loads((self.r/'debt-campaign/state.json').read_text());data['items']['final-gate']['lane']='4';self.b.save('debt-campaign/state.json',data);self.refuses()
 def test_foreign_lane5_reservation_refuses(self):self.b.save('shared/lane-reservations.json',{'lanes':{'5':{'recovery_unit':'foreign','item':'final-gate'}}});self.refuses()
 def test_lease_identity_refuses(self):self.b.save('shared/corrected-final-lease.json',{});self.refuses()
 def test_retirement_seal_refuses(self):self.b.save('integration/retirement-result.json',{});self.refuses()
 def test_failed_retirement_even_when_resealed_refuses(self):self.b.save('integration/finish-exit.json',{'rc':1});self.spec['retirement_exit']=self.b.ref('integration/finish-exit.json');self.refuses()
 def test_area_lease_not_released_refuses(self):self.b.save('shared/recovery-leases.json',{'3':{'unit':'sample-producer-competition.service'}});self.refuses()
 def test_live_original_source_refuses(self):self.b.states['sample-producer-competition.service']='active';self.refuses()
 def test_area_queue_not_complete_refuses(self):
  rows=[json.loads(x) for x in (self.r/'shared/consolidation-queue.jsonl').read_text().splitlines()];rows[-1]['status']='running';self.b.save('shared/consolidation-queue.jsonl',''.join(json.dumps(x)+'\n' for x in rows),raw=True);self.refuses()
 def test_trimmed_full_selection_refuses(self):self.b.save('newturn/list.json',{'suites':[]});self.spec['list']=self.b.ref('newturn/list.json');self.refuses()
 def test_weakened_positive_expectation_refuses(self):
  data=json.loads((self.r/'newturn/list.json').read_text());data['suites'][0]['specs'][0]['tests'][0]['expectedStatus']='skipped';self.b.save('newturn/list.json',data);self.spec['list']=self.b.ref('newturn/list.json');self.refuses()
 def execute(self,mode='passed'):
  import argparse,subprocess
  from unittest.mock import MagicMock
  F,G=C.R.modules(self.r);expected=F.census(json.loads((self.r/'newturn/list.json').read_text()));files=['e2e/safety-net/specs/a.spec.ts'];self.spec['out']=str(self.r/'newturn/corrected-results.json');path=self.b.save('spec.json',self.spec)
  def process(cmd,**kw):
   if cmd[:2]==['bash','-c']:
    data=json.loads((self.r/'newturn/list.json').read_text())
    if mode=='bad-list':data={'suites':[]}
    json.dump(data,kw['stdout'])
   return subprocess.CompletedProcess(cmd,0)
  def resolve(args,log,runner):
   report={k:('passed' if v=='passed' else 'skipped') for k,v in expected.items()}
   if mode=='positive-skip':report[next(k for k,v in expected.items() if v=='passed')]='skipped'
   runner('playwright',Path(args.tree),'',args.specs,args.lane)
   self.b.save('newturn/corrected-results.json',report);self.b.save('newturn/corrected-results.json.meta.json',{'sha':self.b.new,'complete':mode!='incomplete','source':'live','fingerprint':'fp'})
   return 0,{'complete':mode!='incomplete'}
  with patch('base_cache.PROJ','sample-app'),patch.object(C,'contract',return_value=(expected,files)),patch.object(C,'available_mb',return_value=9000),patch('base_cache.candidate_identity'),patch('base_cache.fingerprint',return_value='fp'),patch('base_cache.resolve_candidate',side_effect=resolve),patch('base_cache.run_playwright',return_value={}) as browser,patch.object(F,'check_cheap'),patch.object(F,'stack_ready') as health,patch.object(C.subprocess,'run',side_effect=process),patch.object(C.subprocess,'check_output',return_value=str(C.CAP)):
   value=C.run(self.r,path);self.assertEqual(browser.call_args.args[2],'5');self.assertFalse(browser.call_args.kwargs['prepare']);self.assertEqual(health.call_args.args[1],'5');return value
 def test_normal_runner_executes_only5_and_preserves_native_source(self):self.assertEqual(self.execute(),0);self.assertTrue((self.r/'newturn/corrected-admission.json').exists())
 def test_fresh_collection_difference_refuses_before_browser(self):
  with self.assertRaises(ValueError):self.execute('bad-list')
 def test_native_positive_skip_refuses_final(self):
  with self.assertRaises(ValueError):self.execute('positive-skip')
 def test_native_incomplete_refuses_final(self):
  with self.assertRaises(ValueError):self.execute('incomplete')

if __name__=='__main__':unittest.main()
