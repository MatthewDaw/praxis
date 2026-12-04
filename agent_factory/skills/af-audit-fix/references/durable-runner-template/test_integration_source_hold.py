import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import integration_source_hold as H
class Hold(unittest.TestCase):
 def row(self):return dict(schema=1,owner_authorized=True,owner_unit='owned.service',source_sha='a'*40,created=1000,until=2500)
 def test_exact_bounded_owner_source_only(self):
  row=self.row();before=copy.deepcopy(row);self.assertTrue(H.admitted(row,source='a'*40,owners={'owned.service'},stamp=1001));self.assertEqual(row,before)
  for change in [dict(schema=2),dict(owner_authorized=False),dict(owner_unit='foreign.service'),dict(source_sha='b'*40),dict(created=True),dict(until=float('inf')),dict(until=2801),dict(created=2000),dict(until=1000)]:self.assertFalse(H.admitted(dict(row,**change),source='a'*40,owners={'owned.service'},stamp=1001),change)
  self.assertFalse(H.admitted(row,source='a'*40,owners={'owned.service'},stamp=2500))
 def test_runtime_requires_actual_branch_and_owner(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);(root/'shared').mkdir();(root/'repo').mkdir()
   def put(name,row):(root/'shared'/name).write_text(json.dumps(row))
   put('integration-source-hold.json',self.row());put('final-repair-config.json',dict(repo_dir='repo',target_branch='landing'));put('recovery-leases.json',{'2':{'unit':'owned.service'}})
   from types import SimpleNamespace
   with patch.object(H.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='a'*40+'\n')):
    self.assertIsNotNone(H.active(root,stamp=1001));put('recovery-leases.json',{'2':{'unit':'foreign.service'}});self.assertIsNone(H.active(root,stamp=1001))
   put('recovery-leases.json',{'2':{'unit':'owned.service'}})
   with patch.object(H.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='b'*40+'\n')):self.assertIsNone(H.active(root,stamp=1001))
if __name__=='__main__':unittest.main()
