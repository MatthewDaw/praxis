import copy,hashlib,json,subprocess,tempfile,unittest,sys
from pathlib import Path
import final_repair as M
ACTUAL=Path(__file__).resolve().parent;sys.path.append(str(ACTUAL))

class RepairRoute(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.r=Path(self.tmp.name);(self.r/'repo.git').mkdir();(self.r/'shared').mkdir();(self.r/'debt-campaign').mkdir();self.run=self.r/'integration';self.run.mkdir();self.states={}
  self.save('shared/final-repair-config.json',{'schema':1,'repo_dir':'repo.git','campaign_dir':'debt-campaign','target_branch':'sample-landing','job_prefix':'sample-job-final-','queue_prefix':'sample-final-'})
  self.g('init','-q');self.save('repo.git/runtime.txt','old',raw=True);self.g('add','.');self.g('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','old');self.old=self.g('rev-parse','HEAD');self.g('branch','sample-landing',self.old)
  self.save('repo.git/runtime.txt','corrected',raw=True);self.g('add','.');self.g('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','corrected');self.new=self.g('rev-parse','HEAD')
  self.oldp=self.proof('oldturn',self.old,'failed');self.save('shared/early-audit-overlap.json',json.loads((self.r/'oldturn/marker.json').read_text()));self.newp=self.proof('newturn',self.new,'passed');self.save('debt-campaign/state.json',{'items':{'final-gate':{'status':'running','turns':[{'dir':str(self.r/'oldturn')},{'dir':str(self.r/'newturn')}]},'merge-landing':{'status':'pending'}}})
  self.save('shared/final-recheck.json',{'phase':'fix','windows':{}})
  approval={'approved':True,'target_branch':'sample-landing','sources':[{'sha':self.new}]};self.save('integration/source-approved-request.json',approval)
  failed=list(M.modules(self.r)[0].census(self.listdata()))[:1]
  self.save('failed.json',{'old_sha':self.old,'replacement_sha':self.new,'test_ids':failed})
  self.d={'configuration':self.ref('shared/final-repair-config.json'),'version':1,'approved':True,'approved_by':'coordinator','old_sha':self.old,'aggregate_sha':self.new,'publication_base_sha':self.old,'integration_run':str(self.run),'aggregate_tree':str(self.r/'repo.git'),'aggregate_turn_dir':str(self.r/'newturn'),'old_final':self.oldp,'old_gate_receipts':self.oldp['gate_receipts'],'aggregate_gate_receipts':self.newp['gate_receipts'],'failed_ids':self.ref('failed.json'),'approved_request':self.ref('integration/source-approved-request.json')}
  self.save('transition.json',self.d);self.oq={'id':'sample-final-'+self.old,'sha':self.old,'status':'running','required':True,'repair_replacement_id':'sample-final-'+self.new,'repair_transition':self.ref('transition.json')};self.nq={'id':'sample-final-'+self.new,'sha':self.new,'status':'queued','required':True,'repair_parent_id':self.oq['id'],'required_test_ids':failed,'required_case_census':sorted(M.modules(self.r)[0].census(self.listdata()))};self.qsave();self.save('integration/approved-request.json',{**approval,'failed_final_repair_transition':self.ref('transition.json')})
  from unittest.mock import patch
  import final_reconciliation as R
  self.lineage=patch.object(R,'selected',side_effect=lambda root,marker,cfg:json.loads(Path(marker['browser_reconciliation']['path']).read_text()));self.lineage_mock=self.lineage.start();self.addCleanup(self.lineage.stop)
 def g(self,*args):return subprocess.check_output(['git','-C',str(self.r/'repo.git'),*args],text=True,stderr=subprocess.DEVNULL).strip()
 def save(self,p,d,raw=False):
  p=self.r/p;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(d if raw else json.dumps(d,sort_keys=True));return p
 def ref(self,p):
  p=self.r/p;return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
 def qsave(self):self.save('shared/consolidation-queue.jsonl',''.join(json.dumps(x)+'\n' for x in [self.oq,self.nq]),raw=True)
 def listdata(self):return {'suites':[{'title':'a.spec.ts','file':'a.spec.ts','specs':[{'title':'positive','file':'a.spec.ts','tests':[{'projectName':'','expectedStatus':'passed'}]},{'title':'inherited skip','file':'a.spec.ts','tests':[{'projectName':'','expectedStatus':'skipped'}]}]}]}
 def proof(self,name,sha,status):
  self.save(name+'/list.json',self.listdata());F,G=M.modules(self.r);expected=F.census(self.listdata());ids=list(expected);result={ids[0]:status,ids[1]:'skipped'};self.save(name+'/report.json',result);self.save(name+'/report.meta.json',{'sha':sha,'fingerprint':'test-exact-fingerprint','complete':True,'source':'live'})
  parent='sample-job-final-'+name+'.service';unit='sample-job-final-'+name+'-collector.service'
  for label,u,rc in [('parent',parent,int(status=='failed')),('collector',unit,0)]:
   self.states[u]='inactive';self.save(name+'/'+label+'.log','native terminal\nEXIT='+str(rc)+'\n',raw=True);self.save(name+'/'+label+'.sh','#!/bin/sh\n# fixture command source SHA '+sha+'\n',raw=True);self.save(name+'/jobs/'+label+'.json',{'unit':u,'turn_dir':str(self.r/name),'log':str(self.r/name/(label+'.log')),'script':str(self.r/name/(label+'.sh'))})
  rows=[{'tree':self.g('rev-parse',sha+'^{tree}'),'name':t,'tier':t,'rc':int(status=='failed' and t=='browser')} for t in ['typecheck','unit','debt','browser']];self.save(name+'/gate-timings.jsonl',''.join(json.dumps(x)+'\n' for x in rows),raw=True)
  refs={'unit':unit,'report':self.ref(name+'/report.json'),'meta':self.ref(name+'/report.meta.json'),'job':self.ref(name+'/jobs/collector.json'),'log':self.ref(name+'/collector.log'),'script':self.ref(name+'/collector.sh')}
  proof={'turn_dir':str(self.r/name),'parent_unit':parent,'fingerprint':'test-exact-fingerprint','list':self.ref(name+'/list.json'),'reports':[refs],'gate_receipts':[{'name':t,'tier':t,'artifact':self.ref(name+'/gate-timings.jsonl')} for t in ['typecheck','unit','debt','browser']]}
  if status=='failed':
   self.save(name+'/collected.json',result);unresolved={ids[0]:{'required':True,'status':'unresolved','native_status':status,'sha':sha,'reason':'native failure'}}
   manifest={'schema':1,'sha':sha,'tree':str(self.r/'repo.git'),'turn_dir':str(self.r/name),'parent_unit':parent,'required_final_pending':True,'fresh_gate_pass':False,'census':self.ref(name+'/collected.json'),'reports':{'4':{'unit':unit,'report':refs['report'],'metadata':refs['meta'],'log':refs['log']}},'unresolved_obligations':unresolved,'proof':[refs[k] for k in ['job','log','script','report','meta']]+[self.ref(name+'/jobs/parent.json'),self.ref(name+'/parent.log')]}
   self.save(name+'/reconciliation.json',manifest);proof['reconciliation']=self.ref(name+'/reconciliation.json');self.save(name+'/marker.json',{'sha':sha,'tree':str(self.r/'repo.git'),'turn_dir':str(self.r/name),'parent_unit':parent,'browser_reconciliation':proof['reconciliation']});proof['marker']=self.ref(name+'/marker.json')
  return proof

 def refresh_old_lineage(self):
  refs=self.oldp['reports'][0]
  for k in ['report','meta','job','log','script']:refs[k]=self.ref(refs[k]['path'])
  result=json.loads(Path(refs['report']['path']).read_text());self.save('oldturn/collected.json',result)
  F,G=M.modules(self.r);expected=F.census(self.listdata());manifest=json.loads((self.r/'oldturn/reconciliation.json').read_text())
  manifest['census']=self.ref('oldturn/collected.json');manifest['reports']={'4':{'unit':refs['unit'],'report':refs['report'],'metadata':refs['meta'],'log':refs['log']}}
  manifest['proof']=[self.ref(x['path']) for x in manifest['proof']]
  manifest['unresolved_obligations']={k:{'required':True,'status':'unresolved','native_status':v,'sha':self.old,'reason':'unexpected positive skip' if v in G.SKIP else 'native failure'} for k,v in result.items() if v in G.BAD or expected[k]=='passed' and v in G.SKIP}
  self.save('oldturn/reconciliation.json',manifest);self.oldp['reconciliation']=self.ref('oldturn/reconciliation.json');marker=json.loads((self.r/'oldturn/marker.json').read_text());marker['browser_reconciliation']=self.oldp['reconciliation'];self.save('oldturn/marker.json',marker);self.save('shared/early-audit-overlap.json',marker);self.oldp['marker']=self.ref('oldturn/marker.json');self.d['old_final']=self.oldp;self.reseal()
 def state(self,u):return self.states.get(u,'unknown')
 def ready(self):return M.publication_ready(self.r,self.run,self.state)
 def closed(self):return M.retained_obligation_closed(self.r,self.oq,state=self.state)
 def finish(self):
  self.save('new-final-proof.json',self.newp);self.nq.update(status='done',landed_sha=self.new,evidence=[str(self.r/'new-final-proof.json')],repair_final_proof=self.ref('new-final-proof.json'));self.qsave();self.g('branch','-f','sample-landing',self.new);self.g('branch','-f','sample-published-shadow',self.new)
 def reseal(self):
  self.save('transition.json',self.d);self.oq['repair_transition']=self.ref('transition.json');a=json.loads((self.run/'approved-request.json').read_text());a['failed_final_repair_transition']=self.ref('transition.json');self.save('integration/approved-request.json',a);self.qsave()
 def test_complete_failed_census_admits_publication_but_never_completion(self):self.assertTrue(self.ready());self.assertFalse(self.closed());self.assertEqual(self.oq['status'],'running')
 def test_only_real_corrected_full_final_closes_retained_obligation(self):self.finish();self.assertTrue(self.closed());self.assertEqual(self.oq['status'],'running')
 def test_corrected_full_proof_remains_valid_when_normal_target_advances(self):
  self.finish();self.save('repo.git/runtime.txt','later verified repair',raw=True);self.g('add','.');self.g('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','later verified repair');self.g('branch','-f','sample-landing',self.g('rev-parse','HEAD'));self.assertTrue(self.closed());self.assertNotEqual(self.g('rev-parse','sample-landing'),self.new)

 def test_old_job_active_or_unknown_blocks(self):
  for s in ['active','unknown']:
   self.states[self.oldp['parent_unit']]=s;self.assertFalse(self.ready())
 def test_unregistered_old_parent_blocks(self):self.oldp['parent_unit']='sample-job-final-absent.service';self.d['old_final']=self.oldp;self.reseal();self.assertFalse(self.ready())
 def test_pending_old_gate_blocks(self):self.save('oldturn/gate-pending-browser.json',{'tree':self.g('rev-parse',self.old+'^{tree}')});self.assertFalse(self.ready())
 def test_live_final_registry_blocks_even_without_receipt(self):
  self.save('shared/final-browser-leases.json',{'turn_dir':str(self.r/'oldturn'),'parent_unit':self.oldp['parent_unit'],'lanes':{'4':'sample-job-final-unregistered.service'}});self.assertFalse(self.ready())
 def test_sweep_or_nonempty_windows_blocks(self):
  for d in [{'phase':'sweep','windows':{}},{'phase':'fix','windows':{'7':{'unit':'active'}}}]:self.save('shared/final-recheck.json',d);self.assertFalse(self.ready())
 def test_source_cas_drift_blocks(self):self.g('branch','-f','sample-landing',self.new);self.assertFalse(self.ready())
 def test_dirty_aggregate_blocks(self):self.save('repo.git/runtime.txt','dirty',raw=True);self.assertFalse(self.ready())
 def test_old_failure_seal_drift_blocks(self):self.save('oldturn/report.json',{});self.assertFalse(self.ready())
 def test_incomplete_old_census_blocks(self):
  self.save('oldturn/report.json',{});self.d['old_final']['reports'][0]['report']=self.ref('oldturn/report.json');self.reseal();self.assertFalse(self.ready())
 def test_old_native_metadata_cannot_be_content_reused(self):
  self.save('oldturn/report.meta.json',{'sha':self.old,'complete':True,'source':'content-reused'});self.d['old_final']['reports'][0]['meta']=self.ref('oldturn/report.meta.json');self.reseal();self.assertFalse(self.ready())
 def test_failed_id_export_cannot_drop_identity(self):self.save('failed.json',{'old_sha':self.old,'replacement_sha':self.new,'test_ids':[]});self.d['failed_ids']=self.ref('failed.json');self.reseal();self.assertFalse(self.ready())
 def test_required_new_obligation_mandatory(self):self.nq['required']=False;self.qsave();self.assertFalse(self.ready())
 def test_old_obligation_never_marked_done(self):self.oq['status']='done';self.qsave();self.assertFalse(self.ready());self.assertFalse(self.closed())
 def test_new_obligation_cannot_trim_full_census(self):self.nq['required_case_census']=[];self.qsave();self.assertFalse(self.ready())
 def test_new_obligation_cannot_drop_failed_ids(self):self.nq['required_test_ids']=[];self.qsave();self.assertFalse(self.ready())
 def test_approval_cannot_mutate_other_fields(self):
  a=json.loads((self.run/'approved-request.json').read_text());a['sources']=[];self.save('integration/approved-request.json',a);self.assertFalse(self.ready())
 def test_duplicate_queue_ids_blocks(self):
  with (self.r/'shared/consolidation-queue.jsonl').open('a') as f:f.write(json.dumps(self.nq)+'\n')
  self.assertFalse(self.ready())
 def test_new_done_without_actual_final_proof_blocks(self):self.finish();self.nq.pop('repair_final_proof');self.qsave();self.assertFalse(self.closed())
 def test_new_done_with_active_job_blocks(self):self.finish();self.states[self.newp['parent_unit']]='active';self.assertFalse(self.closed())
 def test_new_done_on_unlanded_source_blocks(self):self.finish();self.g('branch','-f','sample-landing',self.old);self.assertFalse(self.closed())
 def test_new_done_with_failed_browser_gate_blocks(self):
  self.finish();p=self.r/'newturn/gate-timings.jsonl';rows=[json.loads(x) for x in p.read_text().splitlines()];hit=next(x for x in rows if x['tier']=='browser');self.assertEqual(hit['rc'],0);hit['rc']=1;p.write_text(''.join(json.dumps(x)+'\n' for x in rows));self.assertFalse(self.closed())
 def test_new_actual_failure_does_not_close(self):
  self.finish();p=self.r/'newturn/report.json';r=json.loads(p.read_text());r[next(iter(r))]='failed';self.save('newturn/report.json',r);self.newp['reports'][0]['report']=self.ref('newturn/report.json');self.save('new-final-proof.json',self.newp);self.nq['repair_final_proof']=self.ref('new-final-proof.json');self.qsave();self.assertFalse(self.closed())
 def load_hook(self,name,file):
  import importlib.util
  spec=importlib.util.spec_from_file_location(name,Path(__file__).parent/file);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
 def early_marker(self):
  marker=json.loads((self.r/'oldturn/marker.json').read_text());marker.update(version=1,owner='final-gate',phase='active');self.save('shared/early-audit-overlap.json',marker)

 def test_complete_failed_final_can_prepare_isolation_without_unknown_future_source(self):
  self.save('failed-preparation.json',{'old_sha':self.old,'test_ids':self.nq['required_test_ids']})
  self.save('shared/failed-final-preparation.json',{'version':1,'approved':True,'approved_by':'coordinator','old_sha':self.old,'old_final':self.oldp,'old_gate_receipts':self.oldp['gate_receipts'],'failed_ids':self.ref('failed-preparation.json')})
  result=M.preparation_ready(self.r,self.state);self.assertFalse(result['allows_publication']);self.assertTrue(result['full_final_pending'])
  self.states[self.oldp['parent_unit']]='active'
  with self.assertRaises(ValueError):M.preparation_ready(self.r,self.state)
 def test_failed_collection_retains_unexpected_positive_skip_as_required(self):
  r=json.loads((self.r/'oldturn/report.json').read_text());positive=self.nq['required_test_ids'][0];r[positive]='skipped';self.save('oldturn/report.json',r);self.refresh_old_lineage();self.assertTrue(self.ready());self.assertEqual(self.nq['required_test_ids'],[positive]);self.assertFalse(self.closed())
 def test_new_corrected_positive_skip_never_passes_strict_full_census(self):
  self.finish();r=json.loads((self.r/'newturn/report.json').read_text());r[self.nq['required_test_ids'][0]]='skipped';self.save('newturn/report.json',r);self.newp['reports'][0]['report']=self.ref('newturn/report.json');self.save('new-final-proof.json',self.newp);self.nq['repair_final_proof']=self.ref('new-final-proof.json');self.qsave();self.assertFalse(self.closed())
 def test_foreign_meta_sha_even_if_resealed_blocks(self):
  meta=json.loads((self.r/'oldturn/report.meta.json').read_text());meta['sha']=self.new;self.save('oldturn/report.meta.json',meta);self.refresh_old_lineage();self.assertFalse(self.ready())
 def test_foreign_meta_fingerprint_even_if_resealed_blocks(self):
  meta=json.loads((self.r/'oldturn/report.meta.json').read_text());meta['fingerprint']='foreign';self.save('oldturn/report.meta.json',meta);self.refresh_old_lineage();self.assertFalse(self.ready())
 def test_wrong_native_job_even_if_resealed_blocks(self):
  job=json.loads((self.r/'oldturn/jobs/collector.json').read_text());job['unit']='sample-job-final-foreign.service';self.states[job['unit']]='inactive';self.save('oldturn/jobs/collector.json',job);self.refresh_old_lineage();self.assertFalse(self.ready())
 def test_native_log_terminal_failure_even_if_resealed_blocks(self):
  self.save('oldturn/collector.log','native failed\nEXIT=1\n',raw=True);self.refresh_old_lineage();self.assertFalse(self.ready())
 def test_native_script_seal_drift_blocks(self):self.save('oldturn/collector.sh','changed command\n',raw=True);self.assertFalse(self.ready())
 def test_current_native_reconciliation_lineage_refusal_blocks(self):
  self.lineage_mock.side_effect=ValueError('native selected collector lineage differs');self.assertFalse(self.ready())
 def test_unregistered_recovery_job_active_or_unknown_blocks(self):
  unit='sample-job-final-recovery-unregistered.service';self.save('shared/final-browser-leases.json',{'turn_dir':str(self.r/'oldturn'),'parent_unit':self.oldp['parent_unit'],'lanes':{},'recovery_jobs':[{'unit':unit}]})
  for state in ['active','unknown']:self.states[unit]=state;self.assertFalse(self.ready())
 def test_reconciled_census_seal_drift_blocks(self):self.save('oldturn/collected.json',{});self.assertFalse(self.ready())
if __name__=='__main__':unittest.main()
