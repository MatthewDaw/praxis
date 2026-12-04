"""Sealed failed-final handoff; admits repair publication, never a failed-final pass.
No writes. Call publication_ready under existing source/publication locks. Queue
links must be durably installed before CAS; completion revalidates the new final.
"""
from pathlib import Path
import hashlib,json,re,subprocess,sys

def read(p): return json.loads(Path(p).read_text())
def need(ok, why):
 if not ok: raise ValueError(why)
def artifact(root, ref):
 p=Path(ref['path']);p=p if p.is_absolute() else Path(root)/p;p=p.resolve()
 need(p.is_relative_to(Path(root).resolve()), 'artifact outside run root')
 raw=p.read_bytes();need(raw and hashlib.sha256(raw).hexdigest()==ref['sha256'],'artifact seal differs')
 return p,raw
def proof_artifact(root,ref):
 if ref.get('retained_original_failed_log') is True:
  p=Path(ref['path']).resolve();need(p.is_relative_to(Path(root).resolve()) and p.is_file(),'failed original log outside root/missing')
  raw=p.read_bytes();need(type(ref.get('bytes')) is int and ref['bytes']==len(raw) and hashlib.sha256(raw).hexdigest()==ref['sha256'],'retained failed original log seal differs');return p,raw
 return artifact(root,ref)
def obj(root, ref): return json.loads(artifact(root,ref)[1])
def configuration(root):
 c=read(Path(root)/'shared/final-repair-config.json')
 need(c.get('schema')==1,'repair configuration schema differs')
 for k in ['repo_dir','campaign_dir']:
  v=c.get(k,'');need(v and not Path(v).is_absolute() and '..' not in Path(v).parts,'invalid configured relative path')
 need(all(re.fullmatch('[a-z0-9-]+',c.get(k,'')) for k in ['job_prefix','queue_prefix']),'invalid configured owner/queue prefix')
 need(re.fullmatch('[A-Za-z0-9_./-]+',c.get('target_branch','')) and '..' not in c['target_branch'],'invalid target branch')
 return c

def git(root,*args):
 r=subprocess.run(['git','-C',str(Path(root)/configuration(root)['repo_dir']),*args],capture_output=True,text=True,timeout=30)
 need(r.returncode==0,'Git proof failed: '+str(args[:2]));return r.stdout.strip()
def modules(root):
 sys.path.insert(0,str(Path(root)/configuration(root)['campaign_dir']))
 import final_browser,gate_compare
 return final_browser,gate_compare

def queue(root):
 rows=[json.loads(x) for x in (Path(root)/'shared/consolidation-queue.jsonl').read_text().splitlines() if x.strip()]
 need(all(isinstance(x,dict) and isinstance(x.get('id'),str) for x in rows),'invalid queue rows')
 need(len(rows)==len({x['id'] for x in rows}),'duplicate queue IDs');return {x['id']:x for x in rows}
def owned_turn(root,turn):
 s=read(Path(root)/configuration(root)['campaign_dir']/'state.json')['items']['final-gate'];dirs={str(Path(t['dir']).resolve()) for t in s.get('turns',[])}
 if s.get('gate_wait',{}).get('dir'):dirs.add(str(Path(s['gate_wait']['dir']).resolve()))
 need(str(Path(turn).resolve()) in dirs,'unowned final evidence turn')
def idle(root,turn,parent,state):
 receipts=[read(p) for p in (Path(turn)/'jobs').glob('*.json')]
 need(receipts and any(x.get('unit')==parent for x in receipts),'registered final parent absent')
 for x in receipts:
  unit=x.get('unit','');need(re.fullmatch(re.escape(configuration(root)['job_prefix'])+r'[a-z0-9-]+\.service',unit),'foreign final unit')
  need(Path(x['turn_dir']).resolve()==Path(turn).resolve(),'job turn differs')
  need(state(unit)=='inactive','final job active or unknown: '+unit)
 # The final-only registry can include a registered shard not represented in jobs after interrupted startup.
 lease=Path(root)/'shared/final-browser-leases.json'
 if lease.exists():
  d=read(lease)
  if Path(d.get('turn_dir','')).resolve()==Path(turn).resolve():
   for u in [d.get('parent_unit'),*d.get('lanes',{}).values(),*[x.get('unit') for x in d.get('recovery_jobs',[])]]:need(u and state(u)=='inactive','final registry live or unknown')
