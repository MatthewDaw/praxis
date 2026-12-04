#!/usr/bin/env python3
"""Exact aggregate-to-required-final handoff. No publication or inferred PASS."""
from pathlib import Path
import argparse,contextlib,fcntl,hashlib,json,os,sys,time
import final_repair as R

def ref(path):
 p=Path(path).resolve();return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
def atomic(path,data):
 p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name('.'+p.name+'.repair-watch-'+str(os.getpid()));tmp.write_text(json.dumps(data,indent=2)+'\n');tmp.replace(p)
def immutable(path,data):
 p=Path(path);raw=(json.dumps(data,indent=2)+'\n').encode()
 if p.exists():R.need(p.read_bytes()==raw,'existing immutable handoff differs')
 else:
  with p.open('xb') as f:f.write(raw)
def plan(root,run,input_path,*,source_validator,state,rows_override=None,request_override=None):
 root=Path(root).resolve();run=Path(run).resolve();R.need(run.is_relative_to(root),'foreign integration run');facts=R.preparation_ready(root,state);prep=R.read(root/'shared/failed-final-preparation.json');cfg=R.configuration(root)
 inp=R.read(input_path);R.need(inp.get('schema')==1 and inp.get('ready_for_transition') is True,'explicit gated aggregate input absent')
 req=request_override if request_override is not None else R.read(run/'approved-request.json');R.need(req.get('approved') is True and req.get('approved_by')=='coordinator' and req.get('finish_authorized') is True and req.get('target_branch')==cfg['target_branch'],'approved integration request absent')
 R.need(not req.get('failed_final_repair_transition'),'transition already attached; use verification path')
 manifest=R.read(run/'manifest.json');tree=Path(inp['aggregate_tree']).resolve();td=Path(inp['aggregate_turn_dir']).resolve();R.need(tree.is_relative_to(root) and td.is_relative_to(run) and tree==Path(manifest['worktree']).resolve(),'aggregate source/evidence ownership differs')
 sha=inp['aggregate_sha'];base=inp['publication_base_sha'];R.need(R.git(root,'-C',str(tree),'rev-parse','HEAD')==sha and not R.git(root,'-C',str(tree),'status','--porcelain'),'aggregate source dirty or drifted');R.need(R.git(root,'rev-parse',cfg['target_branch'])==base,'publication CAS base moved')
 R.git(root,'merge-base','--is-ancestor',facts['sha'],sha);R.git(root,'merge-base','--is-ancestor',base,sha)
 sources=req.get('sources',[]);R.need(sources and len({s['area'] for s in sources})==len(sources),'missing/duplicate approved sources')
 for source in sources:
  actual=source_validator(source['area']);R.need(all(actual.get(k)==source.get(k) for k in ['area','sha','required_ids','proof_path','proof_sha256']),'source proof drift');R.git(root,'merge-base','--is-ancestor',source['sha'],sha)
 gate_manifest=R.obj(root,inp['gate_manifest']);R.need(gate_manifest.get('aggregate_sha')==sha and gate_manifest.get('target_branch')==cfg['target_branch'],'aggregate gate manifest differs')
 receipts=[dict(name=x['name'],tier=x['tier'],artifact=ref(x['path'])) for x in gate_manifest.get('gate_receipts',[])];R.gates(root,receipts,sha,td,True)
 critical=R.obj(root,inp['critical_browser']);F,G=R.modules(root);listed=F.census(R.obj(root,critical['list']));report=R.obj(root,critical['report']);meta=R.obj(root,critical['metadata'])
 import base_cache as B
 R.need(meta.get('sha')==sha and meta.get('complete') is True and meta.get('source') in ('live','mixed','cache') and meta.get('fingerprint')==B.fingerprint('playwright',tree),'aggregate critical native metadata differs')
 merged=F.union(listed,[(report,meta)]);families={i for source in sources for i in source['required_ids']};mapped=critical.get('family_test_ids',{});R.need(set(mapped)==families and all(isinstance(ids,list) and ids for ids in mapped.values()),'aggregate critical family positive census differs')
 positives=set(critical.get('changed_test_ids',[]))|{i for ids in mapped.values() for i in ids};R.need(positives and all(merged.get(i) in G.PASS for i in positives),'aggregate critical family/changed identity not positive')
 job=R.obj(root,critical['job']);R.need(Path(job.get('turn_dir','')).resolve()==td and job.get('unit','').startswith(cfg['area_job_prefix']+manifest['job_item']+'-') and job.get('unit','').endswith('.service') and state(job['unit'])=='inactive','aggregate critical native job unregistered/live/foreign')
 R.need(Path(critical['job']['path']).resolve().parent==td/'jobs' and Path(job['script']).resolve()==R.artifact(root,critical['script'])[0] and Path(job['log']).resolve()==R.artifact(root,critical['log'])[0],'aggregate critical job/script/log lineage differs')
 R.need(R.artifact(root,critical['log'])[1].decode().rstrip().endswith('EXIT=0'),'aggregate critical job not terminal positive')
 fr=R.read(root/'shared/final-recheck.json');R.need(fr.get('phase')=='fix' and isinstance(fr.get('windows'),dict) and not any(fr['windows'].values()),'normal safe publication boundary unavailable')
 rows=rows_override if rows_override is not None else R.queue(root);old=rows[cfg['queue_prefix']+facts['sha']];newid=cfg['queue_prefix']+sha;R.need(newid not in rows and not old.get('repair_transition') and old.get('status')!='done','existing final transition/duplicate corrected obligation')
 return dict(input=ref(input_path),old_sha=facts['sha'],aggregate_sha=sha,publication_base_sha=base,aggregate_tree=str(tree),aggregate_turn_dir=str(td),source_request=req,old_row=old,gate_receipts=receipts,expected=R.obj(root,prep['old_final']['list']),preparation=prep,failed_test_ids=facts['failed_test_ids'],unreported_ids=facts['unreported_ids'])
