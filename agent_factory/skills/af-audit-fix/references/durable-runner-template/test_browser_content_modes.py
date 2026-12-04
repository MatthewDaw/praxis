"""Real Git modes and TypeScript dependency proofs for browser composition."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import browser_content as C

class BrowserModeTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
  self.ts=Path(os.environ.get('TEST_TYPESCRIPT') or os.environ.get('READONLY_TEST_TYPESCRIPT') or str(Path(__file__).parent/'node_modules/typescript'))
  if self.ts.is_file():self.ts=self.ts.parent.parent
  self.git('init','-q');self.git('config','user.name','test');self.git('config','user.email','test@localhost')
  (self.root/'e2e/specs').mkdir(parents=True)
  for name in ['a','b']:
   p=self.root/f'e2e/specs/{name}.spec.ts';p.write_text('export const value=1;');p.chmod(0o755)
  self.old=self.commit('executable baseline')
  (self.root/'e2e/specs/a.spec.ts').write_text('export const value=2;')
  self.new=self.commit('test only')
 def tearDown(self):self.tmp.cleanup()
 def git(self,*args):return subprocess.check_output(['git','-C',str(self.root),*args],stderr=subprocess.PIPE,text=True).strip()
 def commit(self,message):
  self.git('add','.');self.git('commit','-qm',message);return self.git('rev-parse','HEAD')
 def proof(self):return C.source_proof(self.root,self.old,self.new,['e2e/specs/a.spec.ts'],'e2e/specs',{'e2e/specs/a.spec.ts','e2e/specs/b.spec.ts'},self.ts)
 def test_unchanged_executable_mode_is_ordinary_source(self):
  proof=self.proof()
  self.assertEqual(proof['fresh_files'],['e2e/specs/a.spec.ts'])
  self.assertEqual(proof['reused_files'],['e2e/specs/b.spec.ts'])
 def test_executable_mode_change_refuses(self):
  (self.root/'e2e/specs/a.spec.ts').chmod(0o644);self.new=self.commit('mode change')
  with self.assertRaisesRegex(ValueError,'ordinary'):self.proof()
 def test_changed_symlink_refuses(self):
  p=self.root/'e2e/specs/a.spec.ts';p.unlink();p.symlink_to('b.spec.ts');self.new=self.commit('symlink')
  with self.assertRaisesRegex(ValueError,'ordinary'):self.proof()
 def test_unchanged_selected_symlink_refuses(self):
  self.git('reset','--hard',self.old)
  p=self.root/'e2e/specs/b.spec.ts';p.unlink();p.symlink_to('a.spec.ts');self.old=self.commit('symlink baseline')
  (self.root/'e2e/specs/a.spec.ts').write_text('export const value=3;');self.new=self.commit('test only')
  with self.assertRaisesRegex(ValueError,'ordinary'):self.proof()

if __name__=='__main__':unittest.main()
