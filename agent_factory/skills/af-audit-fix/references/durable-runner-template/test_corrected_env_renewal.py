from pathlib import Path
import tempfile,sys,unittest
from unittest.mock import patch
import corrected_env as E,corrected_batch_hold as H
class Renewal(unittest.TestCase):
 def test_fresh_process_waits_before_memory_admission(self):
  with tempfile.TemporaryDirectory()as d:
   root=Path(d);(root/'shared').mkdir();(root/'shared/corrected-native-batch-hold-renewal.json').write_text('{}');calls=[]
   with patch.object(sys,'argv',['corrected_env','--root',str(root),'--lane','3']),patch.object(H,'wait',side_effect=lambda *a,**k:calls.append('renewal')),patch.object(E,'admit',side_effect=lambda *a,**k:calls.append('fresh-memory')):E.main()
   self.assertEqual(calls,['renewal','fresh-memory'])
 def test_denied_renewal_never_admits_browser(self):
  with tempfile.TemporaryDirectory()as d:
   root=Path(d);(root/'shared').mkdir();(root/'shared/corrected-native-batch-hold-renewal.json').write_text('{}')
   with patch.object(sys,'argv',['corrected_env','--root',str(root),'--lane','3']),patch.object(H,'wait',side_effect=ValueError('denied')),patch.object(E,'admit')as admitted:self.assertRaises(ValueError,E.main);admitted.assert_not_called()
if __name__=='__main__':unittest.main()