def gates(root,refs,sha,turn,browser_pass):
 key=git(root,'rev-parse',sha+'^{tree}');tiers=set()
 for ref in refs:
  p,_=artifact(root,ref['artifact']);rows=[json.loads(x) for x in p.read_text().splitlines() if x.strip()]
  hits=[x for x in rows if x.get('tree')==key and x.get('name')==ref['name'] and x.get('tier')==ref['tier']]
  need(hits,'exact source gate absent');r=hits[-1]
  need(not any(r.get(x) for x in ['pending','skipped','override']),'nonactual gate receipt')
  want=(r.get('rc')==0) if ref['tier']!='browser' or browser_pass else isinstance(r.get('rc'),int) and r['rc']!=0
  need(want,'gate verdict differs');tiers.add(ref['tier'])
 need(tiers=={'typecheck','unit','debt','browser'},'all four formal tiers required')
 for p in Path(turn).glob('gate-pending-*.json'):need(read(p).get('tree')!=key,'exact source gate pending')
def superseded_census(root,proof,sha,state,live_lineage):
 """An explicit partial handoff retains unknown work; never a complete/PASS map."""
 F,G=modules(root);turn=Path(proof['turn_dir']);owned_turn(root,turn);idle(root,turn,proof['parent_unit'],state)
 manifest=obj(root,proof['partial_supersession']);marker=obj(root,proof['marker']);expected=F.census(obj(root,proof['list']))
 need(marker.get('browser_supersession')==proof['partial_supersession'],'partial marker/manifest lineage differs')
 need(all(manifest.get(k)==v for k,v in {'schema':1,'mode':'superseded-partial','sha':sha,'turn_dir':str(turn),'parent_unit':proof['parent_unit'],'complete':False,'required_final_pending':True,'fresh_gate_pass':False}.items()),'partial supersession identity/unfinished state differs')
 need(manifest.get('fresh_list')==proof['list'] and manifest.get('expected_ids')==sorted(expected),'full old native list/census differs')
 plan=obj(root,manifest['original_plan']);need(plan.get('sha')==sha and plan.get('turn_dir')==str(turn) and plan.get('parent_unit')==proof['parent_unit'] and plan.get('expected_cases')==len(expected),'original native plan differs')
 groups=plan['files'];files=[f for group in groups.values() for f in group];need(groups and len(files)==len(set(files)),'original native file assignments overlap')
 merged={};sentinel=False
 for lane,ref in manifest['reports'].items():
  report=G.load(artifact(root,ref['report'])[0]);meta=obj(root,ref['metadata'])
  need(meta.get('sha')==sha and meta.get('fingerprint')==proof['fingerprint'] and type(meta.get('complete')) is bool and meta.get('source') in ('live','mixed','cache'),'partial native metadata source/fingerprint differs')
  need(lane in groups,'partial collector outside original plan')
  for k,v in report.items():
   if k=='(report errors)':
    need(v=='error' and meta['complete'] is False,'unexpected native checkpoint sentinel');sentinel=True;continue
   need(k in expected and k not in merged and v in G.PASS|G.BAD|G.SKIP,'invalid/overlapping partial native identity')
   need(any(f.endswith('/'+k.split('::',1)[0]) or f==k.split('::',1)[0] for f in groups[lane]),'partial identity outside native lane assignment');merged[k]=v
  for key in ['report','metadata','log']:artifact(root,ref[key])
 observed=sorted(merged);unreported=sorted(set(expected)-set(merged));known_bad=sorted(k for k,v in merged.items() if v in G.BAD);positive_skips=sorted(k for k,v in merged.items() if expected[k]=='passed' and v in G.SKIP)
 need(manifest.get('observed_ids')==observed and manifest.get('unreported_ids')==unreported and manifest.get('known_bad')==known_bad and manifest.get('positive_skips')==positive_skips,'partial census omitted known or unreported obligations')
 need(unreported and (known_bad or positive_skips),'supersession must retain actual partial failed work')
 need(bool(manifest.get('pending_checkpoint_sentinel'))==sentinel,'native incomplete sentinel not retained distinctly')
 for ref in manifest['proof']:proof_artifact(root,ref)
 positive=sorted(set(known_bad)|set(positive_skips)|{k for k in unreported if expected[k]=='passed'})
 required_map={k:{'expected_status':expected[k],'native_status':merged.get(k,'unreported'),'reason':'unreported' if k in unreported else 'unexpected positive skip' if k in positive_skips else 'native failure'} for k in positive}
 need(manifest.get('positive_required_test_ids')==required_map,'partial replacement positive obligation map differs')
 if live_lineage:
  import final_supersession as S
  current=read(Path(root)/'shared/early-audit-overlap.json');need(current.get('browser_supersession')==proof['partial_supersession'],'current partial supersession lineage differs')
  actual=S.selected(root,current,configuration(root)) if hasattr(S,'selected') else S.inspect(root,current,configuration(root));actual=actual[0] if isinstance(actual,tuple) else actual
  need(all(manifest.get(k)==v for k,v in actual.items()),'actual native partial supersession proof changed')
 return expected,{**merged,**{k:'unreported' for k in unreported}}

