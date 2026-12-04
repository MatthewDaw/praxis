import json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import final_browser as F,early_audit as E
class RepairProtection(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.r=Path(self.temp.name);(self.r/'shared').mkdir();self.t=self.r/'turn';(self.t/'jobs').mkdir(parents=True);self.u=F.JOB_PREFIX+'corrected.service';self.sha='a'*40;self.d=dict(owner='final-gate',sha=self.sha,tree=str(self.r/'tree'),turn_dir=str(self.t),parent_unit=self.u,lanes={'5':self.u});self.st={'items':{'final-gate':dict(kind='final-gate',branch='target',turns=[dict(dir=str(self.t))])}};self.put('shared/final-browser-leases.json',self.d);self.put('turn/jobs/job.json',dict(unit=self.u,turn_dir=str(self.t)))
 def put(self,p,d):(self.r/p).write_text(json.dumps(d))
 def test_inactive_original_reserves_pending_corrected_five(self):
  self.put('shared/early-audit-overlap.json',dict(pending_corrected_final={'status':'pending'}));pending=Mock()
  with patch.dict(sys.modules,{'final_supersession':SimpleNamespace(pending=pending)}):result=F.protected(self.r,self.st,state=lambda u:'inactive')
  self.assertEqual(result,dict(protected={'5'},errors=[]));pending.assert_called_once()
 def test_inactive_corrected_releases_only_after_exact_authorization(self):
  self.put('shared/corrected-final-lease.json',dict(sha=self.sha,tree=self.d['tree'],turn_dir=str(self.t),unit=self.u));auth=Mock(return_value=True);state=lambda u:'inactive'
  with patch.dict(sys.modules,{'corrected_final':SimpleNamespace(authorization=auth)}):result=F.protected(self.r,self.st,state=state)
  self.assertEqual(result,dict(protected=set(),errors=[]));self.assertIs(auth.call_args.kwargs['state'],state)
 def test_corrected_authorization_refusal_protects_lane(self):
  self.put('shared/corrected-final-lease.json',dict(sha=self.sha,tree=self.d['tree'],turn_dir=str(self.t),unit=self.u))
  with patch.dict(sys.modules,{'corrected_final':SimpleNamespace(authorization=lambda *a,**k:False)}):result=F.protected(self.r,self.st,state=lambda u:'inactive')
  self.assertEqual(result['protected'],{'5'});self.assertTrue(result['errors'])
 def test_superseded_old_source_never_gets_early_overlap_authority(self):
  self.put('shared/early-audit-overlap.json',dict(browser_supersession={'path':'proof'}))
  with patch.object(E,'validate',side_effect=AssertionError('must reject before old live validation')):self.assertFalse(E.authorization(self.r,self.sha,self.r/'tree',self.t))
