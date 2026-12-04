import copy,fcntl,importlib.util,json,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import prepublication_audit as P,final_repair as R
class Provisional(unittest.TestCase):
 def test_bounded_explicit_control(self):
  row=dict(schema=1,enabled=True,owner_authorized=True,created=1000,until=2000,source_sha='a'*40,source_base='b'*40,lanes=['1','6','7'])
  self.assertEqual(P.control(row,stamp=1500),row)
  for changes in [dict(schema=0),dict(enabled=False),dict(owner_authorized=False),dict(created=1600),dict(until=1500),dict(until=8201),dict(until=float('inf')),dict(created=True),dict(source_sha='bad'),dict(source_base='a'*40),dict(lanes=['1','1'])]:
   with self.subTest(changes=changes),self.assertRaises((ValueError,TypeError)):P.control(dict(row,**changes),stamp=1500)
 def test_compat_exact_detached_owned_window(self):
  with tempfile.TemporaryDirectory() as name:
   root=Path(name);tree=root/'recheck-1'/'candidate';tree.mkdir(parents=True)
   def git(*args):return subprocess.check_output(['git','-C',str(tree),*args],text=True).strip()
   git('init','-q');git('-c','user.name=test','-c','user.email=test@example.invalid','commit','--allow-empty','-qm','fixture');sha=git('rev-parse','HEAD');git('checkout','-q','--detach',sha)
   for d in ['shared','config','lanes/1','integration']: (root/d).mkdir(parents=True,exist_ok=True)
   (root/'lanes/1/target').symlink_to(tree);(root/'lanes/1/state').mkdir();(root/'lanes/1/state/build').write_text(sha)
   spec=dict(integration_run=str(root/'integration'),tree=str(root/'full'));(root/'integration/manifest.json').write_text(json.dumps(dict(worktree=str(root/'integrator'))))
   row=dict(source_sha=sha,source_base='b'*40,lanes=['1','6','7'],corrected_spec=dict(path='spec',sha256='sealed'));sealed=dict(path='control',sha256='sealed')
   fr=dict(mode='rounds',phase='sweep',tip=sha,run='main',round=14,frozen_ts=1000,run_cases=['A'],run_neighbors=[],unpublished_audit=dict(accepted=False,authority=sealed,corrected_spec=row['corrected_spec']))
   import sweep_gate as G
   from types import SimpleNamespace
   p=SimpleNamespace(root=root,sh=root/'shared');meta,directory,config,registry=G.paths(p,fr);directory.mkdir(parents=True);config.write_text(json.dumps(meta));window=dict(cases=['A'],run='main');census=dict(meta,windows={'1':window});registry.write_text(json.dumps(census))
   state=root/'shared/final-recheck.json'
   def save():state.write_text(json.dumps(fr));registry.write_text(json.dumps(census))
   save()
   with (directory/'lane-1.lock').open('a') as lock,patch.object(P,'authority',return_value=(row,spec,sealed)),patch.object(R,'configuration',return_value=dict(target_branch='landing')),patch.object(R,'git',return_value='b'*40):
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);self.assertTrue(P.publication_compatible(root,sha))
    for mutate in [lambda:fr.update(tip='c'*40),lambda:census['windows']['1'].update(run='foreign'),lambda:census['windows']['1'].update(cases=['foreign']),lambda:census.update(windows={'2':dict(cases=['A'],run='main')})]:
     before=copy.deepcopy(fr);oldcensus=copy.deepcopy(census);mutate();save();self.assertFalse(P.publication_compatible(root,sha));fr=before;census=oldcensus;save()
    self.assertFalse(P.publication_compatible(root,'c'*40))
    (tree/'dirty').write_text('dirty');self.assertFalse(P.publication_compatible(root,sha));(tree/'dirty').unlink()
    git('checkout','-q','master');self.assertFalse(P.publication_compatible(root,sha));git('checkout','-q','--detach',sha)
    fcntl.flock(lock,fcntl.LOCK_UN);self.assertFalse(P.publication_compatible(root,sha))

if __name__=='__main__':unittest.main()
