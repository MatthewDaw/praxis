"""Seal complete failing collector recovery without changing original native evidence."""
import hashlib,json,re,time
from pathlib import Path
import unit_content as U

def inactive_jobs(td,F):
    jobs={}
    for path in (td/'jobs').glob('*.json'):
        row=U.read(path);unit=row.get('unit');U.require(unit and unit not in jobs and Path(row.get('turn_dir','')).resolve()==td,'foreign/duplicate job registration')
        U.require(F.unit_state(unit)=='inactive','registered job still live or unknown');jobs[unit]=row
    return jobs

def terminal(job,td):
    path=Path(job['log']).resolve();U.require(path.is_relative_to(td),'foreign job log')
    match=re.search(r'\n?EXIT=(\d+)\s*$',path.read_text());U.require(match is not None,'terminal job receipt missing');return path,int(match.group(1))

def failed_original(job,journal,td,meta):
    unit=job['unit'];data=U.read(U.checked_artifact(journal));rows=data.get(unit,{}).get('rows',[])
    started=float(job['started']);events=[(int(r['__REALTIME_TIMESTAMP'])/1000000,str(r.get('message',''))) for r in rows]
    U.require(any(abs(ts-started)<5 and message.startswith('Started '+unit) for ts,message in events),'original journal start differs from registered execution')
    U.require(any(ts>=started and message.startswith(unit+':') and "Failed with result 'oom-kill'" in message for ts,message in events),'original failed OOM terminal proof missing')
    ended=max(ts for ts,message in events if message.startswith(unit+':') and "Failed with result 'oom-kill'" in message)
    U.require(started<=float(meta.get('ts',0))<=ended,'original partial checkpoint outside actual job lifetime')
    log=Path(job['log']).resolve();U.require(log.is_relative_to(td) and log.is_file(),'original failed log not retained')
    return [journal,dict(path=str(log),sha256=hashlib.sha256(log.read_bytes()).hexdigest(),bytes=log.stat().st_size,retained_original_failed_log=True)]

