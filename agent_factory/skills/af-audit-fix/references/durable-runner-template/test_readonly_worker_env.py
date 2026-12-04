from pathlib import Path
import tempfile,json,unittest
from unittest.mock import patch,Mock
import readonly_worker_env as E
class Controls(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);(self.root/'shared').mkdir();self.path=self.root/'shared/readonly-worker-argv-authority-v3.json';self.ref={'path':'review','sha256':'ok'};self.spec=dict(sha='a'*40,tree=str(self.root/'tree'),floor_mb=6500,readonly_parallel_authority=self.ref);self.plan=dict(units={'3':'n3','5':'n5'},source_spec={'path':'spec','sha256':'ok'});self.a=dict(approved_by='coordinator',mode='future-readonly-argv',expires=200,sha=self.spec['sha'],source_spec=self.plan['source_spec'],units=self.plan['units'],project=self.spec['tree']+'/mvpvu',tree=self.spec['tree'],floor_mb=6500,preload_sha256='ok',memory_max_bytes=6*1024**3,readonly_authority=self.ref);self.save();self.F=Mock();self.F.unit_state.return_value='active';self.patches=[patch.object(E.D,'admission'),patch.object(E.D,'digest',return_value='ok'),patch.object(E.S,'authority',return_value=(self.spec,self.plan,None)),patch.object(E.R,'modules',return_value=(self.F,None)),patch.object(E.R,'obj',return_value={'files':{'mvpvu/test':'hash'}}),patch.object(E.P,'authorized',return_value=True),patch.object(E.subprocess,'check_output',return_value=str(6*1024**3)),patch.object(E.time,'time',return_value=100)]
  for p in self.patches:p.start();self.addCleanup(p.stop)
 def save(self):self.path.write_text(json.dumps(self.a))
 def test_valid(self):self.assertIn('READONLY_WORKER_AUTHORITY=',E.environment(self.root,'3'))
 def test_denied_base(self):E.D.admission.side_effect=ValueError('denied');self.assertRaises(Exception,E.environment,self.root,'3')
 def test_expired(self):self.a['expires']=100;self.save();self.assertRaises(Exception,E.environment,self.root,'3')
 def test_source(self):self.a['sha']='b'*40;self.save();self.assertRaises(Exception,E.environment,self.root,'3')
 def test_review(self):E.P.authorized.return_value=False;self.assertRaises(Exception,E.environment,self.root,'3')
 def test_preload(self):E.D.digest.return_value='changed';self.assertRaises(Exception,E.environment,self.root,'3')
 def test_cap(self):E.subprocess.check_output.return_value='1';self.assertRaises(Exception,E.environment,self.root,'3')
 def test_inactive(self):self.F.unit_state.return_value='inactive';self.assertRaises(Exception,E.environment,self.root,'3')
 def test_spec(self):self.a['source_spec']={};self.save();self.assertRaises(Exception,E.environment,self.root,'3')
 def test_floor(self):self.a['floor_mb']=1;self.save();self.assertRaises(Exception,E.environment,self.root,'3')
if __name__=='__main__':unittest.main()
