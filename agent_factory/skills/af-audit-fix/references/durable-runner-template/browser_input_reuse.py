#!/usr/bin/env python3
"""Owner-authorized identical browser inputs; source-reused evidence is never a second execution."""
import argparse,json,re,posixpath,subprocess
from pathlib import Path
import unit_content as U,base_cache as B,final_browser as F

def require(ok,why):
 if not ok:raise ValueError(why)
def prove(repo,authority_path,packet_path,out):
 authority=U.read(authority_path);packet=U.read(packet_path);old=authority['initial_final_sha'];mid=authority.get('reviewed_unit_sha',authority.get('reviewed_d634'));new=authority['reviewed_docs_tip']
 require(packet['base_sha']==mid and packet['candidate_sha']==new and packet['runtime_config_tests_unchanged'] is True,'reviewed packet/authority source differs')
 B.candidate_identity(repo,new);before=U.tracked(repo,old);middle=U.tracked(repo,mid);after=U.tracked(repo,new)
 tests={p for p in set(before)|set(middle) if before.get(p)!=middle.get(p)};docs=set(packet['allowed_files'])
 require(tests and all(re.search(r'\.(?:test|spec)\.[cm]?[jt]sx?$',p) and '/e2e/' not in p and '/scripts/' not in p and p in before and p in middle for p in tests),'initial final difference includes unknown browser/runtime input')
 require({p for p in set(middle)|set(after) if middle.get(p)!=after.get(p)}==docs and all(p.endswith('.md') for p in docs),'final packet not exactly reviewed proof Markdown')
 for p in docs:require(U.digest(subprocess.check_output(['git','-C',str(repo),'show',new+':'+p]))==packet['source_hashes'][p],'proof Markdown byte hash differs')
 excluded=tests|docs;inputs={p:v for p,v in before.items() if p not in excluded}
 require(inputs=={p:v for p,v in after.items() if p not in excluded},'tracked browser/runtime/spec/config/lock/fixture inputs differ')
 # Literal imports in all unchanged JS/TS must not resolve to excluded unit tests.
 import_re=re.compile(r'''(?:from\s*|import\s*\(\s*|require\s*\(\s*|import\s*)["']([^"']+)["']''')
 unit_stems={Path(p).stem for p in tests}
 matches=subprocess.run(['git','-C',str(repo),'grep','-l','-z','-E','|'.join(re.escape(x) for x in unit_stems),new,'--','*.ts','*.tsx','*.js','*.jsx','*.mjs','*.cjs'],capture_output=True)
 require(matches.returncode in (0,1),'import dependency census unavailable')
 names=[p.decode().split(':',1)[1] for p in matches.stdout.split(b'\0') if p]
 for name in names:
  if name not in inputs:continue
  if not re.search(r'\.[cm]?[jt]sx?$',name):continue
  text=subprocess.check_output(['git','-C',str(repo),'show',new+':'+name]).decode(errors='replace')
  for spec in import_re.findall(text):
   resolved=posixpath.normpath(posixpath.join(posixpath.dirname(name),spec))
   require(not any(p==resolved or p.startswith(resolved+'.') or spec.endswith('/'+Path(p).name) for p in tests),'browser/runtime imports excluded unit test '+name)
   require(not any(stem in spec for stem in unit_stems),'uncertain excluded unit-test import '+name)
 proof=dict(schema=1,source='input-equivalent',initial_sha=old,executed_sha=new,excluded_unit_tests=sorted(tests),reviewed_proof_docs=sorted(docs),tracked_input_count=len(inputs),tracked_input_digest=U.digest(json.dumps(inputs,sort_keys=True).encode()),authority=U.artifact(authority_path),packet=U.artifact(packet_path),fresh_execution=False,report_pending=True,note='One current-source browser census characterizes identical initial browser inputs; never a second live execution. Full identities and authored positives remain mandatory.')
 U.atomic(out,proof);return proof

