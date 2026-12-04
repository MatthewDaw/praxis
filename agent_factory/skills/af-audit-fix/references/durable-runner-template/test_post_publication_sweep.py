import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import post_publication_sweep as P
class Admission(unittest.TestCase):
 def fixture(self,root):
  old='a'*40;new='b'*40;tip='c'*40;ids=['A','B'];boundary='boundary-1'
  authority=dict(schema=1,enabled=True,owner_authorized=True,old_sha=old,boundary_id=boundary,required_ids=ids)
  event=dict(id=boundary,sha=old,run='old-run',round=13,complete=False,fresh_gate_pass=False,unchecked_ids=ids,census=dict(models_inactive=True,claims_released=True,controllers_inactive=True,canonical_locks_free=True,pending_submissions=False))
  partial=root/'partial.json';partial.write_text(json.dumps(event));authority['partial_slice']={'path':str(partial)}
  fr=dict(mode='rounds',phase='fix',tip=old,run='old-run',round=13,publication_boundary_proof=authority['partial_slice'],windows={},publication_slices=[event],publication_deferred={i:dict(required=True,source_sha=old,boundary_id=boundary) for i in ids})
  path=root/'transition.json';path.write_text('{}');transition=dict(old_sha=old,aggregate_sha=new);calls=[]
  def git(r,*args):
   calls.append(args)
   if args[0]=='rev-parse':return tip
   if args==('merge-base','--is-ancestor',new,tip):return ''
   raise ValueError('not ancestor')
  repair=SimpleNamespace(queue=lambda r:{'final-'+old:{'repair_transition':{'path':str(path)}}},configuration=lambda r:dict(queue_prefix='final-',target_branch='landing'),artifact=lambda r,ref:(Path(ref['path']),Path(ref['path']).read_bytes()),validate=lambda r,p:(transition,),git=git)
  return authority,fr,repair,transition,calls
 def test_published_required_partial_admits_scheduling_only(self):
  with tempfile.TemporaryDirectory() as d:
   a,f,r,t,c=self.fixture(Path(d));before=copy.deepcopy(f);proof=P.admit(d,f,a,r)
   self.assertEqual(proof['required_ids'],['A','B']);self.assertTrue(proof['scheduling_only']);self.assertEqual(before,f);self.assertIn(('merge-base','--is-ancestor','b'*40,'c'*40),c)
 def test_scope_refuses_every_removed_boundary_proof(self):
  with tempfile.TemporaryDirectory() as d:
   a,f,r,t,c=self.fixture(Path(d))
   mutations=[lambda x:x.update(phase='sweep'),lambda x:x.update(tip='d'*40),lambda x:x.update(run='other'),lambda x:x.update(round=14),lambda x:x.update(windows={'7':['A']}),lambda x:x['publication_slices'][0].update(complete=True),lambda x:x['publication_slices'][0].update(unchecked_ids=['A']),lambda x:x['publication_deferred']['A'].update(required=False),lambda x:x['publication_slices'][0]['census'].update(models_inactive=False),lambda x:x['publication_slices'][0]['census'].update(pending_submissions=True)]
   for change in mutations:
    altered=copy.deepcopy(f);change(altered)
    with self.assertRaises(ValueError):P.admit(d,altered,a,r)
   for key in ['enabled','owner_authorized']:
    bad=dict(a,**{key:False})
    with self.assertRaises(ValueError):P.admit(d,f,bad,r)
 def test_gates_seals_and_ancestry_remain_authoritative(self):
  with tempfile.TemporaryDirectory() as d:
   a,f,r,t,c=self.fixture(Path(d));r.validate=lambda *_:(_ for _ in ()).throw(ValueError('missing fourth gate'))
   with self.assertRaisesRegex(ValueError,'fourth gate'):P.admit(d,f,a,r)
   a,f,r,t,c=self.fixture(Path(d));t['old_sha']='d'*40
   with self.assertRaisesRegex(ValueError,'failed source'):P.admit(d,f,a,r)
   a,f,r,t,c=self.fixture(Path(d));r.git=lambda *_:'a'*40
   with self.assertRaisesRegex(ValueError,'not published'):P.admit(d,f,a,r)
   a,f,r,t,c=self.fixture(Path(d));prior=r.git
   def refuse(root,*args):
    if args[0]=='merge-base':raise ValueError('not ancestor')
    return prior(root,*args)
   r.git=refuse
   with self.assertRaisesRegex(ValueError,'ancestor'):P.admit(d,f,a,r)
if __name__=='__main__':unittest.main()
