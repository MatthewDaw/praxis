import copy,fcntl,hashlib,json,os,subprocess,sys,tempfile,time,unittest
from pathlib import Path
import gate_order as G
class InfrastructureContinuation(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.r=Path(self.tmp.name);self.tree=self.r/'source';self.tree.mkdir();self.td=self.r/'turn';self.td.mkdir();self.runner=self.r/'runner.py';self.output=self.r/'executed';self.runner.write_text("from pathlib import Path\nimport sys\nPath(sys.argv[1]).write_text('executed')\n")
  self.git('init','-q');(self.tree/'code').write_text('fixed source');self.git('add','.');self.git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixed');self.sha=self.git('rev-parse','HEAD');self.key=G.tree_key(self.tree);self.cmd=[sys.executable,str(self.runner),str(self.output)]
  self.history=self.td/'gate-timings.jsonl';self.rows=[dict(name='compile',tier='typecheck',tree=self.key,rc=0,seconds=1),*[dict(name='unit',tier='unit',tree=self.key,rc=1,seconds=1)for _ in range(2)]];self.save_history();evidence=[]
  for n in ['request','setup-first','setup-second']:p=self.r/n;p.write_text('retained setup evidence');evidence.append(self.ref(p))
  self.grant=dict(schema=1,approved=True,approved_by='coordinator',purpose='setup-only-continuation',one_use=True,infrastructure_only=True,product_correction=False,id='one-grant',created=time.time()-1,expires=time.time()+300,name='unit',tier='unit',tree=str(self.tree),tree_key=self.key,source_sha=self.sha,turn_dir=str(self.td),cwd=G.command_cwd(self.cmd,self.tree),command=self.cmd,runner=self.ref(self.runner),retained_history=self.ref(self.history),evidence=evidence);self.path=self.r/'grant.json';self.seal()
 def git(self,*args):return subprocess.check_output(['git','-C',str(self.tree),*args],text=True,stderr=subprocess.DEVNULL).strip()
 def ref(self,p):return dict(path=str(p.resolve()),sha256=hashlib.sha256(p.read_bytes()).hexdigest())
 def save_history(self):self.history.write_text(''.join(json.dumps(r)+'\n'for r in self.rows))
 def seal(self):self.path.write_text(json.dumps(self.grant))
 def run_gate(self,**kwargs):return G.run('unit','unit',self.cmd,self.tree,td=self.td,infrastructure_continuation=self.path,**kwargs)
 def refused(self):self.assertEqual(self.run_gate(),G.REFUSED);self.assertFalse(self.output.exists());self.assertFalse(list(self.td.glob('gate-infrastructure-used-*.json')))
 def test_old_refusal_then_actual_normal_positive_retains_failures(self):
  before=self.history.read_bytes();self.assertEqual(G.run('unit','unit',self.cmd,self.tree,td=self.td),G.REFUSED);self.assertEqual(self.run_gate(),0);self.assertEqual(self.output.read_text(),'executed');self.assertTrue(self.history.read_bytes().startswith(before));latest=G.rows(self.td)[-1];self.assertEqual(latest['name'],'unit');self.assertEqual(latest['rc'],0);self.assertNotIn('override',latest);self.assertNotIn('skipped',latest);self.assertEqual(latest['infrastructure_continuation'],'one-grant');event=json.loads((self.td/'gate-infrastructure-admissions.jsonl').read_text());self.assertIs(event['gate_pass_inferred'],False);self.assertIs(event['product_correction'],False)
 def test_consumed_grant_cannot_execute_twice(self):
  self.assertEqual(self.run_gate(),0);self.output.unlink();self.assertEqual(self.run_gate(),G.REFUSED);self.assertFalse(self.output.exists())
 def test_false_approval_refuses(self):self.grant['approved']=False;self.seal();self.refused()
 def test_product_correction_refuses(self):self.grant['product_correction']=True;self.seal();self.refused()
 def test_expired_refuses(self):self.grant['expires']=time.time()-1;self.seal();self.refused()
 def test_unbounded_expiry_refuses(self):self.grant['expires']=time.time()+7200;self.seal();self.refused()
 def test_wrong_source_refuses(self):self.grant['source_sha']='0'*40;self.seal();self.refused()
 def test_dirty_source_refuses(self):(self.tree/'code').write_text('new product correction');self.refused()
 def test_wrong_turn_refuses(self):self.grant['turn_dir']=str(self.r);self.seal();self.refused()
 def test_wrong_gate_refuses(self):self.grant['name']='different';self.seal();self.refused()
 def test_wrong_cwd_refuses(self):self.grant['cwd']=str(self.r/'foreign');self.seal();self.refused()
 def test_command_drift_refuses(self):self.grant['command']=['true'];self.seal();self.refused()
 def test_runner_drift_refuses(self):self.runner.write_text('raise SystemExit(0)');self.refused()
 def test_runner_as_unused_argument_refuses(self):self.cmd[:]=['true',str(self.runner)];self.grant['command']=self.cmd;self.seal();self.refused()
 def test_history_drift_refuses(self):self.history.write_text(self.history.read_text()+'\n');self.refused()
 def test_evidence_drift_refuses(self):Path(self.grant['evidence'][0]['path']).write_text('changed');self.refused()
 def test_pending_job_refuses(self):(self.td/'gate-pending-unit.json').write_text('{}');self.refused()
 def test_busy_admission_refuses(self):
  with (self.td/'gate-admission.lock').open('a')as h:fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB);self.refused()
 def test_force_is_not_allowed(self):self.assertEqual(self.run_gate(force='operator'),G.REFUSED);self.assertFalse(self.output.exists())
 def test_more_than_two_retained_failures_refuses(self):self.rows.append(copy.deepcopy(self.rows[-1]));self.save_history();self.grant['retained_history']=self.ref(self.history);self.seal();self.refused()
 def test_other_failed_gate_refuses(self):self.rows.append(dict(name='other',tier='unit',tree=self.key,rc=1,seconds=1));self.save_history();self.grant['retained_history']=self.ref(self.history);self.seal();self.refused()
 def test_lower_tier_must_be_actual_positive(self):self.rows[0]['skipped']=True;self.save_history();self.grant['retained_history']=self.ref(self.history);self.seal();self.refused()
 def test_actual_failure_is_still_failure_and_no_further_correction(self):
  self.runner.write_text('raise SystemExit(7)');self.grant['runner']=self.ref(self.runner);self.seal();self.assertEqual(self.run_gate(),7);self.assertEqual(G.rows(self.td)[-1]['rc'],7);self.assertEqual(G.run('unit','unit',self.cmd,self.tree,td=self.td),G.REFUSED)
 def test_failed_spawn_never_records_begin_as_pass(self):
  self.cmd[0]=str(self.r/'missing/python3');self.grant['command']=self.cmd;self.seal()
  with self.assertRaises(FileNotFoundError):self.run_gate()
  self.assertNotEqual(G.rows(self.td)[-1]['rc'],0);self.assertFalse(self.output.exists())
 def test_cli_uses_same_normal_gate(self):
  with __import__('unittest.mock',fromlist=['patch']).patch.dict(os.environ,{'DEBT_TURN_DIR':str(self.td)}):self.assertEqual(G.main(['run','unit','--tier','unit','--tree',str(self.tree),'--infrastructure-continuation',str(self.path),'--',*self.cmd]),0)
if __name__=='__main__':unittest.main()
