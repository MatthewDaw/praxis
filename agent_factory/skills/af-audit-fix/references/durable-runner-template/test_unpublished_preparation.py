import unittest,copy
from unpublished_preparation import validate
class Quarantine(unittest.TestCase):
 def setUp(self):
  self.c=dict(schema=1,enabled=True,owner_authorized=True,created=100,expires=1000,source='a'*40,round=14,max_workers=1,critical_lane=2);self.row=dict(build='a'*40,round=14,verdict='failed',run='aux');self.f=dict(tip='a'*40,round=14,unpublished_audit={'accepted':False},cases={'A':self.row},aux_runs=[dict(run='aux',registered=True,ids=['A'])]);self.p=dict(case_id='A',source='a'*40,verdict=self.row,canonical_lease_sha256='h',case={'result':dict(build='a'*40,status='failed',evidence=['actual'])})
 def call(self):return validate(self.c,self.f,self.p,'h',200)
 def test_exact_observed_failure(self):self.assertEqual(self.call(),'a'*40)
 def test_disabled_or_unbounded(self):
  for field,value in [('enabled',False),('owner_authorized',False),('expires',10000),('source','b'*40),('max_workers',7)]:
   old=self.c[field];self.c[field]=value
   with self.assertRaises(ValueError):self.call()
   self.c[field]=old
 def test_pass_or_missing_evidence_or_unregistered_refuses(self):
  self.p['case']['result']['status']='passed'
  with self.assertRaises(ValueError):self.call()
  self.p['case']['result']['status']='failed';self.p['case']['result']['evidence']=[]
  with self.assertRaises(ValueError):self.call()
 def test_canonical_lease_and_published_source_refuse(self):
  self.p['canonical_lease_sha256']='changed'
  with self.assertRaises(ValueError):self.call()
  self.p['canonical_lease_sha256']='h';self.f['unpublished_audit']['accepted']=True
  with self.assertRaises(ValueError):self.call()
 def test_no_attempt_or_verdict_mutations(self):
  before=copy.deepcopy((self.c,self.f,self.p));self.call();self.assertEqual(before,(self.c,self.f,self.p))
class BindIsolation(unittest.TestCase):
 def fixture(self):
  import tempfile,json,time,types,hashlib
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=__import__('pathlib').Path(self.temp.name);(root/'shared').mkdir();ready=root/'shared/ready.json';ready.write_text(json.dumps(dict(ready=True,source='a'*40,lane='2',cold_reservation_released=True,checked_at=time.time())))
  control=dict(expires=time.time()+300,max_workers=1,critical_lane=2,critical_ready_receipt=dict(path='shared/ready.json',sha256=hashlib.sha256(ready.read_bytes()).hexdigest()))
  packet=dict(case_packet={'id':'A'},canonical_lease=dict(attempts=2,state='landed',auto_handson_active=True,owner_hands_on=True))
  ctx=dict(root=root,namespace=root/'quarantine',tree=root/'tree',sha='a'*40,branch='audit-preparation/a',control=control,packet=packet)
  def read(p,d):return json.loads(p.read_text())if p.exists()else d
  def write(p,v):p.write_text(json.dumps(v))
  al=types.SimpleNamespace(SH=root/'shared',HANDOFF=root/'canonical-handoff',LEASE=root/'canonical-leases',CAND=root/'canonical-candidates')
  rq=types.SimpleNamespace(AL=al,WP=types.SimpleNamespace(model_budget=lambda l,t:480),rj=read,wj=write,MEM_FLOOR_MB=4500,TURN_RESERVE_MB=1500,warming_recheck_reserve_mb=lambda b:0,running_workers=lambda:[],mem_avail_mb=lambda:9000)
  rq.worker=lambda case:read(rq.LEASE/(case+'.json'),{})
  return rq,ctx
 def run_bind(self,rq,ctx):
  from unittest.mock import patch
  from unpublished_preparation import bind_worker
  with patch('subprocess.check_output',side_effect=['a'*40+'\n','audit-preparation/a\n','a'*40+'\n']):return bind_worker(rq,'A',ctx)
 def test_capped_attempt_is_preserved_and_hands_on_disabled(self):
  rq,ctx=self.fixture();before=copy.deepcopy(ctx['packet']);result=self.run_bind(rq,ctx);self.assertEqual(result['attempts'],2);self.assertFalse(result['owner_hands_on']);self.assertFalse(result['auto_handson_active']);self.assertEqual(ctx['packet'],before);self.assertFalse((ctx['root']/'canonical-leases').exists());self.assertEqual(rq.AL.WORK,ctx['tree'])
  for hook in ('finish','pipeline','use_stack','kick_gate_steps'):
   with self.assertRaises(RuntimeError):getattr(rq,hook)()
 def test_memory_and_worker_cap_refuse_before_namespace_mutation(self):
  for field,fn in [('mem_avail_mb',lambda:5500),('running_workers',lambda:['live'])]:
   rq,ctx=self.fixture();setattr(rq,field,fn)
   with self.assertRaises(ValueError):self.run_bind(rq,ctx)
   self.assertFalse(ctx['namespace'].exists())
 def test_unknown_readiness_or_short_deadline_refuses(self):
  import time
  rq,ctx=self.fixture();ctx['control']['expires']=time.time()+60
  with self.assertRaises(ValueError):self.run_bind(rq,ctx)
 def test_stale_ready_proof_or_current_target_drift_refuses(self):
  import json,hashlib,time
  from unittest.mock import patch
  from unpublished_preparation import bind_worker
  rq,ctx=self.fixture();p=ctx['root']/'shared/ready.json';proof=json.loads(p.read_text());proof['checked_at']=time.time()-31;p.write_text(json.dumps(proof));ctx['control']['critical_ready_receipt']['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
  with self.assertRaises(ValueError):self.run_bind(rq,ctx)
  rq,ctx=self.fixture()
  with patch('subprocess.check_output',side_effect=['a'*40+'\n','audit-preparation/a\n','b'*40+'\n']):
   with self.assertRaises(ValueError):bind_worker(rq,'A',ctx)
  self.assertFalse(ctx['namespace'].exists())
if __name__=='__main__':unittest.main()
