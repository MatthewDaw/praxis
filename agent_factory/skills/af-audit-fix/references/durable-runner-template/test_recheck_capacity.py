import contextlib,tempfile,unittest
from pathlib import Path
import recheck_capacity as C
class Capacity(unittest.TestCase):
 def test_configured_spare_reuses_one_of_four(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);lanes=(5,7,2,3,6)
   with contextlib.ExitStack() as held:
    for lane in (5,7,2,3):self.assertTrue(held.enter_context(C.claim(root,lane,lanes)).ok)
    with C.claim(root,6,lanes) as fifth:self.assertFalse(fifth.ok)
    with C.claim(root,7,lanes) as duplicate:self.assertFalse(duplicate.ok)
   with C.claim(root,6,lanes) as spare:self.assertTrue(spare.ok)
 def test_six_configured_alternatives_still_admit_only_four(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);lanes=(5,7,2,3,6,1)
   with contextlib.ExitStack() as held:
    for lane in (2,6,7,1):self.assertTrue(held.enter_context(C.claim(root,lane,lanes)).ok)
    for lane in (3,5):
     with C.claim(root,lane,lanes) as fifth:self.assertFalse(fifth.ok)
 def test_unknown_or_foreign_refuses(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);lanes=(5,7,2,3,6)
   with C.claim(root,8,lanes) as foreign:self.assertFalse(foreign.ok)
   (root/'recheck-3.lock').symlink_to(root/'unknown')
   with C.claim(root,6,lanes) as unknown:self.assertFalse(unknown.ok)
 def test_cannot_raise_bound(self):
  with tempfile.TemporaryDirectory() as temp:
   with C.claim(Path(temp),6,(6,),limit=5) as result:self.assertFalse(result.ok)
if __name__=='__main__':unittest.main()
