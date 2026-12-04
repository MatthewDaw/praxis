#!/usr/bin/env python3
"""Explicit input reuse for owner-reviewed proof Markdown only; never a fresh suite execution."""
import argparse,hashlib,json,os,subprocess,time
from pathlib import Path
import gate_order as G,unit_content as U

def require(ok,why):
 if not ok:raise ValueError(why)
def read(p):return json.loads(Path(p).read_text())
def git(repo,*a):return subprocess.check_output(['git','-C',str(repo),*a],text=True).strip()
def validate(repo,old,new,allowed):
 require(git(repo,'rev-parse','HEAD')==new and not git(repo,'status','--porcelain','--untracked-files=no'),'new exact clean HEAD required')
 require(len(old)==len(new)==40 and old!=new,'distinct full source identities required')
 require(isinstance(allowed,list) and allowed and len(allowed)==len(set(allowed)),'explicit distinct reviewed Markdown paths required')
 require(all(isinstance(p,str) and p.endswith('.md') and not Path(p).is_absolute() and '..' not in Path(p).parts for p in allowed),'only safe explicit Markdown paths allowed')
 actual=git(repo,'diff','--name-only',old,new).splitlines();require(set(actual)==set(allowed),'committed diff must exactly equal owner reviewed Markdown packet')
 before=U.tracked(repo,old);after=U.tracked(repo,new)
 require({p:v for p,v in before.items() if p not in allowed}=={p:v for p,v in after.items() if p not in allowed},'production/tests/config/lock/inventory inputs changed')
 return actual

def execute(a):
 repo=Path(a.repo).resolve();packet=read(a.packet);allowed=packet['allowed_files'];require(packet['base_sha']==a.old_sha and packet['candidate_sha']==a.sha,'reviewed packet source differs')
 hashes=packet.get('source_hashes')
 require(isinstance(hashes,dict) and set(hashes)==set(allowed),'packet Markdown hashes missing')
 for name in allowed:require(U.digest(subprocess.check_output(['git','-C',str(repo),'show',a.sha+':'+name]))==hashes[name],'reviewed Markdown byte identity differs')
 require(packet.get('schema')==1 and packet.get('kind')=='contract-proof-docs-only' and packet.get('runtime_config_tests_unchanged') is True,'explicit reviewed contract-proof metadata packet required');validate(repo,a.old_sha,a.sha,allowed)
 job=read(a.job);td=Path(os.environ['DEBT_TURN_DIR']).resolve();require(Path(a.job).resolve().is_relative_to(td/'jobs') and Path(job['turn_dir']).resolve()==td,'registered current turn job required')
 require(job.get('unit','').endswith('.service') and any(job['unit'] in line.split('/') for line in Path('/proc/self/cgroup').read_text().splitlines()),'must execute inside exact normal supervised job')
 require(Path(job['script']).is_file() and Path(job['log']).is_file(),'registered script/log required')
 pending=read(a.gate);require(pending['tier']=='typecheck' and pending['tree']==git(repo,'rev-parse','HEAD^{tree}'),'new source normal typecheck gate required')
 oldkey=git(repo,'rev-parse',a.old_sha+'^{tree}');prior=Path(a.prior_td);rows=G.latest_by_name(G.rows(prior),oldkey)
 good=[]
 for tier in ('typecheck','unit'):
  matches=[r for r in rows if r.get('tier')==tier and r.get('rc')==0 and not r.get('skipped') and not r.get('override')]
  require(matches,'prior actual successful '+tier+' receipt absent');good.append(matches[-1])
 meta=read(str(a.unit_report)+'.meta.json');require(meta.get('complete') is True and meta.get('source')=='content-reused' and meta.get('sha')==a.old_sha,'validated prior full unit composition required')
 # Revalidate both sealed manifests and all their original report/job/source/harness artifacts.
 for name in ('original_manifest','corrected_manifest'):
  path=U.checked_artifact(meta[name]);U.validate_manifest(path,repo,allow_nonpositive=True)
 require(meta.get('specs',0)>0 and meta.get('reused_files',0)+meta.get('executed_files',0)==meta['specs'],'full per-file unit census absent')
 report=read(a.unit_report);require(isinstance(report,dict) and report,'unit result map empty')
 require(U.digest(Path(a.unit_report).read_bytes())==meta.get('results_sha256'),'composed full unit report byte identity changed')
 artifact_paths=[a.packet,a.job,a.gate,prior/'gate-timings.jsonl',a.unit_report,str(a.unit_report)+'.meta.json']
 proof=dict(schema=1,source='input-reused',fresh_execution=False,old_sha=a.old_sha,sha=a.sha,allowed_paths=allowed,unchanged='all tracked production, tests, config, lockfiles and test inventory',prior_rows=good,artifacts=[U.artifact(p) for p in artifact_paths],environment_authority=meta.get('environment_authority'),unit=job['unit'],created_ts=time.time(),static_fresh_required=True)
 U.atomic(a.out,proof)
 for row in good:
  G._append(dict(name='docs-input-reuse-'+row['tier'],tier=row['tier'],tree=pending['tree'],start=time.time(),ts=time.time(),seconds=0,rc=0,source='input-reused',fresh_execution=False,original_sha=a.old_sha,original_receipt=row,proof=U.artifact(a.out)),td)
 return proof

def main():
 p=argparse.ArgumentParser(description=__doc__)
 for k in ('repo','old-sha','sha','packet','prior-td','unit-report','job','gate','out'):p.add_argument('--'+k,required=True)
 a=p.parse_args()
 try:execute(a)
 except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:print('docs-cheap-reuse: HOLD',e);return 2
 print('docs-cheap-reuse: INPUT-REUSED; fresh exact-source static still required');return 0
if __name__=='__main__':raise SystemExit(main())
