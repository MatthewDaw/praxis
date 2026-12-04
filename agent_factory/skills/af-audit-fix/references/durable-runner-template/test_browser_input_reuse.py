import json,subprocess,tempfile
from pathlib import Path
import browser_input_reuse as R
from unittest.mock import patch

def refuses(fn):
 try:fn()
 except (OSError,ValueError,KeyError,TypeError):return
 raise AssertionError('unsafe browser reuse accepted')
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);repo=root/'repo';repo.mkdir()
 def git(*a):return subprocess.check_output(['git','-C',str(repo),*a],text=True).strip()
 def put(p,d):p.write_text(json.dumps(d));return p
 git('init','-q');git('config','user.name','Proof');git('config','user.email','proof@local')
 for n,text in [('code.ts','export const x=1'),('unit.test.ts','old test'),('proof.md','old proof'),('browser.spec.ts','positive browser')]: (repo/n).write_text(text)
 git('add','.');git('commit','-qm','initial');old=git('rev-parse','HEAD');(repo/'unit.test.ts').write_text('stronger unit');git('commit','-qam','unit');mid=git('rev-parse','HEAD');(repo/'proof.md').write_text('new metadata');git('commit','-qam','docs');new=git('rev-parse','HEAD')
 authority=put(root/'authority.json',dict(initial_final_sha=old,reviewed_d634=mid,reviewed_docs_tip=new));packet=put(root/'packet.json',dict(base_sha=mid,candidate_sha=new,runtime_config_tests_unchanged=True,allowed_files=['proof.md'],source_hashes={'proof.md':R.U.digest((repo/'proof.md').read_bytes())}));proof=root/'proof.json'
 p=R.prove(repo,authority,packet,proof);assert p['tracked_input_count']==2 and p['fresh_execution'] is False and p['excluded_unit_tests']==['unit.test.ts']
 raw={'suites':[{'title':'public/a.spec.ts','specs':[{'file':'public/a.spec.ts','title':'positive','tests':[{'expectedStatus':'passed','projectName':''}]},{'file':'public/a.spec.ts','title':'conditional','tests':[{'expectedStatus':'skipped','projectName':''}]}]}]};raw['suites'].append({'title':'area/flows/f.spec.ts','specs':[{'file':'area/flows/f.spec.ts','title':'mandatory flow','tests':[{'expectedStatus':'passed','projectName':''}]}]});lp=put(root/'list.json',raw);expected=R.F.census(raw);positive=[k for k,v in expected.items() if v=='passed'];pp=put(root/'positives.json',positive);report=put(root/'report.json',{k:v for k,v in expected.items()});turn=root/'turn';(turn/'jobs').mkdir(parents=True);native=root/'native';native.mkdir();log=root/'child.log';log.write_text('EXIT=0\n');put(turn/'jobs/child.json',dict(unit='browser-child.service',turn_dir=str(turn),log=str(log)));plan=put(native/'plan.json',dict(sha=new,tree=str(repo),turn_dir=str(turn),expected_cases=len(expected),lanes={'4':'browser-child.service'}));put(native/'lane4-results.json',dict(expected));put(native/'lane4-results.json.meta.json',dict(complete=True,sha=new,fingerprint=R.B.fingerprint('playwright',repo)));mp=put(Path(str(report)+'.meta.json'),dict(complete=True,sha=new,plan=str(plan)));out=root/'reused.json'
 result=R.reuse(repo,proof,report,lp,pp,out);meta=R.U.read(str(out)+'.meta.json');assert set(result)==set(expected) and meta['source']=='content-reused' and meta['sha']==old and meta['executed_sha']==new and meta['fresh_execution'] is False
 for mode in ('failed-positive','skipped-positive','missing','unknown','foreign-source','pending','false-positive','omitted-flow'):
  data=dict(expected);m=dict(complete=True,sha=new,plan=str(plan));positives=positive
  if mode=='failed-positive':data[positive[0]]='failed'
  if mode=='skipped-positive':data[positive[0]]='skipped'
  if mode=='missing':data.pop(positive[0])
  if mode=='unknown':data[positive[0]]='error'
  if mode=='foreign-source':m['sha']='f'*40
  if mode=='pending':m['complete']=False
  if mode=='omitted-flow':positives=[k for k in positive if '/flows/' not in k]
  if mode=='false-positive':positives=[k for k,v in expected.items() if v=='skipped']
  put(report,data);put(mp,m);put(pp,positives);refuses(lambda:R.reuse(repo,proof,report,lp,pp,out))
 (repo/'code.ts').write_text('import x from "./unit.test"');git('commit','-qam','runtime import changed');bad=git('rev-parse','HEAD');a=R.U.read(authority);a['reviewed_docs_tip']=bad;put(authority,a);refuses(lambda:R.prove(repo,authority,packet,root/'bad.json'))
print('browser_input_reuse: PASS whole tracked input equality/import boundary, exact source/provenance/census and failed/skipped/missing/unknown positives refuse')
