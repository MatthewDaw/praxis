import tempfile,unittest,types,json,subprocess
from pathlib import Path
from unittest.mock import patch
import corrected_env as E
class CorrectedEnv(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.r=Path(self.tmp.name);self.t=self.r/'turn';self.t.mkdir();self.spec=dict(sha='a'*40,tree=str(self.r/'tree'),turn_dir=str(self.t),floor_mb=6500);self.unit='exact-native3.service';self.plan=dict(units={'3':self.unit,'5':'exact-native5.service'});self.fake=types.SimpleNamespace(unit_state=lambda u:'active',check_cheap=lambda *a:None);original=Path
  def path(value):return types.SimpleNamespace(read_text=lambda:'0::/user.slice/'+self.unit)if str(value)=='/proc/self/cgroup'else original(value)
  for p in [patch.object(E.R,'modules',return_value=(self.fake,None)),patch.object(E.S,'authority',return_value=(self.spec,self.plan,{})),patch.object(E.S,'ownership'),patch.object(E.B,'candidate_identity'),patch.object(E,'Path',side_effect=path),patch.object(E.time,'sleep')]:p.start();self.addCleanup(p.stop)
 def test_exact_floor_admits_and_records_before_browser(self):
  with patch.object(E.C,'available_mb',return_value=6500):row=E.admit(self.r,'3')
  self.assertEqual(row['available_mb'],6500);self.assertEqual(row['waits'],0);self.assertEqual(json.loads((self.t/'shard-3-fresh-env-admission.jsonl').read_text())['unit'],self.unit)
 def test_below_floor_waits_and_only_admits_after_recovery(self):
  with patch.object(E.C,'available_mb',side_effect=[6499,6501]),patch.object(E.time,'monotonic',side_effect=[0,1]):row=E.admit(self.r,'3')
  self.assertEqual(row['waits'],1);self.assertEqual(row['available_mb'],6501);E.time.sleep.assert_called_once_with(10)
 def test_bounded_below_floor_never_writes_admission(self):
  with patch.object(E.C,'available_mb',return_value=6499),patch.object(E.time,'monotonic',side_effect=[0,1201]):self.assertRaises(ValueError,E.admit,self.r,'3')
  self.assertFalse(list(self.t.glob('*admission*')))
 def test_foreign_unit_refuses_without_memory_or_browser(self):
  self.unit='foreign.service'
  with patch.object(E.C,'available_mb')as available:self.assertRaises(ValueError,E.admit,self.r,'3');available.assert_not_called()
 def test_source_drift_after_wait_refuses_without_admission(self):
  with patch.object(E.C,'available_mb',return_value=6500),patch.object(E.B,'candidate_identity',side_effect=ValueError('source changed')):self.assertRaises(ValueError,E.admit,self.r,'3')
  self.assertFalse(list(self.t.glob('*admission*')))
 def test_undeclared_lane_refuses(self):self.assertRaises(ValueError,E.admit,self.r,'7')
 def test_ownership_rechecked_after_wait(self):
  with patch.object(E.C,'available_mb',side_effect=[6400,6500]),patch.object(E.time,'monotonic',side_effect=[0,1]):E.admit(self.r,'3')
  self.assertEqual(E.S.ownership.call_count,2)
 def test_emitted_shell_stops_before_browser_when_guard_refuses(self):
  command=E.emit(self.r/'path with space','3');p=subprocess.run(['bash','-c','python3(){ echo guard;return 7; }; '+command+'\necho BROWSER_STARTED'],capture_output=True,text=True);self.assertEqual(p.returncode,7);self.assertEqual(p.stdout.strip(),'guard')
if __name__=='__main__':unittest.main()
