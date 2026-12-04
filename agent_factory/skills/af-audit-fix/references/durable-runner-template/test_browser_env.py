"""No lane browser starts after failed/empty owned environment admission."""
import tempfile,subprocess,types,unittest
from pathlib import Path
from unittest.mock import patch
import base_cache as B
class BrowserEnv(unittest.TestCase):
 def exercise(self,rc,output):
  with tempfile.TemporaryDirectory() as temp:
   logs=[]
   with patch.object(B.subprocess,'run',return_value=subprocess.CompletedProcess([],rc,output,'')),patch.object(B.subprocess,'Popen',return_value=types.SimpleNamespace(wait=lambda **kw:0)) as launch:
    result=B.run_playwright(Path(temp),['some.spec.ts'],'5',logs.append,'final-gate',prepare=False)
    return result,launch.call_args_list,logs
 def test_denied_never_launches(self):
  result,calls,logs=self.exercise(1,'export OWNED=not_authority');self.assertIsNone(result);self.assertEqual(calls,[]);self.assertIn('no browser launched',' '.join(logs))
 def test_empty_never_launches(self):
  result,calls,_=self.exercise(0,'');self.assertIsNone(result);self.assertEqual(calls,[])
 def test_normal_exports_retained(self):
  result,calls,_=self.exercise(0,'export OWNED=valid\n');self.assertEqual(len(calls),1);self.assertIn('export OWNED=valid',calls[0].args[0][2]);self.assertIsNone(result,'missing native report must never PASS')
if __name__=='__main__':unittest.main()
