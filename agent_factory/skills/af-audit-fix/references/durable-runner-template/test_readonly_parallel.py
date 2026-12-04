import copy,json,os,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import readonly_parallel as R

class ReadonlyParallel(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.tree=self.root/'tree';self.tree.mkdir()
  self.git('init','-q');(self.tree/'fixture.ts').write_text('reviewed independent contexts; read-only navigation')
  (self.tree/'read.spec.ts').write_text('sealed syntax input');(self.tree/'custom.spec.ts').write_text('custom mutation remains serial')
  self.git('add','.');self.git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture');self.sha=self.git('rev-parse','HEAD')
  self.approval={'schema':1,'approved':True,'approved_by':'coordinator','sha':self.sha,'workers':2,'fixture':'fixture.ts','readonly_helpers':{'fixture.ts':R.digest(self.tree/'fixture.ts')},'review':'context isolation and no mutation callback','typescript_module':'deps/typescript','baseline_update_env':'TEST_READONLY_UPDATE'}
  self.ap=self.root/'shared/readonly-parallel-approvals'/(self.sha+'.json');self.ap.parent.mkdir(parents=True);self.ap.write_text(json.dumps(self.approval))
  original=subprocess.run
  def classifier(command,*args,**kwargs):
   if command[0]=='node':return subprocess.CompletedProcess(command,0,json.dumps({'schema':1,'selected':['read.spec.ts']}),'')
   return original(command,*args,**kwargs)
  with patch.object(R.subprocess,'run',side_effect=classifier):self.manifest=R.prepare_manifest(self.root,self.tree,self.sha,['read.spec.ts','custom.spec.ts'])
  self.path=self.root/'authority.json';self.seal()
 def git(self,*args):return subprocess.check_output(['git','-C',str(self.tree),*args],text=True,stderr=subprocess.DEVNULL).strip()
 def seal(self):self.path.write_text(json.dumps(self.manifest));self.authority=R.ref(self.path)
 def allowed(self,files=None):return R.authorized(self.root,self.tree,self.sha,files if files is not None else ['read.spec.ts'],self.authority)
 def test_only_exact_selected_readonly_batch_admitted(self):self.assertTrue(self.allowed());self.assertFalse(self.allowed(['custom.spec.ts']))
 def test_mixed_batch_remains_serial(self):self.assertFalse(self.allowed(['read.spec.ts','custom.spec.ts']))
 def test_empty_and_duplicate_batch_refuse(self):self.assertFalse(self.allowed([]));self.assertFalse(self.allowed(['read.spec.ts','read.spec.ts']))
 def test_native_source_dirty_refuses(self):(self.tree/'custom.spec.ts').write_text('changed');self.assertFalse(self.allowed())
 def test_changed_authority_bytes_refuse(self):self.path.write_text('{}');self.assertFalse(self.allowed())
 def test_unapproved_review_refuses(self):self.approval['approved']=False;self.ap.write_text(json.dumps(self.approval));self.assertFalse(self.allowed())
 def test_drifted_approval_even_resealed_in_manifest_refuses(self):
  self.approval['sha']='0'*40;self.ap.write_text(json.dumps(self.approval));self.manifest['approval']=R.ref(self.ap);self.seal();self.assertFalse(self.allowed())
 def test_changed_fixture_hash_refuses(self):self.manifest['readonly_helpers']['fixture.ts']='0'*64;self.seal();self.assertFalse(self.allowed())
 def test_unreviewed_fixture_refuses(self):
  self.approval['readonly_helpers']={'custom.spec.ts':R.digest(self.tree/'custom.spec.ts')};self.ap.write_text(json.dumps(self.approval));self.manifest['approval']=R.ref(self.ap);self.manifest['readonly_helpers']=self.approval['readonly_helpers'];self.seal();self.assertFalse(self.allowed())
 def test_classifier_hash_drift_refuses(self):self.manifest['classifier']['sha256']='0'*64;self.seal();self.assertFalse(self.allowed())
 def test_more_than_two_workers_refuses(self):self.manifest['workers']=3;self.seal();self.assertFalse(self.allowed())
 def test_baseline_update_environment_refuses(self):
  with patch.dict(os.environ,{'TEST_READONLY_UPDATE':'1'}):self.assertFalse(self.allowed())
 def test_unclassified_source_hash_refuses(self):self.manifest['files']['read.spec.ts']='0'*64;self.seal();self.assertFalse(self.allowed())
 def test_no_empty_semantic_review(self):
  self.approval['review']='';self.ap.write_text(json.dumps(self.approval));self.manifest['approval']=R.ref(self.ap);self.seal();self.assertFalse(self.allowed())


 def test_false_authority_even_resealed_refuses(self):
  original=copy.deepcopy(self.manifest)
  for change in [dict(approved=False),dict(approved_by='other'),dict(schema=9),dict(sha='0'*40)]:
   self.manifest={**copy.deepcopy(original),**change};self.seal();self.assertFalse(self.allowed())
 def test_foreign_classifier_refuses(self):
  self.manifest['classifier']['path']=str(self.root/'unreviewed-classifier.cjs');self.seal();self.assertFalse(self.allowed())
 def test_traversing_selected_file_refuses(self):
  outside=self.root/'outside.spec.ts';outside.write_text('mutates shared fixture');self.manifest['files']['../outside.spec.ts']=R.digest(outside);self.seal();self.assertFalse(self.allowed(['../outside.spec.ts']))
 def test_traversing_reviewed_helper_refuses(self):
  outside=self.root/'outside.ts';outside.write_text('foreign helper');helpers={'fixture.ts':R.digest(self.tree/'fixture.ts'),'../outside.ts':R.digest(outside)}
  self.approval['readonly_helpers']=helpers;self.ap.write_text(json.dumps(self.approval));self.manifest['readonly_helpers']=helpers;self.manifest['approval']=R.ref(self.ap);self.seal();self.assertFalse(self.allowed())


AST_CASES = {'conditional-skip-negative.spec.ts': "import { test } from './fixture'; test.describe('suite', () "
                                      '=> { test.use({viewport:{width:1280,height:800}}); '
                                      "test.skip(enabled,, {tag:['@guard']}, async ({ visit }) => "
                                      '{ await '
                                      "visit({id:'a',role:'reader',path:'/view',variant:'one'}); "
                                      '}); });',
 'custom-second-negative.spec.ts': "import { test } from './fixture'; test.describe('suite', () => "
                                   "{ test.use({viewport:{width:1280,height:800}}); test('case', "
                                   "{tag:['@guard']}, async ({ visit }) => { await "
                                   "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); "
                                   "});test.describe('mutate',()=>{test('change',async({page})=>{await "
                                   "page.click('Save');});});",
 'custom-use.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                       "test.use({storageState:'shared'}); test('case', {tag:['@guard']}, async ({ "
                       'visit }) => { await '
                       "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'dynamic-route.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                          "test.use({viewport:{width:1280,height:800}}); test('case', "
                          "{tag:['@guard']}, async ({ visit }) => { await "
                          "visit({id:'a',role:'reader',path:pickPath(),variant:'one'}); }); });",
 'extra-binding.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                          "test.use({viewport:{width:1280,height:800}}); test('case', "
                          "{tag:['@guard']}, async ({ visit, page }) => { await "
                          "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'extra-import.spec.ts': "import './mutate'; import { test } from './fixture'; "
                         "test.describe('suite', () => { "
                         "test.use({viewport:{width:1280,height:800}}); test('case', "
                         "{tag:['@guard']}, async ({ visit }) => { await "
                         "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'fixture-alias.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                          "test.use({viewport:{width:1280,height:800}}); test('case', "
                          "{tag:['@guard']}, async ({ visit: other }) => { await "
                          "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'hook.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                 'test.beforeEach(async()=>{}); test.use({viewport:{width:1280,height:800}}); '
                 "test('case', {tag:['@guard']}, async ({ visit }) => { await "
                 "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'literal-skip-positive.spec.ts': "import { test } from './fixture'; test.describe('suite', () => "
                                  '{ test.use({viewport:{width:1280,height:800}}); '
                                  "test.skip('case', {tag:['@guard']}, async ({ visit }) => { "
                                  "await visit({id:'a',role:'reader',path:'/view',variant:'one'}); "
                                  '}); });',
 'metadata-call.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                          "test.use({viewport:{width:1280,height:800}}); test('case', "
                          '{tag:readTags()}, async ({ visit }) => { await '
                          "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'multiple-positive.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                              "test.use({viewport:{width:1280,height:800}}); test('case', "
                              "{tag:['@guard']}, async ({ visit }) => { await "
                              "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); "
                              "});test.describe('second', () => { "
                              "test.use({viewport:{width:1280,height:800}}); test('case', "
                              "{tag:['@guard']}, async ({ visit }) => { await "
                              "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'page-mutation.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                          "test.use({viewport:{width:1280,height:800}}); test('case', "
                          "{tag:['@guard']}, async ({ visit }) => { await page.click('save'); "
                          "await visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'parallel-describe.spec.ts': "import { test } from './fixture'; test.describe.parallel('suite', "
                              "() => { test.use({viewport:{width:1280,height:800}}); test('case', "
                              "{tag:['@guard']}, async ({ visit }) => { await "
                              "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'positive.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                     "test.use({viewport:{width:1280,height:800}}); test('case', {tag:['@guard']}, "
                     'async ({ visit }) => { await '
                     "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'skip-positive.spec.ts': "import { test } from './fixture'; test.describe('suite', () => { "
                          "test.use({viewport:{width:1280,height:800}}); test.fixme('case', "
                          "{tag:['@guard']}, async ({ visit }) => { await "
                          "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });",
 'untrusted-import.spec.ts': "import { test } from './other'; test.describe('suite', () => { "
                             "test.use({viewport:{width:1280,height:800}}); test('case', "
                             "{tag:['@guard']}, async ({ visit }) => { await "
                             "visit({id:'a',role:'reader',path:'/view',variant:'one'}); }); });"}

AST_CASES['type-only-negative.spec.ts']=AST_CASES['positive.spec.ts'].replace('import { test }', 'import type { test }')

class ActualReadonlyAst(unittest.TestCase):
 """The external parser is explicit: configure READONLY_TEST_TYPESCRIPT to execute."""
 def setUp(self):
  self.typescript=os.environ['READONLY_TEST_TYPESCRIPT'];self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
 def classify(self,cases,*,fixture='fixture.ts',keys='id,role,path,variant',call='visit'):
  for name,body in cases.items():p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(body)
  command=['node',str(Path(R.__file__).parent/'readonly_specs.cjs'),'--typescript',self.typescript,'--tree',str(self.root),'--fixture',fixture,'--keys',keys,'--call',call,*cases]
  result=subprocess.run(command,capture_output=True,text=True,timeout=60);self.assertEqual(result.returncode,0,result.stderr);return json.loads(result.stdout)['selected']
 def test_real_parser_keeps_only_literal_visit_files(self):
  self.assertEqual(len(AST_CASES),17);self.assertEqual(set(self.classify(AST_CASES)),{'positive.spec.ts','multiple-positive.spec.ts','skip-positive.spec.ts','literal-skip-positive.spec.ts'})
 def test_configured_fixture_call_and_argument_keys(self):
  good="import { test } from './support/observations'; test.describe('suite', () => { test('case', async ({ inspect }) => { await inspect({check:'one',persona:'reader',url:'/view',mode:'wide'}); }); });"
  cases={'configured.spec.ts':good,'wrong-call.spec.ts':good.replace('await inspect(', 'await visit('),'mutation.spec.ts':good.replace('await inspect(', 'await mutate(')}
  self.assertEqual(self.classify(cases,fixture='support/observations.ts',keys='check,persona,url,mode',call='inspect'),['configured.spec.ts'])

if __name__=='__main__':unittest.main()
