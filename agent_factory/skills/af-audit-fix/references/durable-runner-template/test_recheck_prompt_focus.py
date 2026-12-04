#!/usr/bin/env python3
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec=importlib.util.spec_from_file_location('focus',Path(__file__).with_name('recheck_prompt_focus.py')); F=importlib.util.module_from_spec(spec);spec.loader.exec_module(F)
PROMPT='Keep all scenario steps, expected copy and labels, roles, reloads, screenshots, axe and theme checks. Repeat failures once; normal evidence submission and strict guard.\n\nImprovements. Call addImprovement for cosmetic friction.\n\nTEXT RULE. Never add a new description, subtitle, helper line or note, and never suggest one. Existing text may only be edited (shorter or equal) or removed. For every existing description, call addDescription.\n\nFinish normally.\n'
class Focus(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.r=Path(self.tmp.name);self.sha='a'*40
  self.c={'schema':1,'approved_by':'owner','purpose':'final-recheck-functional-focus','created':100,'expires':200,'source':self.sha,'lanes':[7],'rounds':[14],'prompt_sha256':hashlib.sha256(PROMPT.encode()).hexdigest(),'paragraph_sha256':[hashlib.sha256(x.encode()).hexdigest() for x in PROMPT.split('\n\n') if x.startswith(('Improvements. ','TEXT RULE. '))]}
  self.cfg={'build':self.sha,'praxis':{'run':'aux'},'active':['copy'],'cases':['copy']}
  self.fr={'mode':'rounds','phase':'sweep','tip':self.sha,'round':14,'run':'main','registered':True,'windows':{'7':['copy']},'aux_runs':[{'run':'aux','lane':7,'registered':True,'ids':['copy']}]}
  self.kw={'lane':7,'build':self.sha,'run':'aux','ids':['copy'],'recheck':True,'now':150};self.role='recheck';self.write()
 def write(self):
  for rel,d in [('shared/final-recheck-prompt-focus.json',self.c),('shared/final-recheck.json',self.fr),('config/recheck-7.json',self.cfg)]:
   p=self.r/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d))
  p=self.r/'lanes/7/role';p.parent.mkdir(parents=True,exist_ok=True);p.write_text(self.role)
 def apply(self,prompt=PROMPT):self.write();return F.apply(prompt,self.r,**self.kw)
 def refusal(self):self.assertEqual(self.apply(),(PROMPT,None))
 def test_exact_removal_and_preserved_assertions(self):
  p,receipt=self.apply();self.assertTrue(receipt);self.assertNotIn('addImprovement',p);self.assertNotIn('addDescription',p);self.assertIn('Never add a new description',p);self.assertEqual(p.split('\n\n')[0],PROMPT.split('\n\n')[0]);self.assertTrue(p.endswith('Finish normally.\n'))
 def test_original_audit(self):self.kw['recheck']=False;self.refusal()
 def test_original_role(self):self.role='audit';self.refusal()
 def test_wrong_source(self):self.kw['build']='b'*40;self.refusal()
 def test_expired(self):self.kw['now']=200;self.refusal()
 def test_future(self):self.kw['now']=99;self.refusal()
 def test_unbounded(self):self.c['expires']=8000;self.refusal()
 def test_nonfinite(self):self.c['expires']=float('inf');self.refusal()
 def test_foreign_lane(self):self.c['lanes']=[1];self.refusal()
 def test_wrong_round(self):self.fr['round']=15;self.refusal()
 def test_not_sweep(self):self.fr['phase']='fix';self.refusal()
 def test_normal_recheck(self):self.fr['mode']='legacy';self.refusal()
 def test_wrong_run(self):self.kw['run']='other';self.refusal()
 def test_unregistered_aux(self):self.fr['aux_runs'][0]['registered']=False;self.refusal()
 def test_wrong_aux_lane(self):self.fr['aux_runs'][0]['lane']=6;self.refusal()
 def test_missing_window(self):self.fr['windows']={};self.refusal()
 def test_inactive_case(self):self.cfg['active']=['other'];self.refusal()
 def test_empty_active_means_configured_window(self):self.cfg['active']=[];self.assertTrue(self.apply()[1])
 def test_unassigned_case(self):self.kw['ids']=['other'];self.refusal()
 def test_empty(self):self.kw['ids']=[];self.refusal()
 def test_duplicate(self):self.kw['ids']=['copy','copy'];self.refusal()
 def test_prompt_drift(self):self.assertEqual(self.apply(PROMPT+'extra'),(PROMPT+'extra',None))
 def test_paragraph_drift(self):self.c['paragraph_sha256']=['x','y'];self.refusal()
 def test_approval(self):self.c['approved_by']='unknown';self.refusal()
 def test_missing_control(self): (self.r/'shared/final-recheck-prompt-focus.json').unlink();self.assertEqual(F.apply(PROMPT,self.r,**self.kw),(PROMPT,None))
 def test_main_registered_run(self):self.kw['run']='main';self.cfg['praxis']['run']='main';self.fr['aux_runs']=[];self.assertTrue(self.apply()[1])
if __name__=='__main__':unittest.main(verbosity=2)