def replacement_ids(expected,merged,G):
 return sorted(k for k,v in merged.items() if v in G.BAD or expected[k]=='passed' and (v in G.SKIP or v=='unreported'))

def exported_failures(old,new,failed,merged):
 result={'old_sha':old,'test_ids':failed}
 if new is not None:result['replacement_sha']=new
 unreported=sorted(k for k,v in merged.items() if v=='unreported')
 if unreported:result.update(unreported_ids=unreported,required_positive_ids=failed)
 return result

def census(root,proof,sha,state,allow_failed=False,live_lineage=False):
 if allow_failed and proof.get('partial_supersession'):return superseded_census(root,proof,sha,state,live_lineage)
 F,G=modules(root);turn=Path(proof['turn_dir']);owned_turn(root,turn);idle(root,turn,proof['parent_unit'],state)
 expected=F.census(obj(root,proof['list']));reports=[]
 need(isinstance(proof.get('fingerprint'),str) and proof['fingerprint'],'native fingerprint missing')
 for ref in proof['reports']:
  report=obj(root,ref['report']);meta=obj(root,ref['meta']);job=obj(root,ref['job'])
  need(meta.get('sha')==sha and meta.get('fingerprint')==proof['fingerprint'] and meta.get('complete') is True and meta.get('source') in ('live','mixed','cache'),'native complete exact-source/fingerprint report required')
  need(not meta.get('errors') and not meta.get('unreported_files'),'runner collection incomplete')
  need(job.get('unit')==ref['unit'] and Path(job.get('turn_dir','')).resolve()==turn.resolve(),'native collector job ownership differs')
  need(Path(job['log']).resolve()==artifact(root,ref['log'])[0] and Path(job['script']).resolve()==artifact(root,ref['script'])[0],'collector log/script binding differs')
  need(re.search(rb'(?:^|\n)EXIT=0\s*$',artifact(root,ref['log'])[1]),'selected native collector terminal EXIT=0 missing')
  need(any(read(p)==job for p in (turn/'jobs').glob('*.json')),'native collector registration differs')
  reports.append((report,meta))
 if not allow_failed:return expected,F.union(expected,reports)
 # Failed-census COLLECTION deliberately retains dynamic unexpected positive skips.
 # New corrected-source PASS still uses the strict unchanged F.union above.
 merged={}
 for report,meta in reports:
  for k,v in report.items():
   need(k in expected and k not in merged and v in G.PASS|G.BAD|G.SKIP,'invalid/duplicate failed collection identity');merged[k]=v
 need(set(merged)==set(expected),'failed full census incomplete')
 manifest=obj(root,proof['reconciliation']);marker=obj(root,proof['marker'])
 need(marker.get('browser_reconciliation')==proof['reconciliation'],'old marker/reconciliation lineage differs')
 need(all(manifest.get(k)==v for k,v in {'schema':1,'sha':sha,'turn_dir':str(turn),'parent_unit':proof['parent_unit'],'required_final_pending':True,'fresh_gate_pass':False}.items()),'native reconciliation identity differs')
 need(obj(root,manifest['census'])==merged,'reconciled census differs')
 for a in manifest['proof']:proof_artifact(root,a)
 selected=list(manifest['reports'].values());need(len(selected)==len(proof['reports']),'selected collector lineage incomplete')
 for ref in proof['reports']:
  need(any(x.get('unit')==ref['unit'] and x.get('report')==ref['report'] and x.get('metadata')==ref['meta'] and x.get('log')==ref['log'] for x in selected),'report not the selected reconciled collector')
 unresolved={k:{'required':True,'status':'unresolved','native_status':v,'sha':sha,'reason':'unexpected positive skip' if v in G.SKIP else 'native failure'} for k,v in merged.items() if v in G.BAD or expected[k]=='passed' and v in G.SKIP}
 need(manifest.get('unresolved_obligations')==unresolved,'reconciliation dropped native failure/positive skip')
 if live_lineage:
  import final_reconciliation as R
  actual=read(Path(root)/'shared/early-audit-overlap.json');need(actual.get('browser_reconciliation')==proof['reconciliation'],'current native reconciliation lineage differs')
  need(R.selected(root,actual,configuration(root))==manifest,'current full native collector reconciliation differs')
 return expected,merged

