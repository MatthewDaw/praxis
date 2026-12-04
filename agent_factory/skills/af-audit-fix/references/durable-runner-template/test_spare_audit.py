import json,tempfile,time,unittest
from pathlib import Path
import spare_audit as S,unit_content as U
class SpareFlag(unittest.TestCase):
 def test_bound_refuses_actual_eligible_configuration(self):
  with tempfile.TemporaryDirectory() as temp:
   p=Path(temp);code=p/'autorecheck.py';code.write_text('RECHECK_LANES=(5,7,2,3)\n');obs=p/'observation.json'
   body=dict(ts=time.time(),managed_campaign=True,configured_role='recheck',lane='6',work_left=98,actual_auditors=1,owner_state='inactive',stack_state='inactive',ports_free=True,reserved=False,floor_mb=7500,available_mb=8662,warming_reserve_mb=0)
   def examine(**changes):
    U.atomic(obs,dict(body,**changes));return S.blocked(dict(observation=U.artifact(obs),source=U.artifact(code)))
   self.assertEqual(examine()['lane'],'6')
   for change in [dict(available_mb=7499),dict(actual_auditors=4),dict(reserved=True),dict(owner_state='unknown'),dict(stack_state='active'),dict(ports_free=False),dict(work_left=0),dict(managed_campaign=False),dict(configured_role='audit'),dict(warming_reserve_mb=3000)]:self.assertIsNone(examine(**change))
   code.write_text('RECHECK_LANES=(5,7,2,3,6)\n');self.assertIsNone(examine())
 def test_unknown_or_mutated_source_fails_closed(self):
  with tempfile.TemporaryDirectory() as temp:
   p=Path(temp);code=p/'source';code.write_text('no literal declaration');obs=p/'obs';obs.write_text('{}');row=dict(observation=U.artifact(obs),source=U.artifact(code));self.assertIsNone(S.blocked(row));code.write_text('changed');self.assertIsNone(S.blocked(row))
class FixtureBinding(unittest.TestCase):
 def test_actual_error_and_declared_larger_slot(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);turn=root/'lanes/7/turns/one';turn.mkdir(parents=True);source=root/'before-tool';source.write_text('if(lane >= 1 && lane <= 5){}');cfg=root/'run.json';U.atomic(cfg,{'lanes':[dict(n=7,web=5296,pg=5546)]});a=turn/'assignment.json';U.atomic(a,dict(lane=7,build='a'*40));e=turn/'events.jsonl';e.write_text(json.dumps({'message':{'content':[dict(type='tool_result',is_error=True,content='lane number does not match this origin')]}})+'\n')
   def row():return dict(lane='7',sha='a'*40,observed_ts=time.time(),source=U.artifact(source),configuration=U.artifact(cfg),assignment=U.artifact(a),events=U.artifact(e))
   self.assertEqual(S.fixture_binding(row(),root)['hard_cap'],5)
   bad=row();bad['sha']='b'*40;self.assertIsNone(S.fixture_binding(bad,root))
   U.atomic(cfg,{'lanes':[dict(n=7,web=5296,pg=5546),dict(n=7,web=5296,pg=5546)]});self.assertIsNone(S.fixture_binding(row(),root));U.atomic(cfg,{'lanes':[dict(n=7,web=5296,pg=5546)]})
   e.write_text(json.dumps({'message':{'content':[dict(type='text',text='lane number does not match this origin')]}})+'\n');self.assertIsNone(S.fixture_binding(row(),root))
   e.write_text(json.dumps({'message':{'content':[dict(type='tool_result',is_error=True,content='lane number does not match this origin')]}})+'\n');source.write_text('configured lanes accepted');self.assertIsNone(S.fixture_binding(row(),root))
if __name__=='__main__':unittest.main()
