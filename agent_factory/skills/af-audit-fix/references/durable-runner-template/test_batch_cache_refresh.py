import argparse,json,tempfile,unittest,os,time
from pathlib import Path
from unittest.mock import patch
import base_cache as B
REAL_PRUNE=B.prune
REAL_RUN=B.subprocess.run

class BatchCacheRefresh(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.sha='a'*40;self.files=['e2e/safety-net/specs/public/'+x+'.spec.ts' for x in ['a','b']];self.ids={f:[f.split('specs/')[1]+'::case'] for f in self.files};self.project=self.root/getattr(B,'PROJ','mvpvu');self.project.mkdir(parents=True,exist_ok=True)
  for f in self.files:p=self.project/f;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('stable spec')
  self.args=argparse.Namespace(sha=self.sha,tree=str(self.root),kind='playwright',workspace='',specs=self.files,lane='3',out=str(self.root/'out.json'),item='final-gate',no_cache=False,lookup_only=False,refresh_cache_per_batch=True,expected_file_ids=self.ids)
  self.calls=[];self.inject=lambda:None
  def run(kind,tree,ws,files,lane):
   self.calls.append(files);self.inject();return {self.ids[f][0]:'passed' for f in files}
  self.run=run
  for p in [patch.object(B,'CACHE',self.root/'cache'),patch.object(B,'PLAYWRIGHT_BATCH_FILES',1),patch.object(B,'prune'),patch.object(B,'fingerprint',return_value='fp'),patch.object(B,'candidate_identity',return_value=self.sha),patch.object(B.subprocess,'run',return_value=argparse.Namespace(stdout=self.sha+'\n'))]:p.start();self.addCleanup(p.stop)
 def cache(self,f,status='passed',**changes):
  B.store(self.sha,'playwright','fp','',f,B.file_hash(self.project/f),{self.ids[f][0]:status});p=B.entry_path(self.sha,'playwright','fp','',f);d=json.loads(p.read_text());d.update(changes);p.write_text(json.dumps(d));return p
 def resolve(self):return B.resolve_candidate(self.args,lambda x:None,self.run)
 def test_later_exact_completed_file_reused_with_hash_provenance(self):
  self.inject=lambda:self.cache(self.files[1]);rc,s=self.resolve();self.assertEqual(rc,0);self.assertEqual(self.calls,[[self.files[0]]]);self.assertEqual(s['ran_missing'],1);self.assertEqual(s['hits'],1);p=B.entry_path(self.sha,'playwright','fp','',self.files[1]);self.assertEqual(s['cache_provenance'][self.files[1]]['sha256'],B.sha256(p.read_bytes()));self.assertEqual(B.sha256(s['cache_provenance'][self.files[1]]['entry_json']),B.sha256(p.read_bytes()))
 def test_bad_and_skip_preserved_verbatim(self):
  self.cache(self.files[0],'failed');self.cache(self.files[1],'skipped');rc,s=self.resolve();self.assertEqual(rc,0);self.assertFalse(self.calls);self.assertEqual(set(json.loads(Path(self.args.out).read_text()).values()),{'failed','skipped'})
 def test_incomplete_identity_set_never_reused(self):
  self.inject=lambda:self.cache(self.files[1],results={'other::case':'passed'});rc,s=self.resolve();self.assertEqual(rc,0);self.assertEqual(len(self.calls),2)
 def test_wrong_cache_source_or_fixture_or_file_binding_never_reused(self):
  for field,value in [('sha','b'*40),('fp','foreign'),('spec','foreign'),('kind','vitest'),('workspace','foreign'),('spec_sha','foreign')]:
   with self.subTest(field=field):
    self.cache(self.files[1],**{field:value});self.assertIsNone(B.verified_completed_entry(self.sha,'playwright','fp','',self.files[1],B.file_hash(self.project/self.files[1]),self.ids[self.files[1]]))
 def test_fixture_changes_refuse_before_first_native_case(self):
  with patch.object(B,'fingerprint',side_effect=['fp','different']):rc,s=self.resolve()
  self.assertEqual(rc,1);self.assertFalse(s['complete']);self.assertFalse(self.calls)
 def test_source_changes_refuse_before_dynamic_cache_reuse(self):
  self.cache(self.files[0]);self.cache(self.files[1])
  with patch.object(B,'candidate_identity',side_effect=[self.sha,ValueError('source changed')]):rc,s=self.resolve()
  self.assertEqual(rc,1);self.assertFalse(s['complete'])
 def test_no_cache_runs_every_file_without_refresh(self):
  self.cache(self.files[0]);self.cache(self.files[1]);self.args.no_cache=True;rc,s=self.resolve();self.assertEqual(rc,0);self.assertEqual(self.calls,[self.files]);self.assertEqual(s['hits'],0)
 def test_preserve_cache_keeps_actual_expired_entry_and_default_prunes_only_test_fixture(self):
  old=B.CACHE/('b'*12);old.mkdir(parents=True);evidence=old/'retained-test-fixture.json';evidence.write_text('temporary test evidence');past=time.time()-13*3600;os.utime(old,(past,past))
  def command(cmd,**kw):return argparse.Namespace(stdout=self.sha+'\n') if cmd[0]=='git' else REAL_RUN(cmd,**kw)
  self.args.preserve_cache=True
  with patch.object(B,'prune',REAL_PRUNE),patch.object(B.subprocess,'run',side_effect=command):
   rc,s=self.resolve();self.assertEqual(rc,0);self.assertTrue(evidence.exists())
   self.args.preserve_cache=False;rc,s=self.resolve();self.assertEqual(rc,0);self.assertFalse(old.exists())
 def test_unknown_or_interrupted_cache_verdict_never_reused(self):
  for status in ['interrupted','magic']:
   self.cache(self.files[0],status);self.assertIsNone(B.verified_completed_entry(self.sha,'playwright','fp','',self.files[0],B.file_hash(self.project/self.files[0]),self.ids[self.files[0]]))

if __name__=='__main__':unittest.main()
