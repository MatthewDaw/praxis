import tempfile,unittest,importlib.util,fcntl
from pathlib import Path
import coordinator_reload as C
class Reload(unittest.TestCase):
 def test_cached_old_file_changed_reexec_only_coordinator(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);p=root/'helper.py';p.write_text('def ready():return False\n');spec=importlib.util.spec_from_file_location('retained_cached_helper',p);old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
   g=C.Guard([p],root/'admission.lock');calls=[];self.assertFalse(g.check(exec_fn=lambda *args:calls.append(args)));p.write_text('def ready():return True\n');self.assertFalse(old.ready(),'control must demonstrate actual stale import');self.assertTrue(g.check(exec_fn=lambda *args:calls.append(args)));self.assertEqual(len(calls),1)
 def test_busy_admission_refuses_reload(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);p=root/'helper';p.write_text('old');g=C.Guard([p],root/'admission.lock');p.write_text('new')
   with (root/'admission.lock').open('a') as held:
    fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
    with self.assertRaisesRegex(ValueError,'transaction'):g.check(exec_fn=lambda *args:self.fail('reexec during admission'))
 def test_unknown_code_refuses(self):
  with tempfile.TemporaryDirectory() as temp:
   with self.assertRaises(OSError):C.Guard([Path(temp)/'missing'],Path(temp)/'lock')
if __name__=='__main__':unittest.main()