def validate(root,path,run=None,publication=False,state=None):
 root=Path(root).resolve();path=Path(path).resolve();need(path.is_relative_to(root),'transition outside run root');d=read(path)
 F,G=modules(root);state=state or F.unit_state
 need(d.get('version')==1 and d.get('approved') is True and d.get('approved_by')=='coordinator','explicit coordinator repair authority absent')
 old=d['old_sha'];new=d['aggregate_sha'];need(all(re.fullmatch('[0-9a-f]{40}',x or '') for x in [old,new,d['publication_base_sha']]) and old!=new,'invalid repair sources')
 git(root,'merge-base','--is-ancestor',old,new);git(root,'merge-base','--is-ancestor',d['publication_base_sha'],new)
 cfg=configuration(root);need(obj(root,d['configuration'])==cfg,'sealed repair configuration differs')
 rows=queue(root);oq=rows.get(cfg['queue_prefix']+old,{});nq=rows.get(cfg['queue_prefix']+new,{})
 transition_hash=hashlib.sha256(path.read_bytes()).hexdigest()
 need(oq.get('required') is True and oq.get('status')!='done' and oq.get('sha')==old,'original failed obligation must remain required and never done')
 need(oq.get('repair_replacement_id')==nq.get('id') and oq.get('repair_transition')=={'path':str(path),'sha256':transition_hash},'sealed original obligation handoff absent')
 need(nq.get('required') is True and nq.get('sha')==new and nq.get('status') in ('queued','running','done') and nq.get('repair_parent_id')==oq.get('id'),'required exact corrected-source final absent')
 expected,merged=census(root,d['old_final'],old,state,allow_failed=True,live_lineage=publication);gates(root,d['old_gate_receipts'],old,d['old_final']['turn_dir'],False)
 failed=replacement_ids(expected,merged,G);need(failed,'repair route needs actual retained failed/unknown obligations')
 exported=obj(root,d['failed_ids']);need(exported==exported_failures(old,new,failed,merged),'all actual failed/unknown identities must be exported unchanged')
 need(nq.get('required_test_ids')==failed and nq.get('required_case_census')==sorted(expected),'replacement obligation dropped old failures or full census')
 if d['old_final'].get('partial_supersession'):need(nq.get('unreported_ids')==sorted(k for k,v in merged.items() if v=='unreported') and nq.get('required_positive_ids')==failed,'replacement queue dropped unknown census or positive obligations')
 approved=obj(root,d['approved_request']);need(approved.get('approved') is True and approved.get('target_branch')==cfg['target_branch'] and approved.get('sources'),'reviewed area integration request absent')
 for s in approved['sources']:git(root,'merge-base','--is-ancestor',s['sha'],new)
 gates(root,d['aggregate_gate_receipts'],new,d['aggregate_turn_dir'],True)
 if publication:
  need(run and Path(run).resolve()==Path(d['integration_run']).resolve(),'integration run differs')
  need(git(root,'rev-parse',cfg['target_branch'])==d['publication_base_sha'],'publication CAS base moved')
  need(git(root,'-C',d['aggregate_tree'],'rev-parse','HEAD')==new,'aggregate tree drift')
  need(not git(root,'-C',d['aggregate_tree'],'status','--porcelain'),'aggregate tree dirty')
  need(safe_publication_boundary(root,new),'audit is not at a safe source boundary')
 return d,oq,nq,failed,expected

