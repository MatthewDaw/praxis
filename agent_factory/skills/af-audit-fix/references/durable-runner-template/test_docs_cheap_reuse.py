import argparse,importlib.util,json,os,subprocess,tempfile
from pathlib import Path
from unittest.mock import patch
import docs_cheap_reuse as D,final_browser as F

def refuses(fn):
 try:fn()
 except (ValueError,KeyError,TypeError):return
 raise AssertionError('unsafe reuse accepted')
with tempfile.TemporaryDirectory() as t:
 r=Path(t);repo=r/'repo';repo.mkdir();td=r/'turn';(td/'jobs').mkdir(parents=True);oldtd=r/'old';oldtd.mkdir()
 def git(*args):return subprocess.check_output(['git','-C',str(repo),*args],text=True).strip()
 git('init','-q');git('config','user.name','proof');git('config','user.email','proof@local');(repo/'x.md').write_text('old');(repo/'code.ts').write_text('production');git('add','.');git('commit','-qm','old');old=git('rev-parse','HEAD');(repo/'x.md').write_text('new metadata');git('commit','-qam','new');new=git('rev-parse','HEAD')
 assert D.validate(repo,old,new,['x.md'])==['x.md']
 for paths in ([],['code.ts'],['x.md','x.md'],['../x.md']):refuses(lambda:D.validate(repo,old,new,paths))
 (repo/'code.ts').write_text('changed');git('commit','-qam','runtime');bad=git('rev-parse','HEAD');refuses(lambda:D.validate(repo,old,bad,['x.md']));git('reset','--hard',new)
 packet=dict(schema=1,kind='contract-proof-docs-only',base_sha=old,candidate_sha=new,allowed_files=['x.md'],runtime_config_tests_unchanged=True,source_hashes={'x.md':D.U.digest((repo/'x.md').read_bytes())})
 def put(p,x):p.write_text(json.dumps(x));return p
 pp=put(r/'packet.json',packet);script=r/'script';script.write_text('actual normal formal command');log=r/'log';log.write_text('running');job=put(td/'jobs/j.json',dict(unit='proof-job.service',turn_dir=str(td),script=str(script),log=str(log)))
 pending=put(td/'gate-pending-proof.json',dict(tier='typecheck',tree=git('rev-parse','HEAD^{tree}')));key=git('rev-parse',old+'^{tree}');rows=[dict(name=k,tier=k,tree=key,rc=0,seconds=12) for k in ('typecheck','unit')];(oldtd/'gate-timings.jsonl').write_text('\n'.join(json.dumps(x) for x in rows)+'\n')
 report=put(r/'unit.json',{'test':'passed'});meta=dict(complete=True,source='content-reused',sha=old,specs=1006,reused_files=1001,executed_files=5,results_sha256=D.U.digest(report.read_bytes()),original_manifest={'x':1},corrected_manifest={'x':2},environment_authority='retained fixed semantic inputs; ambient unknown');put(Path(str(report)+'.meta.json'),meta)
 a=argparse.Namespace(repo=repo,old_sha=old,sha=new,packet=pp,job=job,gate=pending,prior_td=oldtd,unit_report=report,out=td/'proof.json')
 # Old source receipts alone cannot admit the new source.
 refuses(lambda:F.check_cheap(repo,oldtd))
 orig=Path.read_text
 def text(p,*a,**kw):return '0::/proof-job.service\n' if str(p)=='/proc/self/cgroup' else orig(p,*a,**kw)
 with patch.dict(os.environ,DEBT_TURN_DIR=str(td)),patch.object(Path,'read_text',text),patch.object(D.U,'checked_artifact',return_value=r/'manifest'),patch.object(D.U,'validate_manifest'):
  proof=D.execute(a);assert proof['fresh_execution'] is False and proof['source']=='input-reused' and proof['static_fresh_required'] is True
  refuses(lambda:F.check_cheap(repo,td))  # fresh static is still mandatory
  pending.unlink();D.G._append(dict(name='fresh-static',tier='debt',tree=git('rev-parse','HEAD^{tree}'),rc=0,seconds=5),td);F.check_cheap(repo,td);put(pending,dict(tier='typecheck',tree=git('rev-parse','HEAD^{tree}')))
  newrows=[x for x in D.G.rows(td) if x.get('source')=='input-reused'];assert len(newrows)==2 and all(x['tree']==git('rev-parse','HEAD^{tree}') and x['source']=='input-reused' and x['original_sha']==old for x in newrows)
  packet['candidate_sha']='f'*40;put(pp,packet);refuses(lambda:D.execute(a));packet['candidate_sha']=new;put(pp,packet)
  meta['complete']=False;put(Path(str(report)+'.meta.json'),meta);refuses(lambda:D.execute(a));meta['complete']=True;put(Path(str(report)+'.meta.json'),meta)
  rows[1]['rc']=1;(oldtd/'gate-timings.jsonl').write_text('\n'.join(json.dumps(x) for x in rows)+'\n');refuses(lambda:D.execute(a))
 with patch.dict(os.environ,DEBT_TURN_DIR=str(td)):
  refuses(lambda:D.execute(a))
print('docs_cheap_reuse: PASS exact Markdown diff/full input identity, actual transaction rows/provenance, source/runtime/partial/unitfail/unregistered negatives')
