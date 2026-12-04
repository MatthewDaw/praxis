import hashlib,json,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import corrected_final as C
import test_corrected_final as Fixtures
class CorrectedTransfer(unittest.TestCase):
 def setUp(self):
  self.f=Fixtures.CorrectedFinal('test_accepts_exact_pending_full_on_sole5_after_area_retirement');self.f.setUp();self.addCleanup(self.f.doCleanups);self.b=b=self.f.b;self.root=b.r;self.spec=self.f.spec;self.unit=self.f.unit
  cfg=json.loads((self.root/'shared/final-repair-config.json').read_text());cfg['reservation_owners']=['sample campaign'];b.save('shared/final-repair-config.json',cfg);b.d['configuration']=b.ref('shared/final-repair-config.json')
  self.native={'schema':1,'complete':False,'required_final_pending':True};b.save('oldturn/transfer-supersession.json',self.native);self.partial=b.ref('oldturn/transfer-supersession.json');b.d['old_final']['partial_supersession']=self.partial;b.reseal();self.spec['transition']=b.ref('transition.json');self.path=b.save('corrected-spec.json',self.spec)
  self.approval={'schema':1,'approved':True,'approved_by':'coordinator','spec':b.ref('corrected-spec.json'),**{k:self.spec[k] for k in ['sha','unit','lane','queue_id']}};b.save('shared/corrected-final-authority.json',self.approval)
  (self.root/'shared/corrected-final-lease.json').unlink();b.save('shared/final-browser-leases.json',{'owner':'final-gate','sha':b.old,'turn_dir':str(self.root/'oldturn'),'tree':str(self.root/'repo.git'),'parent_unit':b.oldp['parent_unit'],'lanes':{'4':'old-four','5':'old-five'}});b.save('shared/lane-reservations.json',{'lanes':{'5':{'owner':'sample campaign'},'4':{'owner':'actual audit'}}});b.save('shared/early-audit-overlap.json',{'browser_supersession':self.partial,'pending_corrected_final':{'schema':1,'lane':'5','status':'pending','predecessor_sha':b.old,'proof':self.partial}})
  self.ownership=patch.object(C,'ownership',return_value=({},[]));self.owner=self.ownership.start();self.addCleanup(self.ownership.stop);self.selected=Mock(return_value=self.native);self.module=patch.dict(sys.modules,{'final_supersession':SimpleNamespace(selected=self.selected)});self.module.start();self.addCleanup(self.module.stop)
 def claim(self):return C.claim(self.root,self.path,state=self.b.state,self_group='/user.slice/'+self.unit)
 def test_owned_transfer_preserves_audit4_and_pending_global_obligation(self):
  self.claim();self.selected.assert_called_once();lease=C.R.read(self.root/'shared/final-browser-leases.json');self.assertEqual(lease['lanes'],{'5':self.unit});r=C.R.read(self.root/'shared/lane-reservations.json');self.assertEqual(r['lanes']['4'],{'owner':'actual audit'});self.assertEqual(r['lanes']['5']['recovery_unit'],self.unit);self.assertEqual(self.b.nq['status'],'queued');self.assertEqual(self.b.oq['status'],'running')
 def test_transfer_idempotently_rechecks_sealed_owner(self):self.claim();receipt=(self.root/'newturn/corrected-source-transfer/claimed.json').read_bytes();self.claim();self.assertEqual((self.root/'newturn/corrected-source-transfer/claimed.json').read_bytes(),receipt);self.selected.assert_called_once();self.assertEqual(C.R.read(self.root/'shared/corrected-final-lease.json')['spec'],self.approval['spec'])
 def test_foreign_self_cgroup_refuses(self):
  with self.assertRaises(ValueError):C.claim(self.root,self.path,state=self.b.state,self_group='/foreign.service')
 def test_spec_byte_drift_refuses(self):self.b.save('corrected-spec.json',{});self.assertRaises(ValueError,self.claim)
 def test_unapproved_coordinator_refuses(self):self.approval['approved']=False;self.b.save('shared/corrected-final-authority.json',self.approval);self.assertRaises(ValueError,self.claim)
 def test_foreign_old_native_registry_refuses(self):self.b.save('shared/final-browser-leases.json',{});self.assertRaises(ValueError,self.claim)
 def test_foreign_reservation_is_retained(self):self.b.save('shared/lane-reservations.json',{'lanes':{'5':{'owner':'foreign'}}});self.assertRaises(ValueError,self.claim);self.assertEqual(C.R.read(self.root/'shared/lane-reservations.json')['lanes']['5']['owner'],'foreign')
 def test_actual_native_supersession_refusal_blocks_transfer(self):self.selected.side_effect=ValueError('native source changed');self.assertRaises(ValueError,self.claim)
 def test_interrupted_after_native_registry_swap_recovers_without_losing_pending5(self):
  original=C.atomic;count=0
  def fail(path,data):
   nonlocal count
   count+=1
   if count==4:raise OSError('controlled interruption before reservation swap')
   return original(path,data)
  with patch.object(C,'atomic',side_effect=fail):self.assertRaises(OSError,self.claim)
  self.assertIn('5',C.R.read(self.root/'shared/lane-reservations.json')['lanes']);self.claim();self.assertEqual(C.R.read(self.root/'shared/lane-reservations.json')['lanes']['5']['recovery_unit'],self.unit)
 def test_prepared_transfer_tamper_refuses(self):
  self.claim();p=self.root/'newturn/corrected-source-transfer/old-registry.json';p.write_text('{}');self.assertRaises(ValueError,self.claim)
 def test_exact_new_source_authorizes_without_old_pause(self):
  self.claim();F,_=C.R.modules(self.root)
  with patch('base_cache.candidate_identity'),patch.object(F,'check_cheap'):
   self.assertTrue(C.authorization(self.root,self.spec['sha'],self.spec['tree'],self.spec['turn_dir'],state=self.b.state));self.assertEqual(self.owner.call_args.kwargs.get('require_active'),False);self.assertEqual(self.owner.call_args.kwargs.get('allow_completed'),True);self.assertFalse(C.authorization(self.root,self.b.old,self.spec['tree'],self.spec['turn_dir'],state=self.b.state))
if __name__=='__main__':unittest.main()
