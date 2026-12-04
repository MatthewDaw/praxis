from pathlib import Path
import tempfile,json,unittest
from unittest.mock import patch,Mock
import corrected_batch_hold as H
class Controls(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);(self.root/'shared').mkdir();self.td=self.root/'turn';self.td.mkdir();self.p=self.root/'shared/corrected-native-batch-hold.json';self.spec=dict(sha='a'*40,tree=str(self.root/'tree'),turn_dir=str(self.td),integration_run=str(self.root/'integration/app/run'));self.plan=dict(units={'3':'n3','5':'n5'},source_spec={'path':'spec','sha256':'ok'});self.a=dict(schema=1,approved_by='coordinator',claim_id='test-hold',sha=self.spec['sha'],units=self.plan['units'],source_spec=self.plan['source_spec'],created=0,expires=200,critical_unit='test-job-app-correction.service',critical_job=str(self.root/'job.json'),critical_log=str(self.root/'job.log'));self.save();self.F=Mock();self._read=Path.read_text;self.patches=[patch.object(H.S,'authority',return_value=(self.spec,self.plan,None)),patch.object(H.R,'modules',return_value=(self.F,None)),patch.object(H.R,'configuration',return_value={'area_job_prefix':'test-job-'}),patch.object(H.R,'read',return_value={'lanes':{'2':{'item':'app'}}}),patch.object(H.S,'ownership'),patch.object(H.B,'candidate_identity'),patch.object(H.D,'digest',return_value='seal'),patch.object(H.time,'time',return_value=100),patch.object(H.time,'sleep'),patch.object(H,'terminal',side_effect=[False,False,True,True]),patch.object(Path,'read_text',autospec=True,side_effect=lambda p,*a,**kw:'0::/n3'if str(p)=='/proc/self/cgroup'else self._read(p,*a,**kw))]
  for p in self.patches:p.start();self.addCleanup(p.stop)
 def save(self):self.p.write_text(json.dumps(self.a))
 def test_no_control(self):self.p.unlink();self.assertFalse(H.wait(self.root,'3'));H.S.authority.assert_not_called()
 def test_holds_then_terminal(self):self.assertTrue(H.wait(self.root,'3'));self.assertEqual(len(list(self.td.glob('*-ack.json'))),1);H.time.sleep.assert_called_once_with(2)
 def test_expired(self):self.a['expires']=99;self.save();self.assertFalse(H.wait(self.root,'3'));self.assertFalse(list(self.td.glob('*ack.json')))
 def test_unbounded(self):self.a['expires']=601;self.save();self.assertRaises(Exception,H.wait,self.root,'3')
 def test_source(self):self.a['sha']='b'*40;self.save();self.assertRaises(Exception,H.wait,self.root,'3')
 def test_foreign_unit(self):self.assertRaises(Exception,H.wait,self.root,'5')
 def test_foreign_critical(self):self.a['critical_unit']='foreign.service';self.save();self.assertRaises(Exception,H.wait,self.root,'3')
 def test_owner(self):H.S.ownership.side_effect=ValueError('foreign');self.assertRaises(Exception,H.wait,self.root,'3');self.assertFalse(list(self.td.glob('*ack.json')))
 def test_dirty(self):H.B.candidate_identity.side_effect=ValueError('dirty');self.assertRaises(Exception,H.wait,self.root,'3')
 def test_tamper_during_hold(self):H.D.digest.side_effect=['seal','changed'];self.assertRaises(Exception,H.wait,self.root,'3')
 def test_separate_renewal_preserves_original_claim(self):
  original=self.p.read_bytes();renew=self.root/'shared/corrected-native-batch-hold-renewal.json';renew.write_bytes(original);self.assertTrue(H.wait(self.root,'3',control_name=renew.name));self.assertEqual(self.p.read_bytes(),original);ack=json.loads(next(self.td.glob('*-ack.json')).read_text());self.assertEqual(ack['claim']['path'],str(renew))
 def test_unknown_control_path(self):self.assertRaises(Exception,H.wait,self.root,'3',control_name='../foreign.json')
class Terminal(unittest.TestCase):
 def test_real_registration_and_log(self):
  with tempfile.TemporaryDirectory()as d:
   root=Path(d);a=dict(critical_job=str(root/'job.json'),critical_log=str(root/'job.log'),critical_unit='job.service');self.assertFalse(H.terminal(root,a,lambda u:'inactive'));(root/'job.json').write_text(json.dumps(dict(unit='job.service',log=a['critical_log'])));(root/'job.log').write_text('running\n');self.assertFalse(H.terminal(root,a,lambda u:'inactive'));(root/'job.log').write_text('failed retained\nEXIT=1\n');self.assertFalse(H.terminal(root,a,lambda u:'active'));self.assertTrue(H.terminal(root,a,lambda u:'inactive'));self.assertFalse(H.terminal(root,a,lambda u:'unknown'))
if __name__=='__main__':unittest.main()
