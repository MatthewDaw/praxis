from pathlib import Path
import json,tempfile,unittest
from unittest.mock import patch,Mock
import response_drain as D
class Controls(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);(self.root/'shared').mkdir();self.path=self.root/'shared/corrected-response-drain-authority-v2.json';self.spec=dict(sha='a'*40,tree=str(self.root/'tree'),turn_dir=str(self.root/'turn'),floor_mb=6500);self.plan=dict(units={'3':'native3.service','5':'native5.service'},source_spec={'path':'spec','sha256':'s'});self.a=dict(approved_by='coordinator',mode='native-full',expires=200,sha=self.spec['sha'],units=self.plan['units'],project=str(self.root/'tree/mvpvu'),source_spec=self.plan['source_spec'],preload_sha256='ok',proofs=[dict(path='proof',sha256='ok')],inputs=[dict(path='input',sha256='ok')]);self.save()
  self.F=Mock();self.patches=[patch.object(D.R,'modules',return_value=(self.F,None)),patch.object(D.S,'authority',return_value=(self.spec,self.plan,None)),patch.object(D.S,'ownership'),patch.object(D.B,'candidate_identity'),patch.object(D.C,'available_mb',return_value=6500),patch.object(D,'digest',return_value='ok'),patch.object(D.time,'time',return_value=100),patch.object(Path,'read_text',autospec=True,side_effect=lambda p,*a,**k:'0::/native3.service'if str(p)=='/proc/self/cgroup'else self._read(p,*a,**k))];self._read=Path.read_text
  for p in self.patches:p.start();self.addCleanup(p.stop)
 def save(self):self.path.write_text(json.dumps(self.a))
 def test_exact_floor_and_proofs(self):self.assertEqual(D.admission(self.root,'3')[1]['sha'],self.spec['sha'])
 def test_expired(self):self.a['expires']=100;self.save();self.assertRaises(Exception,D.admission,self.root,'3')
 def test_foreign_unit(self):self.assertRaises(Exception,D.admission,self.root,'5');D.S.ownership.assert_not_called()
 def test_source(self):self.a['sha']='b'*40;self.save();self.assertRaises(Exception,D.admission,self.root,'3')
 def test_spec(self):self.a['source_spec']={};self.save();self.assertRaises(Exception,D.admission,self.root,'3')
 def test_floor(self):D.C.available_mb.return_value=6499;self.assertRaises(Exception,D.admission,self.root,'3')
 def test_preload(self):D.digest.return_value='changed';self.assertRaises(Exception,D.admission,self.root,'3')
 def test_proof_drift(self):D.digest.side_effect=['ok','changed'];self.assertRaises(Exception,D.admission,self.root,'3')
 def test_ownership(self):D.S.ownership.side_effect=RuntimeError('foreign');self.assertRaises(Exception,D.admission,self.root,'3')
 def test_source_clean(self):D.B.candidate_identity.side_effect=RuntimeError('dirty');self.assertRaises(Exception,D.admission,self.root,'3')
 def test_stack(self):self.F.stack_ready.side_effect=RuntimeError('cold');self.assertRaises(Exception,D.admission,self.root,'3')
 def test_cheap(self):self.F.check_cheap.side_effect=RuntimeError('pending');self.assertRaises(Exception,D.admission,self.root,'3')
if __name__=='__main__':unittest.main()