def safe_publication_boundary(root,sha):
 """Only idle FIX or proven immutable windows on this exact candidate."""
 try:
  root=Path(root).resolve();fr=read(root/'shared/final-recheck.json')
  if fr.get('phase')=='fix' and isinstance(fr.get('windows'),dict) and not any(fr['windows'].values()):return True
  need(re.fullmatch('[a-f0-9]{40}',sha or ''),'exact candidate absent')
  import importlib.util
  cfg=configuration(root);relative=cfg.get('pipeline_dir','bin')
  need(relative and not Path(relative).is_absolute() and '..' not in Path(relative).parts,'invalid pipeline directory')
  path=root/relative/'prepublication_audit.py';spec=importlib.util.spec_from_file_location('_repair_candidate_boundary',path)
  module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  return module.publication_compatible(root,sha) is True
 except (OSError,ValueError,KeyError,TypeError,AttributeError,ImportError,subprocess.SubprocessError):return False

def publication_ready(root,run,state=None):
 try:
  d=read(Path(run)/'approved-request.json');ref=d.get('failed_final_repair_transition');need(ref,'no explicit failed-final publication route')
  p,_=artifact(root,ref);transition=read(p);source_approval=obj(root,transition['approved_request'])
  need({k:v for k,v in d.items() if k!='failed_final_repair_transition'}==source_approval,'approved request changed beyond explicit repair route')
  validate(root,p,run,True,state);return True
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return False

def retained_obligation_closed(root,row,rows=None,state=None):
 try:
  ref=row['repair_transition'];p,_=artifact(root,ref);d,old,new,failed,expected=validate(root,p,state=state)
  need(old==row,'old queue row differs');need(new.get('status')=='done' and new.get('landed_sha')==d['aggregate_sha'],'corrected final not actually closed')
  need(new.get('evidence'),'corrected final has no evidence')
  for e in new['evidence']:
   ep=Path(e);ep=ep if ep.is_absolute() else Path(root)/ep;need(ep.resolve().is_relative_to(Path(root).resolve()) and ep.is_file() and ep.read_bytes(),'closure evidence missing')
  git(root,'merge-base','--is-ancestor',d['aggregate_sha'],configuration(root)['target_branch'])
  final=obj(root,new['repair_final_proof']);F,G=modules(root);new_expected,new_results=census(root,final,d['aggregate_sha'],state or F.unit_state)
  gates(root,final['gate_receipts'],d['aggregate_sha'],final['turn_dir'],True)
  need(set(expected)<=set(new_expected),'corrected final omitted original full census')
  need(all(new_results.get(k) in G.PASS for k in failed),'old failed identity not actually passed on corrected source')
  need(not any(v in G.BAD for v in new_results.values()),'corrected full final still has failures')
  need(all(expected[k]!='passed' or new_expected[k]=='passed' for k in expected),'corrected source weakened original expected positive')
  return True
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return False


def preparation_ready(root,state=None,descriptor_path=None):
 """Isolation only after old full census; no publication/queue/pass mutation."""
 root=Path(root).resolve();descriptor=Path(descriptor_path).resolve() if descriptor_path is not None else root/'shared/failed-final-preparation.json';need(descriptor.is_relative_to(root),'preparation descriptor outside root');d=read(descriptor)
 need(d.get('version')==1 and d.get('approved') is True and d.get('approved_by')=='coordinator','explicit failed-final preparation authority absent')
 sha=d['old_sha'];need(re.fullmatch('[0-9a-f]{40}',sha or ''),'old source identity absent')
 F,G=modules(root);expected,merged=census(root,d['old_final'],sha,state or F.unit_state,allow_failed=True,live_lineage=True)
 gates(root,d['old_gate_receipts'],sha,d['old_final']['turn_dir'],False)
 row=queue(root).get(configuration(root)['queue_prefix']+sha,{})
 need(row.get('required') is True and row.get('status')!='done' and row.get('sha')==sha,'original required failed obligation not retained')
 failures=replacement_ids(expected,merged,G);need(failures,'actual failed/unknown native obligations required')
 need(obj(root,d['failed_ids'])==exported_failures(sha,None,failures,merged),'failed/unknown identity export differs')
 return {'kind':'completed-failed-final-isolation','sha':sha,'queue_id':row['id'],'allows_publication':False,'full_final_pending':True,'failed_test_ids':failures,'expected_cases':len(expected),'old_native_complete':not bool(d['old_final'].get('partial_supersession')),'unreported_ids':sorted(k for k,v in merged.items() if v=='unreported'),'preparation_receipt_sha256':hashlib.sha256(descriptor.read_bytes()).hexdigest()}
