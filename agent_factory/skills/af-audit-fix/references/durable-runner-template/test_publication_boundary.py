import importlib.util,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('boundary_repair',HERE/'final_repair.py');R=importlib.util.module_from_spec(spec);spec.loader.exec_module(R)
class Boundary(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);(self.root/'shared').mkdir();(self.root/'bin').mkdir();self.cfg=patch.object(R,'configuration',return_value={'pipeline_dir':'bin'});self.cfg.start();self.sha='a'*40
 def tearDown(self):self.cfg.stop();self.tmp.cleanup()
 def fr(self,phase='sweep',windows=None):
  (self.root/'shared/final-recheck.json').write_text(json.dumps(dict(phase=phase,windows=windows if windows is not None else {'1':['required']})))
 def module(self,body): (self.root/'bin/prepublication_audit.py').write_text(body)
 def test_idle_original(self):self.fr('fix',{});self.assertTrue(R.safe_publication_boundary(self.root,self.sha))
 def test_live_missing_module_fails(self):self.fr();self.assertFalse(R.safe_publication_boundary(self.root,self.sha))
 def test_exact_true_accepted(self):
  self.fr();self.module('def publication_compatible(root,sha): return sha == '+repr(self.sha));self.assertTrue(R.safe_publication_boundary(self.root,self.sha));self.assertFalse(R.safe_publication_boundary(self.root,'b'*40))
 def test_truthy_not_true(self):self.fr();self.module('def publication_compatible(root,sha): return 1');self.assertFalse(R.safe_publication_boundary(self.root,self.sha))
 def test_bad_proof_fails(self):self.fr();self.module('def publication_compatible(root,sha): raise ValueError("bad proof")');self.assertFalse(R.safe_publication_boundary(self.root,self.sha))
 def test_unknown_windows_not_idle(self):self.fr('fix','unknown');self.assertFalse(R.safe_publication_boundary(self.root,self.sha))
 def test_bad_source(self):self.fr();self.module('def publication_compatible(root,sha): return True');self.assertFalse(R.safe_publication_boundary(self.root,'x'))
 def test_foreign_pipeline(self):self.fr();self.cfg.stop();self.cfg=patch.object(R,'configuration',return_value={'pipeline_dir':'../other'});self.cfg.start();self.assertFalse(R.safe_publication_boundary(self.root,self.sha))
if __name__=='__main__':unittest.main()
