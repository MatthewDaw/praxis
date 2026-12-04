#!/usr/bin/env python3
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('bindings',Path(__file__).with_name('recheck_source_bindings.py'));B=importlib.util.module_from_spec(spec);spec.loader.exec_module(B)
class SourceBindings(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.repo=self.root/'repo';self.repo.mkdir();self.git(self.repo,'init','-q');self.git(self.repo,'config','user.name','Replay');self.git(self.repo,'config','user.email','replay@local');(self.repo/'source').write_text('exact');self.git(self.repo,'add','source');self.git(self.repo,'commit','-qm','exact');self.sha=self.git(self.repo,'rev-parse','HEAD');self.tree=self.root/'nested'/'frozen';self.git(self.repo,'worktree','add','-q','--detach',str(self.tree),self.sha)
 def git(self,p,*args):return subprocess.check_output(['git','-C',str(p),*args],stderr=subprocess.DEVNULL,text=True).strip()
 def run_admission(self,tree=None,sha=None):return B.admission(self.root,tree or self.tree,sha or self.sha,recheck=True)
 def test_real_worktree_and_both_admin_roots(self):
  d=self.run_admission();self.assertEqual(d['env']['AUDIT_SOURCE_TREE'],str(self.tree));self.assertEqual(d['env']['AUDIT_WT'],str(self.tree));self.assertTrue(d['source_read_only']);self.assertTrue(d['git_administration_read_only']);self.assertIn(str((self.repo/'.git').resolve()),d['bind_ro']);self.assertIn(str(Path(self.git(self.tree,'rev-parse','--git-dir')).resolve()),d['bind_ro']);self.assertIn(str(self.tree),d['bind_ro'])
 def test_regular_checkout(self):self.assertEqual(self.run_admission(self.repo)['bind_ro'],[str(self.repo),str(self.repo/'.git')])
 def test_resolved_source_symlink(self):
  link=self.root/'target';link.symlink_to(self.tree,target_is_directory=True);self.assertEqual(self.run_admission(link)['source'],str(self.tree))
 def test_wrong_head(self):
  with self.assertRaises(ValueError):self.run_admission(sha='b'*40)
 def test_invalid_build(self):
  with self.assertRaises(ValueError):self.run_admission(sha='short')
 def test_dirty_tracked(self):
  (self.tree/'source').write_text('changed')
  with self.assertRaises(ValueError):self.run_admission()
 def test_dirty_untracked(self):
  (self.tree/'newsource').write_text('untracked')
  with self.assertRaises(ValueError):self.run_admission()
 def test_ignored_artifact(self):
  (self.repo/'.git/info/exclude').write_text('artifact\n');(self.tree/'artifact').write_text('ignored');self.assertTrue(self.run_admission())
 def test_nested_subdirectory(self):
  sub=self.tree/'sub';sub.mkdir()
  with self.assertRaises(ValueError):self.run_admission(sub)
 def test_not_git(self):
  plain=self.root/'plain';plain.mkdir()
  with self.assertRaises(ValueError):self.run_admission(plain)
 def test_foreign_source(self):
  with self.assertRaises(ValueError):B.admission(self.root/'nested',self.repo,self.sha,recheck=True)
 def test_foreign_common_admin(self):
  with self.assertRaises(ValueError):B.admission(self.tree,self.tree,self.sha,recheck=True)
 def test_missing_git_administration(self):
  (self.tree/'.git').unlink()
  with self.assertRaises(ValueError):self.run_admission()
 def test_environment_cannot_redirect_git(self):
  with patch.dict(os.environ,{'GIT_DIR':'/absent','GIT_WORK_TREE':'/foreign','GIT_INDEX_FILE':'/absent'}):self.assertTrue(self.run_admission())
 def test_original_audit_has_no_new_git_policy(self):
  with patch.object(B,'_git',side_effect=AssertionError('must not probe')):self.assertIsNone(B.admission('/absent','/absent','old',recheck=False));self.assertEqual(B.prompt_note(None),'')
 def test_prompt_exact_source_and_behavior(self):
  d=self.run_admission();p=B.prompt_note(d);self.assertIn(str(self.tree),p);self.assertIn(self.sha,p);self.assertIn('read only',p);self.assertIn('selectOption',p);self.assertIn('expected results',p)
 def test_codex_ro_source_excludes_only_declared_write_grants(self):
  sp=importlib.util.spec_from_file_location('source_binding_engine',Path(__file__).with_name('engine.py'));E=importlib.util.module_from_spec(sp);sp.loader.exec_module(E);d=self.run_admission();turn=self.root/'turn';turn.mkdir();evidence=self.root/'evidence';evidence.mkdir()
  with patch.dict(os.environ,dict(d['env'],AUDIT_TURN_DIR=str(turn),AUDIT_EVIDENCE_DIR=str(evidence),HOME=str(turn)),clear=True):dirs=E.add_dirs(turn)
  self.assertIn(str(evidence),dirs)
  self.assertTrue(all(not any(Path(x).resolve().is_relative_to(Path(ro)) for ro in d['bind_ro']) for x in dirs))
 def test_original_codex_worktree_write_grants_unchanged(self):
  sp=importlib.util.spec_from_file_location('source_binding_engine',Path(__file__).with_name('engine.py'));E=importlib.util.module_from_spec(sp);sp.loader.exec_module(E);turn=self.root/'turn';turn.mkdir()
  with patch.dict(os.environ,{'AUDIT_WT':str(self.tree),'HOME':str(turn)},clear=True):dirs=E.add_dirs(turn)
  self.assertIn(str(self.tree),dirs);self.assertIn(str(self.repo/'.git'),dirs)
 def test_ambiguous_bind_path(self):
  tree=self.root/'space worktree';self.git(self.repo,'worktree','add','-q','--detach',str(tree),self.sha)
  with self.assertRaises(ValueError):self.run_admission(tree)
if __name__=='__main__':unittest.main(verbosity=2)
