#!/usr/bin/env python3
"""Run a new owned missing-only collector after a frozen browser child exited.

Warmup stays with the existing lane adapter. This runner requires exact completed
warmup and postwarmup memory admission. It never restarts another unit, edits a
native receipt/lease/cache key or closes a final obligation. The registered new
job and original sealed census remain independently reviewable.
"""
import argparse,json,re,subprocess,sys
from pathlib import Path
import unit_content as U

CAP_BYTES=6*1024**3

def contract(spec,plan,lease,*,available_mb,parent_state,old_state,self_group,ready):
    U.require(spec.get('schema')==1 and spec.get('owner_authorized') is True,'explicit recovery authorization required')
    U.require(spec.get('memory_max_bytes')==CAP_BYTES and spec.get('batch_files')==4,'bounded6G/fourfile recovery contract required')
    U.require(type(spec.get('floor_mb')) is int and spec['floor_mb']>=6500 and available_mb>=spec['floor_mb'],'postwarmup memory admission refused')
    unit=spec.get('unit','');U.require(re.fullmatch(r'[a-z0-9-]+\.service',unit) is not None and self_group.endswith('/'+unit),'only the exact registered self cgroup may change its cap')
    lane=spec.get('lane');U.require(lane in lease.get('lanes',{}),'undeclared original browser lane')
    U.require(old_state=='inactive' and parent_state=='active' and ready is True,'original ownership/ready census live, unknown or incomplete')
    U.require(all(spec.get(k)==lease.get(k)==plan.get(k) for k in ('sha','tree','turn_dir','parent_unit')),'original frozen source/parent differs')
    U.require(plan.get('lanes')==lease.get('lanes'),'original child ownership differs')
    files=plan.get('files',{}).get(lane);U.require(isinstance(files,list) and files and len(files)==len(set(files)),'native original file selection missing')
    U.require(spec.get('files')==files,'recovery must retain the entire original lane selection')
    U.require(any(r.get('unit')==unit and r.get('source')==spec['sha'] and r.get('lane')==lane for r in lease.get('recovery_jobs',[])),'new recovery job ownership not registered')
    return files

def available_mb():return int(next(l.split()[1] for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith('MemAvailable:')))//1024
def self_group():return Path('/proc/self/cgroup').read_text().strip().split(':')[-1]

def run(root,spec_path):
    import base_cache as B,final_browser as F,early_audit as E
    root=Path(root).resolve();spec=U.read(spec_path);td=Path(spec['turn_dir']).resolve();tree=Path(spec['tree']).resolve()
    U.require(td.is_relative_to(root) and tree.is_relative_to(root),'source/evidence outside declared campaign root')
    plan=U.read(U.checked_artifact(spec['original_plan']));original=U.checked_artifact(spec['original_report']);metadata=U.checked_artifact(spec['original_metadata']);meta=U.read(metadata)
    U.require(metadata==Path(str(original)+'.meta.json') and meta.get('sha')==spec['sha'],'original native source/pairing differs')
    lease=U.read(root/'shared/final-browser-leases.json');unit=spec['unit'];lane=spec['lane']
    U.require(lease.get('owner')=='final-gate' and E.obligation(root,spec['sha'])['status']!='done','required pending final ownership absent')
    jobs=[U.read(p) for p in (td/'jobs').glob('*.json')]
    U.require(any(j.get('unit')==unit and Path(j.get('turn_dir','')).resolve()==td for j in jobs),'normal new job registration required')
    # Other recovery collectors cannot concurrently use this same lane.
    for row in lease.get('recovery_jobs',[]):
        if row.get('lane')==lane and row.get('unit')!=unit:U.require(F.unit_state(row['unit'])=='inactive','another recovery owner live/unknown')
    B.candidate_identity(tree,spec['sha']);F.check_cheap(tree,td);F.stack_ready(root,lane,tree,spec['sha'])
    U.require(meta.get('fingerprint')==B.fingerprint('playwright',tree),'original source fixture fingerprint differs')
    available=available_mb();group=self_group()
    files=contract(spec,plan,lease,available_mb=available,parent_state=F.unit_state(spec['parent_unit']),old_state=F.unit_state(lease['lanes'][lane]),self_group=group,ready=True)
    out=Path(spec['out']).resolve();U.require(out.is_relative_to(td) and not out.exists() and not Path(str(out)+'.meta.json').exists() and not Path(str(out)+'.recovery.json').exists(),'new retained output paths required')
    subprocess.run(['systemctl','--user','set-property','--runtime',unit,'MemoryMax=6G'],check=True)
    actual=subprocess.check_output(['systemctl','--user','show',unit,'-p','MemoryMax','--value'],text=True).strip();U.require(actual==str(CAP_BYTES),'self cap not applied before browser')
    # This constant is process-local: native fingerprints/other live jobs remain unchanged.
    B.PLAYWRIGHT_BATCH_FILES=4
    args=argparse.Namespace(tree=str(tree),sha=spec['sha'],lane=lane,specs=files,out=str(out),item='final-gate',kind='playwright',workspace='',no_cache=False,lookup_only=False)
    rc,summary=B.resolve_candidate(args,lambda value:print(value,flush=True),lambda kind,tree,ws,files,lane:B.run_playwright(tree,files,lane,lambda value:print(value,flush=True),'final-gate',prepare=False))
    U.atomic(str(out)+'.recovery.json',dict(schema=1,source=spec['sha'],original_plan=spec['original_plan'],original_report=spec['original_report'],new_unit=unit,batch_files=4,memory_max_bytes=CAP_BYTES,native_collection_complete=summary.get('complete') is True,product_final_pending=True,rc=rc))
    return rc

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--spec',required=True);a=p.parse_args()
    try:raise SystemExit(run(a.root,a.spec))
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:raise SystemExit('final recovery refused: '+str(error))
