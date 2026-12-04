import unittest,tempfile
from pathlib import Path
from heavy_check_pressure import collect
class Tests(unittest.TestCase):
 def test_exact_owned_deduplicated_window(self):
  with tempfile.TemporaryDirectory()as d:
   p=Path(d)/'log';a='2026-12-04T06:07:21-0700 ACTION wire=memory-guard lane=- host MemAvailable 2263 MB < 3000 MB: killed node pid 12 (1214 MB) in audit-repairturn-case-1.service; the turn continues\n';b=a.replace('pid 12','pid 13')
   p.write_text(a+a);self.assertEqual(collect(p,0,2e9),[])
   p.write_text(a+a+b+a.replace('repairturn-','other-'));self.assertEqual(len(collect(p,0,2e9)),2);self.assertEqual(collect(p,2e9,3e9),[])
   p.write_text(a+b+'malformed');self.assertEqual(len(collect(p,0,2e9)),2)
if __name__=='__main__':unittest.main()