def reuse(repo,proof_path,report_path,list_path,positive_path,out):
 p=U.read(proof_path);U.checked_artifact(p['authority']);U.checked_artifact(p['packet']);B.candidate_identity(repo,p['executed_sha'])
 # Re-prove unchanged sources/authority before reading the actual completed union.
 import tempfile
 with tempfile.TemporaryDirectory() as temp:require(prove(repo,p['authority']['path'],p['packet']['path'],Path(temp)/'proof.json')==p,'input equivalence proof changed')
 expected=F.census(U.read(list_path));report=U.read(report_path);meta=U.read(str(report_path)+'.meta.json');positive=U.read(positive_path)
 require(meta.get('sha')==p['executed_sha'] and meta.get('complete') is True,'actual full current-source union absent')
 plan_path=Path(meta['plan']);plan=U.read(plan_path);td=Path(plan['turn_dir']).resolve()
 require(plan.get('sha')==p['executed_sha'] and Path(plan['tree']).resolve()==Path(repo).resolve() and plan.get('expected_cases')==len(expected),'native supervised full union plan differs')
 child_reports=[];jobs=[U.read(j) for j in (td/'jobs').glob('*.json')]
 for lane,unit in plan['lanes'].items():
  registrations=[j for j in jobs if j.get('unit')==unit and Path(j.get('turn_dir','')).resolve()==td]
  require(len(registrations)==1 and Path(registrations[0]['log']).read_text().rstrip().endswith('EXIT=0'),'native shard supervised EXIT0 absent')
  child=plan_path.parent/('lane'+lane+'-results.json');cm=U.read(str(child)+'.meta.json')
  require(cm.get('sha')==p['executed_sha'] and cm.get('fingerprint')==B.fingerprint('playwright',repo),'native shard source/fingerprint differs')
  child_reports.append((U.read(child),cm))
 require(F.union(expected,child_reports)==report,'actual report does not match native disjoint complete child union')
 require(isinstance(positive,list) and positive and len(set(positive))==len(positive),'source-attributed positive identity list required')
 mandatory={k for k,v in expected.items() if v=='passed' and ('/flows/' in k.split('::')[0] or k.startswith('flows/'))}
 require(mandatory<=set(positive),'mandatory flow positives omitted from source-attributed selection')
 require(set(report)==set(expected) and all(v in ('passed','failed','skipped','timedOut','interrupted') for v in report.values()),'full census missing/unknown identities/status')
 require(all(report[k] not in ('skipped',) for k,v in expected.items() if v=='passed'),'positive collection identity skipped')
 require(all(k in expected and expected[k]=='passed' and report[k]=='passed' for k in positive),'authored positive missing/skipped/failed')
 r=dict(report);U.atomic(out,r);U.atomic(str(out)+'.meta.json',dict(complete=True,source='content-reused',sha=p['initial_sha'],executed_sha=p['executed_sha'],fresh_execution=False,input_proof=U.artifact(proof_path),actual_report=U.artifact(report_path),actual_metadata=U.artifact(str(report_path)+'.meta.json'),census=U.artifact(list_path),authored_positive_ids=U.artifact(positive_path),actual_failures={k:v for k,v in report.items() if v not in ('passed','skipped')},note='Actual execution on identical current runtime inputs; no second baseline execution or live paired replay.'))
 return r

def main():
 ap=argparse.ArgumentParser();sub=ap.add_subparsers(dest='action',required=True)
 p=sub.add_parser('prove')
 for k in ('repo','authority','packet','out'):p.add_argument('--'+k,required=True)
 p=sub.add_parser('reuse')
 for k in ('repo','proof','report','list','positive-ids','out'):p.add_argument('--'+k,required=True)
 a=ap.parse_args()
 try:
  if a.action=='prove':prove(a.repo,a.authority,a.packet,a.out)
  else:reuse(a.repo,a.proof,a.report,a.list,a.positive_ids,a.out)
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:print('browser-input-reuse: HOLD',e);return 2
 print('browser-input-reuse: validated explicit input reuse; never a second live execution');return 0
if __name__=='__main__':raise SystemExit(main())
