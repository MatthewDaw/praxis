import copy,json,tempfile,unittest
from pathlib import Path
import native_positive as N
class PositiveVeto(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.t=self.root/'debt-campaign/turns/area/1';self.t.mkdir(parents=True);self.ids=['scope.spec.ts::full payload content::'];self.w={};self.reports=[]
  for side,sha in [('base','a'*40),('candidate','b'*40)]:
   p=self.t/(side+'.json');self.put(p,{self.ids[0]:'passed'});self.put(Path(str(p)+'.meta.json'),{'sha':sha,'complete':True,'source':'live'});self.reports.append(str(p));self.w[side]={'source_sha':sha,'complete':True,'test_ids':self.ids,'new_source_native_verification':True,'cases':{self.ids[0]:{'source_sha':sha,'status':'passed','finite_execution_census':{'rc':0,'valid_json':True,'events':[{'event':'connect'}] if side=='base' else []}}}}
  self.d={'base_sha':'a'*40,'candidate_sha':'b'*40,'actual_live_reports':self.reports,'casewindows':self.w,'quiet_positive':False};self.put(self.t/'native-browser-closure.json',self.d);(self.t/'gate.log').write_text('AssertionError: Newsource actual five-case quiet-positive proof incomplete\nEXIT=1\n');(self.t/'gate-timings.jsonl').write_text(json.dumps({'name':'browser','tier':'browser','rc':1})+'\n')
 def put(self,p,d):p.write_text(json.dumps(d))
 def inspect(self):self.put(self.t/'native-browser-closure.json',self.d);return N.inspect(self.t/'native-browser-closure.json',self.root)
 def test_actual_positive_network_only_veto_is_diagnosed(self):
  r=self.inspect();self.assertEqual(r['native_positive_cases'],2);self.assertEqual(r['observed_network_events'],1);self.assertFalse(r['latency_or_failed_assertion_rescue_authorized']);self.assertEqual(len(N.collect(self.root)),1)
 def test_failed_native_assertion_is_not_rescued(self):self.put(Path(self.reports[0]),{self.ids[0]:'failed'});self.assertIsNone(self.inspect())
 def test_failed_case_window_is_not_rescued(self):self.w['base']['cases'][self.ids[0]]['status']='failed';self.assertIsNone(self.inspect())
 def test_timing_identity_requires_separate_review(self):
  for side in self.w:
   w=self.w[side];case=w['cases'].pop(self.ids[0]);name='scope.spec.ts::target latency timing::';w['cases'][name]=case;w['test_ids']=[name];self.put(Path(self.reports[0 if side=='base' else 1]),{name:'passed'})
  self.assertIsNone(self.inspect())
 def test_no_network_overlap_is_not_this_waste(self):self.w['base']['cases'][self.ids[0]]['finite_execution_census']['events']=[];self.assertIsNone(self.inspect())
 def test_unknown_finite_census_is_not_claimed(self):self.w['base']['cases'][self.ids[0]]['finite_execution_census']['valid_json']=False;self.assertIsNone(self.inspect())
 def test_old_or_incomplete_or_cache_report_is_not_native_proof(self):
  for update in [{'sha':'c'*40},{'complete':False},{'source':'content-reused'},{'source':'cache'}]:
   self.put(Path(self.reports[0]+'.meta.json'),{'sha':'a'*40,'complete':True,'source':'live',**update});self.assertIsNone(self.inspect())
 def test_missing_identity_is_not_positive(self):self.put(Path(self.reports[1]),{});self.assertIsNone(self.inspect())
 def test_successful_or_nonterminal_job_is_not_veto(self):
  for text in ['AssertionError: quiet-positive proof incomplete\nEXIT=0\n','AssertionError: quiet-positive proof incomplete\n']:(self.t/'gate.log').write_text(text);self.assertIsNone(self.inspect())
 def test_successful_or_overridden_formal_gate_is_not_veto(self):
  for row in [{'name':'browser','tier':'browser','rc':0},{'name':'browser','tier':'browser','rc':1,'override':True}]:
   (self.t/'gate-timings.jsonl').write_text(json.dumps(row)+'\n');self.assertIsNone(self.inspect())
 def test_efficiency_flag_surfaces_current_verified_veto_and_preserves_evidence(self):
  import efficiency as E,time
  before=(self.t/'native-browser-closure.json').read_bytes();row=self.inspect();now=time.time()
  data={'post_native_positive_vetoes':[row],'turns':[],'chunks':[],'ledger':[],'logs':[],'capacity':[],'engine':[],'conc':[],'state_conc':None,'lanes':{}}
  self.assertTrue(any('POST_NATIVE_POSITIVE_VETO' in f for f in E.analyze(data,3600,now)['flags']))
  row['ts']=now-7200;self.assertFalse(any('POST_NATIVE_POSITIVE_VETO' in f for f in E.analyze(data,3600,now)['flags']))
  self.assertEqual((self.t/'native-browser-closure.json').read_bytes(),before)
if __name__=='__main__':unittest.main()