def inspect(root,data,cfg,request):
    import early_audit as E,final_browser as F,base_cache as B,gate_compare as G
    root=Path(root);d=E.validate(root,data);td=Path(d['turn_dir']).resolve();lease=U.read(root/'shared/final-browser-leases.json')
    U.require(all(lease.get(k)==d.get(k) for k in ('sha','tree','turn_dir','parent_unit')),'frozen lease source differs')
    lanes=lease['lanes'];U.require(set(lanes)==set(d['browser_lanes']),'native browser lanes differ')
    U.require(request.get('schema')==1 and isinstance(request.get('replacements'),dict) and set(request['replacements'])<=set(lanes),'invalid recovery selection')
    jobs=inactive_jobs(td,F);U.require(d['parent_unit'] in jobs,'original parent job missing');parent_log,rc=terminal(jobs[d['parent_unit']],td);U.require(rc!=0,'successful parent follows normal gate closure')
    readiness=lease.get('readiness',{});directories={Path(p).resolve().parent for p in readiness.values()};U.require(len(directories)==1 and set(readiness)==set(lanes),'native plan provenance differs');directory=directories.pop();U.require(directory.is_relative_to(td),'foreign native plan')
    plan_path=directory/'plan.json';plan=U.read(plan_path);fresh_path=directory/'fresh-list.json';expected=F.census(U.read(fresh_path))
    U.require(all(plan.get(k)==lease.get(k) for k in ('sha','tree','turn_dir','parent_unit','lanes')) and plan.get('expected_cases')==len(expected),'original complete plan differs')
    assigned=plan['files'];allfiles=[f for group in assigned.values() for f in group];U.require(set(assigned)==set(lanes) and len(allfiles)==len(set(allfiles)),'overlapping native file assignment')
    fp=B.fingerprint('playwright',Path(d['tree']));proof=[U.artifact(plan_path),U.artifact(fresh_path),U.artifact(parent_log)];reports={};merged={}
    for lane,old_unit in lanes.items():
        original=directory/('lane'+lane+'-results.json');original_meta=Path(str(original)+'.meta.json');oldmeta=U.read(original_meta);U.require(oldmeta.get('sha')==d['sha'] and oldmeta.get('fingerprint')==fp,'original native source/fingerprint differs');proof.extend([U.artifact(original),U.artifact(original_meta)])
        replacement=request['replacements'].get(lane)
        if replacement:
            unit=replacement['unit'];report=Path(replacement['report']).resolve();U.require(unit in jobs and report.is_relative_to(td),'new collector registration/output foreign')
            U.require(any(r.get('unit')==unit and r.get('source')==d['sha'] and r.get('lane')==lane and r.get('original_unit')==old_unit for r in lease.get('recovery_jobs',[])),'new collector recovery ownership absent')
            U.require(old_unit in jobs,'original failed job missing');proof.extend(failed_original(jobs[old_unit],replacement['journal'],td,oldmeta))
        else:unit=old_unit;report=original
        U.require(unit in jobs and unit.startswith(cfg['job_prefix']),'foreign collector unit');log,rc=terminal(jobs[unit],td);U.require(rc==0,'selected native collector did not finish')
        meta_path=Path(str(report)+'.meta.json');meta=U.read(meta_path);U.require(meta.get('complete') is True and meta.get('sha')==d['sha'] and meta.get('fingerprint')==fp and meta.get('source') in ('live','mixed','cache'),'incomplete/foreign selected native collector')
        result=G.load(report)
        for identity,status in result.items():
            U.require(identity not in merged and identity in expected and status in G.PASS|G.BAD|G.SKIP,'invalid/duplicate native identity')
            U.require('e2e/safety-net/specs/'+identity.split('::',1)[0] in assigned[lane],'native identity outside assigned file')
            merged[identity]=status
        proof.extend([U.artifact(report),U.artifact(meta_path),U.artifact(log)]);reports[lane]=dict(unit=unit,report=U.artifact(report),metadata=U.artifact(meta_path),log=U.artifact(log),original_unit=old_unit)
    U.require(set(merged)==set(expected),'complete native identity census missing')
    counts=dict(cases=len(merged),failed=sum(v in G.BAD for v in merged.values()),positive_skips=sum(expected[k]=='passed' and v in G.SKIP for k,v in merged.items()))
    # Every registered producer is retained, including earlier failed setup attempts.
    original_failed={lanes[lane] for lane in request['replacements']}
    for unit,row in jobs.items():
        proof.append(U.artifact(td/'jobs'/next(p.name for p in (td/'jobs').glob('*.json') if U.read(p).get('unit')==unit)))
        if unit not in original_failed:
            log,rc=terminal(row,td);proof.append(U.artifact(log))
    unresolved={identity:dict(required=True,status='unresolved',native_status=status,sha=d['sha'],reason='unexpected positive skip' if status in G.SKIP else 'native failure') for identity,status in merged.items() if status in G.BAD or expected[identity]=='passed' and status in G.SKIP}
    return dict(schema=1,unresolved_obligations=unresolved,sha=d['sha'],tree=d['tree'],turn_dir=str(td),parent_unit=d['parent_unit'],request=request,reports=reports,proof=proof,counts=counts,required_final_pending=True,fresh_gate_pass=False),merged

def publish(root,data,cfg,request,*,campaign_locked=False,lease_locked=False):
    import early_audit as E
    U.require(campaign_locked is True and lease_locked is True,'normal serialized campaign and final-lease ownership required')
    root=Path(root);manifest,merged=inspect(root,data,cfg,request)
    # Repeat all producer, source and seal checks immediately before publication.
    U.require(inspect(root,data,cfg,request)==(manifest,merged),'recovery reconciliation changed')
    td=Path(data['turn_dir']);directory=td/('failed-recovery-reconciliation-'+str(time.time_ns()));directory.mkdir()
    U.atomic(directory/'collected-failing-census.json',merged);manifest['census']=U.artifact(directory/'collected-failing-census.json');U.atomic(directory/'manifest.json',manifest)
    marker=root/'shared/early-audit-overlap.json';U.require(U.read(marker)==data,'audit source/ownership moved')
    updated=dict(data,browser_reconciliation=U.artifact(directory/'manifest.json'));E.atomic(marker,updated)
    return updated

def selected(root,data,cfg):
    artifact=data.get('browser_reconciliation');U.require(artifact,'sealed recovery reconciliation missing')
    manifest=U.read(U.checked_artifact(artifact));fresh,merged=inspect(root,data,cfg,manifest['request'])
    U.require(all(manifest.get(k)==v for k,v in fresh.items()),'sealed recovery source/report proof changed')
    census=U.read(U.checked_artifact(manifest['census']));U.require(census==merged,'sealed failing census differs')
    return manifest
