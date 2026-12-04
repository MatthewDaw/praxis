import json,sys,unittest
from pathlib import Path
from unittest.mock import patch
import corrected_handoff as H
import test_corrected_final as Fixtures
class Handoff(unittest.TestCase):
 def setUp(self):
  self.f=Fixtures.CorrectedFinal('test_accepts_exact_pending_full_on_sole5_after_area_retirement');self.f.setUp();self.addCleanup(self.f.doCleanups);self.b=b=self.f.b;self.root=b.r;self.run=b.run;self.unit='sample-job-final-corrected-full-'+b.new[:12]+'.service';b.states[self.unit]='inactive';b.states['integrator.service']='inactive';b.save('integration/manifest.json',dict(unit='integrator.service',job_item='area',worktree=str(b.r/'repo.git')))
  # The full owned source is a genuinely published area aggregate in Fixtures.
  (self.root/'shared/corrected-final-lease.json').unlink();self.gates=patch.dict(sys.modules,{'launch_integrator':type('L',(),{'gate_jobs':staticmethod(lambda prefix:[])})});self.gates.start();self.addCleanup(self.gates.stop)
  listing=patch.object(H,'native_list',side_effect=self.list);self.listing=listing.start();self.addCleanup(listing.stop)
 def list(self,root,tree,td,sha):
  (td/'list.json').write_text(json.dumps(H.R.obj(root,self.b.newp['list'])));(td/'specs.txt').write_text('e2e/safety-net/specs/a.spec.ts\n')
 def prepare(self):return H.prepare(self.root,self.run,state=self.b.state)
 def test_prepares_registered_source_exact_authority_and_pending_job(self):
  spec,td=self.prepare();self.assertEqual(spec['unit'],self.unit);self.assertEqual(H.R.read(self.root/'shared/corrected-final-authority.json')['spec'],H.W.ref(td/'spec.json'));st=H.R.read(self.root/'debt-campaign/state.json');self.assertEqual(st['items']['final-gate']['lane'],'5');self.assertEqual(H.R.queue(self.root)[spec['queue_id']]['status'],'running');self.assertEqual(self.b.oq['status'],'running')
 def test_active_integrator_refuses_without_state_change(self):
  before=(self.root/'debt-campaign/state.json').read_bytes();self.b.states['integrator.service']='active';self.assertRaises(ValueError,self.prepare);self.assertEqual((self.root/'debt-campaign/state.json').read_bytes(),before)
 def test_failed_retirement_refuses(self):self.b.save('integration/finish-exit.json',{'rc':1});self.assertRaises(ValueError,self.prepare)
 def test_foreign_authority_refuses_and_retains_it(self):
  before=(self.root/'debt-campaign/state.json').read_bytes();self.b.save('shared/corrected-final-authority.json',{'foreign':True});self.assertRaises(ValueError,self.prepare);self.assertEqual(H.R.read(self.root/'shared/corrected-final-authority.json'),{'foreign':True});self.assertEqual((self.root/'debt-campaign/state.json').read_bytes(),before)
 def test_omitted_native_identity_refuses_before_owner_transition(self):
  self.listing.side_effect=lambda root,tree,td,sha:((td/'list.json').write_text(json.dumps({'suites':[]})),(td/'specs.txt').write_text('x.spec.ts\n'));before=(self.root/'debt-campaign/state.json').read_bytes();self.assertRaises(ValueError,self.prepare);self.assertEqual((self.root/'debt-campaign/state.json').read_bytes(),before)
 def test_missing_native_exit_never_collects(self):
  spec,td=self.prepare();self.assertRaises((ValueError,OSError),H.collect,self.root,spec,td,state=self.b.state);self.assertNotEqual(H.R.queue(self.root)[spec['queue_id']]['status'],'done')

 def native(self):
  spec,td=self.prepare();step=self.unit.removeprefix('sample-job-final-').removesuffix('.service');(td/'jobs').mkdir();log=td/(step+'.log');log.write_text('actual synthetic native test fixture\nEXIT=0\n');job=dict(unit=self.unit,turn_dir=str(td),script=str(td/'native-job.sh'),log=str(log));(td/'jobs'/(step+'.json')).write_text(json.dumps(job));(td/'cleanup.json').write_text(json.dumps({'rc':0}));(td/'corrected-fresh-list.json').write_text((td/'list.json').read_text());Path(spec['out']).write_text(json.dumps(H.R.obj(self.root,self.b.newp['reports'][0]['report'])));Path(spec['out']+'.meta.json').write_text(json.dumps(H.R.obj(self.root,self.b.newp['reports'][0]['meta'])));(td/'gate-timings.jsonl').write_bytes(Path(self.b.newp['gate_receipts'][0]['artifact']['path']).read_bytes());self.b.save('shared/corrected-final-lease.json',{**{k:spec[k]for k in ['sha','tree','turn_dir','unit','lane','queue_id']},'spec':H.W.ref(td/'spec.json')});self.b.save('shared/final-browser-leases.json',dict(owner='final-gate',sha=spec['sha'],tree=spec['tree'],turn_dir=str(td),parent_unit=self.unit,lanes={'5':self.unit},recovery_jobs=[]));self.b.save('shared/lane-reservations.json',{'lanes':{'5':{'recovery_unit':self.unit,'item':'final-gate'},'4':{'owner':'audit'}}});return spec,td
 def test_actual_native_full_closes_only_new_row_and_preserves_audit4(self):
  spec,td=self.native()
  with patch('base_cache.fingerprint',return_value='test-exact-fingerprint'):result=H.collect(self.root,spec,td,state=self.b.state)
  self.assertEqual(result['status'],'complete');rows=H.R.queue(self.root);self.assertEqual(rows[spec['queue_id']]['status'],'done');old=rows['sample-final-'+self.b.old];self.assertNotEqual(old['status'],'done');self.assertTrue(H.R.retained_obligation_closed(self.root,old,state=self.b.state));self.assertEqual(H.R.read(self.root/'shared/lane-reservations.json')['lanes'],{'4':{'owner':'audit'}})
 def test_failed_native_positive_never_closes(self):
  spec,td=self.native();report=json.loads(Path(spec['out']).read_text());report[next(iter(report))]='failed';Path(spec['out']).write_text(json.dumps(report))
  with patch('base_cache.fingerprint',return_value='test-exact-fingerprint'):self.assertRaises(ValueError,H.collect,self.root,spec,td,state=self.b.state)
  self.assertNotEqual(H.R.queue(self.root)[spec['queue_id']]['status'],'done')
 def test_incomplete_native_never_closes(self):
  spec,td=self.native();p=Path(spec['out']+'.meta.json');meta=json.loads(p.read_text());meta['complete']=False;p.write_text(json.dumps(meta))
  with patch('base_cache.fingerprint',return_value='test-exact-fingerprint'):self.assertRaises(ValueError,H.collect,self.root,spec,td,state=self.b.state)
 def test_wrong_native_fingerprint_never_closes(self):
  spec,td=self.native()
  with patch('base_cache.fingerprint',return_value='different-current-fingerprint'):self.assertRaises(ValueError,H.collect,self.root,spec,td,state=self.b.state)

 def test_completed_native_authority_releases_protection_after_reservation_retired(self):
  spec,td=self.native()
  with patch('base_cache.fingerprint',return_value='test-exact-fingerprint'):H.collect(self.root,spec,td,state=self.b.state)
  with patch('base_cache.candidate_identity'):
   self.assertTrue(H.C.authorization(self.root,spec['sha'],spec['tree'],td,state=self.b.state))
