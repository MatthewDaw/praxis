import copy,json,tempfile,unittest,sys,types
from pathlib import Path
from unittest.mock import patch
import corrected_prepublication as P,corrected_shards as S,corrected_handoff as H,repair_watch as W

class FrozenAdmission(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.r=Path(self.tmp.name);(self.r/'shared').mkdir();(self.r/'run').mkdir();(self.r/'tree/mvpvu/e2e/safety-net/specs').mkdir(parents=True);self.sha='a'*40;self.unit='sample-job-final-full.service'
  self.save('shared/final-repair-config.json',dict(schema=1,repo_dir='repo.git',campaign_dir='debt-campaign',job_prefix='sample-job-final-',queue_prefix='sample-final-',target_branch='sample-target',project_dir='mvpvu',browser_spec_dir='e2e/safety-net/specs',playwright_config='e2e/safety-net/playwright.config.ts'))
  self.save('run/manifest.json',dict(unit='integrator.service',worktree=str(self.r/'integrator')))
  self.desc=dict(schema=1,approved=True,approved_by='coordinator',sha=self.sha,lane3_dedicated_to_corrected_full=True,no_future_lane3_jobs=True,integrator_browser_lane='2');self.save('run/corrected-prepublication-source.json',self.desc)
  self.ids={'a.spec.ts::a::':'passed','a.spec.ts::b::':'skipped'};self.save('typed.json',dict(positive_required_test_ids={'a.spec.ts::a::':{}}));self.prep=dict(approved=True,approved_by='coordinator',old_sha='b'*40,old_final=dict(partial_supersession=W.ref(self.r/'typed.json')));self.save('prep.json',self.prep)
  self.save('tree/mvpvu/e2e/safety-net/specs/a.spec.ts','fixture',raw=True);self.save('specs.txt','e2e/safety-net/specs/a.spec.ts\n',raw=True);self.save('list.json',dict(suites=[dict(title='',file='a.spec.ts',specs=[dict(title=n,file='a.spec.ts',tests=[dict(projectName='',expectedStatus=e)])for n,e in [('a','passed'),('b','skipped')]])]))
  refs={}
  for tier in ['typecheck','unit','debt']:
   self.save(tier+'.jsonl',json.dumps(dict(tree='tree',tier=tier,rc=0))+'\n',raw=True);refs[tier]=W.ref(self.r/(tier+'.jsonl'))
  self.save('cheap.json',refs)
  self.spec=dict(schema=1,prepublication=True,owner_authorized=True,lane='5',batch_files=4,memory_max_bytes=P.C.CAP,floor_mb=6500,sha=self.sha,tree=str(self.r/'tree'),turn_dir=str(self.r/'td'),unit=self.unit,queue_id='sample-final-'+self.sha,integration_run=str(self.r/'run'),source_approval=W.ref(self.r/'run/corrected-prepublication-source.json'),preparation=W.ref(self.r/'prep.json'),cheap_gates=W.ref(self.r/'cheap.json'),list=W.ref(self.r/'list.json'),specs=W.ref(self.r/'specs.txt'))
  for target,kwargs in [('base_cache.candidate_identity',{}),('gate_order.tree_key',{'return_value':'tree'}),('final_repair.census',{'return_value':(self.ids,{})})]:
   p=patch(target,**kwargs);p.start();self.addCleanup(p.stop)
 def save(self,name,value,raw=False):
  p=self.r/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(value if raw else json.dumps(value));return p
 def check(self):return P.validate(self.r,self.spec,state=lambda unit:'inactive')
 def reseal_desc(self):self.save('run/corrected-prepublication-source.json',self.desc);self.spec['source_approval']=W.ref(self.r/'run/corrected-prepublication-source.json')
 def refuses(self):self.assertRaises((ValueError,KeyError,OSError),self.check)
 def test_exact_frozen_source_preserves_all_identities(self):self.assertEqual(self.check()[0],self.ids)
 def test_no_approval_refuses(self):self.desc['approved']=False;self.reseal_desc();self.refuses()
 def test_integrator_may_use3_refuses(self):self.desc['no_future_lane3_jobs']=False;self.reseal_desc();self.refuses()
 def test_foreign_integrator_lane_refuses(self):self.desc['integrator_browser_lane']='3';self.reseal_desc();self.refuses()
 def test_live_mutable_integrator_tree_refuses(self):self.save('run/manifest.json',dict(worktree=self.spec['tree']));self.refuses()
 def test_descriptor_byte_drift_refuses(self):self.save('run/corrected-prepublication-source.json',{});self.refuses()
 def test_lower_memory_floor_refuses(self):self.spec['floor_mb']=6499;self.refuses()
 def test_unbounded_memory_refuses(self):self.spec['memory_max_bytes']=0;self.refuses()
 def test_omitted_old_identity_refuses(self):self.ids['missing.spec.ts::missing::']='passed';self.refuses()
 def test_positive_weakened_to_skip_refuses(self):
  data=json.loads((self.r/'list.json').read_text());data['suites'][0]['specs'][0]['tests'][0]['expectedStatus']='skipped';self.save('list.json',data);self.spec['list']=W.ref(self.r/'list.json');self.refuses()
 def test_failed_cheap_gate_refuses_even_resealed(self):
  self.save('unit.jsonl',json.dumps(dict(tree='tree',tier='unit',rc=1))+'\n',raw=True);refs=json.loads((self.r/'cheap.json').read_text());refs['unit']=W.ref(self.r/'unit.jsonl');self.save('cheap.json',refs);self.spec['cheap_gates']=W.ref(self.r/'cheap.json');self.refuses()
 def test_skipped_cheap_gate_refuses(self):
  self.save('unit.jsonl',json.dumps(dict(tree='tree',tier='unit',rc=0,skipped=True))+'\n',raw=True);refs=json.loads((self.r/'cheap.json').read_text());refs['unit']=W.ref(self.r/'unit.jsonl');self.save('cheap.json',refs);self.spec['cheap_gates']=W.ref(self.r/'cheap.json');self.refuses()
 def test_completion_waits_actual_publication(self):self.assertRaises((ValueError,OSError,KeyError),H.collect,self.r,self.spec,self.r/'td',state=lambda u:'inactive')
 def test_whole_files_are_disjoint_and_complete(self):
  expected={f'{f}.spec.ts::{n}::':'passed'for f in ['a','b','c']for n in range(3)};files=[f'e2e/safety-net/specs/{f}.spec.ts'for f in ['a','b','c']];p=S.partition(expected,files)
  self.assertFalse(set(p['ids']['3'])&set(p['ids']['5']));self.assertEqual(set(p['ids']['3'])|set(p['ids']['5']),set(expected));self.assertEqual(set(p['files']['3'])|set(p['files']['5']),set(files))
 def test_invalid_timing_cannot_create_forecast(self):self.assertRaises(ValueError,S.partition,self.ids,['e2e/safety-net/specs/a.spec.ts'],{'e2e/safety-net/specs/a.spec.ts':float('nan')})
 def test_sublease_retains_original_area_lease_and_reservation(self):
  (self.r/'td').mkdir();self.save('debt-campaign/campaign.lock','',raw=True)
  for f in ['hotspots.lock','final-browser-leases.lock','final.lock']:self.save('shared/'+f,'',raw=True)
  primary=dict(owner='recovery helper',recovery_unit='integrator.service',item='competition',required_ids=['original-area']);self.save('shared/lane-reservations.json',dict(lanes={'3':primary,'5':dict(item='final-gate',recovery_unit=self.unit)}));self.save('shared/recovery-leases.json',{'3':dict(unit='integrator.service',required_ids=['original-area'])});before=(self.r/'shared/recovery-leases.json').read_bytes();self.save('shared/final-browser-leases.json',{});self.save('td/spec.json',self.spec);self.save('shared/corrected-final-shards-authority.json',{'approved':True});plan=dict(units={'5':self.unit,'3':'sample-job-final-full-lane3.service'})
  with patch.object(S,'authority',return_value=(self.spec,plan,{})),patch.object(S.C,'claim'),patch.object(S,'ownership'),patch.object(P,'lane3_available',return_value=True):S.claim(self.r,self.r/'td/spec.json',lambda u:'inactive','/slice/'+self.unit)
  entry=json.loads((self.r/'shared/lane-reservations.json').read_text())['lanes']['3'];self.assertEqual({k:entry[k]for k in primary},primary);self.assertEqual((self.r/'shared/recovery-leases.json').read_bytes(),before)
  with patch.object(S,'authority',return_value=(self.spec,plan,{})):
   successor=P.successor(self.r,'3',entry);self.assertEqual(successor['recovery_unit'],plan['units']['3']);entry['corrected_full_successor']['sha']='f'*40;self.assertRaises(ValueError,P.successor,self.r,'3',entry)

 def native_shard(self,mode='passed'):
  import argparse,subprocess,types,base_cache as B,final_browser as F,gate_compare as G
  td=self.r/'td';(td/'jobs').mkdir(parents=True);unit='sample-job-final-full-lane3.service';self.save('td/jobs/child.json',dict(unit=unit));plan=dict(units={'5':self.unit,'3':unit},files={'3':['e2e/safety-net/specs/a.spec.ts']},ids={'3':list(self.ids)});self.save('td/spec.json',self.spec);fake=types.SimpleNamespace(census=F.census,unit_state=lambda unit:'active',check_cheap=lambda *a:None,stack_ready=lambda *a:None,union=F.union)
  original_path=Path
  def path(value):
   if str(value)=='/proc/self/cgroup':return types.SimpleNamespace(read_text=lambda:'0::/user.slice/'+(unit if mode!='foreign-self' else 'foreign.service'))
   return original_path(value)
  def process(cmd,**kw):
   if cmd[:2]==['bash','-c']:json.dump(json.loads((self.r/'list.json').read_text()),kw['stdout'])
   return subprocess.CompletedProcess(cmd,0,stdout='',stderr='')
  def native(args,log,runner):
   runner('playwright',Path(args.tree),'',args.specs,args.lane);report={k:v for k,v in self.ids.items()};report[next(iter(report))]='skipped' if mode=='positive-skip' else 'failed' if mode=='failed' else 'passed';Path(args.out).write_text(json.dumps(report));Path(str(args.out)+'.meta.json').write_text(json.dumps(dict(sha=self.sha,fingerprint='fp',complete=mode!='incomplete')));return 0,dict(complete=mode!='incomplete')
  with patch.object(S,'authority',return_value=(self.spec,plan,{'plan':{'path':'plan','sha256':'seal'}})),patch.object(S,'ownership'),patch.object(S,'warm_barrier',return_value=True),patch.object(S.R,'modules',return_value=(fake,G)),patch.object(S,'Path',side_effect=path),patch.object(S.C,'available_mb',return_value=9000),patch.object(S.subprocess,'run',side_effect=process),patch.object(S.subprocess,'check_output',return_value=str(S.C.CAP)),patch.object(B,'candidate_identity'),patch.object(B,'fingerprint',return_value='fp'),patch.object(B,'resolve_candidate',side_effect=native),patch.object(B,'run_playwright',return_value={}) as browser:
   rc=S.shard(self.r,td/'spec.json','3');self.assertEqual(browser.call_args.args[2],'3');self.assertFalse(browser.call_args.kwargs['prepare']);return rc
 def test_native_shard_uses_normal_runner_exact3_and_restores_stack(self):self.assertEqual(self.native_shard(),0);self.assertEqual(json.loads((self.r/'td/shard-3-cleanup.json').read_text())['rc'],0)
 def test_native_shard_positive_skip_preserves_failure(self):self.assertRaises(ValueError,self.native_shard,'positive-skip');self.assertTrue((self.r/'td/shard-3-results.json').exists());self.assertTrue((self.r/'td/shard-3-cleanup.json').exists())
 def test_native_shard_failure_preserves_failure(self):self.assertRaises(ValueError,self.native_shard,'failed');self.assertTrue((self.r/'td/shard-3-results.json').exists())
 def test_native_shard_incomplete_refuses(self):self.assertRaises(ValueError,self.native_shard,'incomplete')
 def test_native_shard_foreign_cgroup_refuses_before_browser(self):self.assertRaises(ValueError,self.native_shard,'foreign-self');self.assertFalse((self.r/'td/shard-3-results.json').exists())
 def test_source_copy_can_prepare_while_cheap_pending_without_native_authority(self):
  import subprocess
  self.desc['lane3_stack_unit']='sample-lane@3.service';self.reseal_desc();self.save('run/turn-01/aggregate.sha',self.sha+'\n',raw=True)
  with patch.object(P.subprocess,'run',return_value=subprocess.CompletedProcess([],0,stdout=str(self.r/'tree')+'\n',stderr='')),patch('gate_order.rows',return_value=[]):
   self.assertRaises(ValueError,P.prepare,self.r,self.r/'run',state=lambda u:'inactive')
  self.assertTrue((self.r/'shared/corrected-final-source-preparations'/self.sha/'prepared.json').exists());self.assertFalse((self.r/'debt-campaign/turns').exists());self.assertFalse((self.r/'shared/corrected-final-authority.json').exists());self.assertFalse((self.r/'shared/final-browser-leases.json').exists())
 def batch_workers(self,workers=2,authorized=True,available=9000):
  import base_cache as B,subprocess
  from unittest.mock import Mock
  tree=self.r/'tree';commands=[];report=tree/'mvpvu/e2e/safety-net/results/basecache-123-fixed/report.json';original=Path
  def path(value):
   if str(value)=='/proc/meminfo':return types.SimpleNamespace(read_text=lambda:'MemAvailable: '+str(available*1024)+' kB\n')
   return original(value)
  class Process:
   def __init__(self,args,**kw):commands.append(args)
   def wait(self,**kw):report.write_text(json.dumps({'a.spec.ts::a::':'passed'}));return 0
  with patch.dict(sys.modules,{'readonly_parallel':types.SimpleNamespace(authorized=lambda *args:authorized)}),patch.object(B,'PROJ','mvpvu',create=True),patch.object(B,'PW','e2e/safety-net',create=True),patch.object(B,'playwright_preflight',return_value=True,create=True),patch.object(B.subprocess,'run',return_value=subprocess.CompletedProcess([],0,stdout='export TEST_ORIGIN=http://127.0.0.1\n',stderr='')),patch.object(B.subprocess,'Popen',Process),patch.object(B.time,'time',return_value=123),patch.object(B.uuid,'uuid4',return_value=types.SimpleNamespace(hex='fixed')),patch.object(B,'Path',side_effect=path):
   result=B.run_playwright(tree,['e2e/safety-net/specs/a.spec.ts'],'3',lambda value:None,'final-gate',prepare=False,workers=workers,readonly_authority={'path':'proof','sha256':'seal'},source_sha=self.sha)
  return result,commands
 def test_readonly_workers2_requires_authority_and_preserves_native_ids(self):
  result,commands=self.batch_workers();self.assertEqual(result,{'a.spec.ts::a::':'passed'});self.assertIn('--workers=2',commands[0][-1])
 def test_mutating_or_stale_worker_authority_never_launches(self):result,commands=self.batch_workers(authorized=False);self.assertIsNone(result);self.assertFalse(commands)
 def test_parallel_worker_memory_floor_never_launches(self):result,commands=self.batch_workers(available=6499);self.assertIsNone(result);self.assertFalse(commands)
 def test_unbounded_worker_count_never_launches(self):result,commands=self.batch_workers(workers=3);self.assertIsNone(result);self.assertFalse(commands)
 def test_serial_worker_default_ignores_parallel_flag(self):result,commands=self.batch_workers(workers=1,authorized=False);self.assertTrue(result);self.assertNotIn('--workers=2',commands[0][-1])
 def test_grouped_batches_keep_all_missing_files_and_serial_group_separate(self):
  import base_cache as B
  groups=[['a','c','e'],['b','d']];self.assertEqual(B.candidate_batches(['a','b','c','d','e'],['a','b','d','e'],2,groups),[['a','e'],['b','d']])
 def test_grouped_batches_refuse_omission(self):
  import base_cache as B
  self.assertRaises(ValueError,B.candidate_batches,['a','b'],['a','b'],4,[['a']])
 def test_grouped_batches_refuse_duplicate(self):
  import base_cache as B
  self.assertRaises(ValueError,B.candidate_batches,['a','b'],['a','b'],4,[['a','b'],['a']])
 def test_grouped_batches_refuse_foreign_file(self):
  import base_cache as B
  self.assertRaises(ValueError,B.candidate_batches,['a','b'],['a','b'],4,[['a','c']])
 def test_grouped_batches_legacy_order_preserved(self):
  import base_cache as B
  self.assertEqual(B.candidate_batches(['a','b','c'],['a','c'],1),[['a'],['c']])
 def test_two_cold_stack_reserves_keep6500host_floor(self):self.assertEqual(S.projected_warmup_memory(self.spec,10900)['required_mb'],10900)
 def test_two_stack_projected_low_memory_refuses(self):self.assertRaises(ValueError,S.projected_warmup_memory,self.spec,10899)
 def test_projected_memory_cannot_lower_host_floor(self):self.assertRaises(ValueError,S.projected_warmup_memory,dict(self.spec,floor_mb=6499),10900)
 def barrier(self,mode='ready'):
  import subprocess
  td=self.r/'td';td.mkdir();self.save('td/spec.json',self.spec);p=dict(units={'5':self.unit,'3':'sample-job-final-child.service'})
  if mode!='missing':self.save('td/shard-5-warmed.json',dict(sha=self.sha,unit=self.unit,lane='5',source_spec=W.ref(td/'spec.json')))
  fake=types.SimpleNamespace(stack_ready=lambda *args:True);clocks=[0,1000]if mode=='missing'else[0,0,200]
  with patch.object(S.R,'modules',return_value=(fake,None)),patch.object(S.subprocess,'run',return_value=subprocess.CompletedProcess([],0,stdout=json.dumps({'Action':'connect'})if mode=='network'else'',stderr='')),patch.object(S.time,'monotonic',side_effect=clocks):return S.warm_barrier(self.r,self.spec,p,'3')
 def test_both_source_stacks_and_all_network_quiet_admit_browser(self):self.assertTrue(self.barrier());self.assertTrue((self.r/'td/shard-3-precase-barrier.json').exists())
 def test_missing_peer_stack_never_admits_browser(self):self.assertRaises(ValueError,self.barrier,'missing');self.assertFalse((self.r/'td/shard-3-precase-barrier.json').exists())
 def test_network_connect_during_bounded_quiet_never_admits_browser(self):self.assertRaises(ValueError,self.barrier,'network');self.assertFalse((self.r/'td/shard-3-precase-barrier.json').exists());self.assertTrue((self.r/'td/shard-3-precase-network.jsonl').exists())

if __name__=='__main__':unittest.main()