def install(root,run,input_path,*,source_validator,state):
 root=Path(root).resolve();run=Path(run).resolve();R.need(run.parent.parent.is_relative_to(root),'integration lock outside root');cfg=R.configuration(root);archive=run/'failed-final-handoff'
 with contextlib.ExitStack() as stack:
  for path in [run.parent.parent/'integration-launch.lock',root/cfg['campaign_dir']/'campaign.lock',root/'shared/hotspots.lock',root/'shared/final.lock']:
   f=stack.enter_context(path.open('a'));fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  req=R.read(run/'approved-request.json')
  if (archive/'planned-queue.json').exists():
   before=R.read(archive/'before-queue.json');planned=R.read(archive/'planned-queue.json');original=R.read(archive/'source-approved-request.json');newreq=R.read(archive/'planned-request.json')
   R.need(list(R.queue(root).values()) in (before,planned) and req in (original,newreq),'foreign state during interrupted handoff recovery')
   plan(root,run,input_path,source_validator=source_validator,state=state,rows_override={x['id']:x for x in before},request_override=original)
   R.need(R.read(input_path)==R.read(archive/'input.json'),'handoff input changed during recovery')
   queue_path=root/'shared/consolidation-queue.jsonl';tmp=queue_path.with_name('.'+queue_path.name+'.repair-watch');tmp.write_text(''.join(json.dumps(row)+'\n' for row in planned));tmp.replace(queue_path);atomic(run/'approved-request.json',newreq)
   R.need(R.publication_ready(root,run,state),'recovered handoff failed actual native publication readiness')
   return {'status':'already-installed','transition':newreq['failed_final_repair_transition']}
  if req.get('failed_final_repair_transition'):raise ValueError('foreign transition without this prepared archive')
  p=plan(root,run,input_path,source_validator=source_validator,state=state);archive.mkdir(exist_ok=True)
  queue_path=root/'shared/consolidation-queue.jsonl';immutable(archive/'before-queue.json',list(R.queue(root).values()));immutable(archive/'source-approved-request.json',p['source_request']);immutable(archive/'input.json',R.read(input_path))
  prep=p['preparation'];F,G=R.modules(root);expected=F.census(p['expected']);failed=p['failed_test_ids'];sha=p['aggregate_sha'];oldsha=p['old_sha'];newid=cfg['queue_prefix']+sha
  _,merged=R.census(root,prep['old_final'],oldsha,state,allow_failed=True,live_lineage=True);exported=R.exported_failures(oldsha,sha,failed,merged);immutable(archive/'required-identities.json',exported)
  descriptor=dict(version=1,approved=True,approved_by='coordinator',configuration=ref(root/'shared/final-repair-config.json'),old_sha=oldsha,aggregate_sha=sha,publication_base_sha=p['publication_base_sha'],integration_run=str(run),aggregate_tree=p['aggregate_tree'],aggregate_turn_dir=p['aggregate_turn_dir'],old_final=prep['old_final'],old_gate_receipts=prep['old_gate_receipts'],aggregate_gate_receipts=p['gate_receipts'],failed_ids=ref(archive/'required-identities.json'),approved_request=ref(archive/'source-approved-request.json'))
  immutable(archive/'transition.json',descriptor);transition=ref(archive/'transition.json');rows=R.queue(root);old=rows[cfg['queue_prefix']+oldsha];R.need(old==p['old_row'],'old queue changed under locks');rows[old['id']]=dict(old,repair_replacement_id=newid,repair_transition=transition)
  rows[newid]=dict(id=newid,sha=sha,kind='final-gate',required=True,status='queued',repair_parent_id=old['id'],required_test_ids=failed,required_case_census=sorted(expected),required_positive_ids=failed,unreported_ids=p['unreported_ids'],evidence=[str(archive/'required-identities.json')])
  newreq=dict(p['source_request'],failed_final_repair_transition=transition);immutable(archive/'planned-queue.json',list(rows.values()));immutable(archive/'planned-request.json',newreq)
  tmp=queue_path.with_name('.'+queue_path.name+'.repair-watch');tmp.write_text(''.join(json.dumps(row)+'\n' for row in rows.values()));tmp.replace(queue_path);atomic(run/'approved-request.json',newreq)
  R.need(R.publication_ready(root,run,state),'installed handoff failed actual native publication readiness');receipt=dict(status='installed',transition=transition,aggregate_sha=sha,expected_cases=len(expected),required_positives=len(failed),unreported=len(p['unreported_ids']),old_complete=False,full_final_pending=True,ts=time.time());immutable(archive/'installed.json',receipt);return receipt

def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',required=True,type=Path);ap.add_argument('--run',required=True,type=Path);ap.add_argument('--watch',action='store_true');ap.add_argument('--seconds',type=int,default=7200);args=ap.parse_args();root=args.root.resolve();run=args.run.resolve();D=run.parent.parent;sys.path.insert(0,str(D));from readiness_contract import verify
 F,_=R.modules(root);end=time.monotonic()+min(args.seconds,7200)
 while True:
  try:
   result=install(root,run,run/'failed-final-repair-input.json',source_validator=lambda area:verify(D.parent/area,root/R.configuration(root)['repo_dir']),state=F.unit_state)
  except (OSError,ValueError,KeyError,TypeError) as exc:result=dict(status='waiting',reason=str(exc),ts=time.time())
  atomic(run.parent/'repair-watch-status.json',result)
  if result['status'] in ('installed','already-installed') or not args.watch or time.monotonic()>=end:print(json.dumps(result));return
  time.sleep(20)
if __name__=='__main__':main()
