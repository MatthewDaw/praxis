#!/usr/bin/env python3
"""Final-only disjoint file census. Normal job.sh units; no models, verdict exemptions or early browsers."""
import argparse, contextlib, fcntl, json, os, re, shlex, subprocess, sys, time
from pathlib import Path
A=Path(os.environ.get('DEBT_A') or os.environ.get('AUDIT_RUNNER_ROOT') or '.')
C=Path(os.environ.get('DEBT_CAMPAIGN_DIR') or A/'debt-campaign')
ALLOWED=tuple(os.environ.get('FINAL_BROWSER_LANES', '3,4,5,7').split(','))
RUN_LANES=tuple(os.environ.get('FINAL_BROWSER_EXECUTION_LANES', ','.join(n for n in ALLOWED if n!='3')).split(','))
JOB_PREFIX=os.environ.get('FINAL_BROWSER_JOB_PREFIX', 'debt-job-final-gate-')
HOST_MANAGER=os.environ.get('AUDIT_HOST_MANAGER', '')
PROJ=os.environ.get('BASE_CACHE_PROJECT_SUBDIR', '')
PW=os.environ.get('BASE_CACHE_PW_DIR', 'e2e/safety-net')
SPEC_ROOT=os.environ.get('FINAL_BROWSER_SPEC_ROOT', PW+'/specs').rstrip('/')+'/'

def atomic(path, value):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp'); temp.write_text(json.dumps(value,indent=1)+'\n'); os.replace(temp,path)

@contextlib.contextmanager
def lease_lock():
    path=A/'shared/final-browser-leases.lock'; path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX)
        yield

def unit_state(unit):
    for manager in ([[], ['--machine='+HOST_MANAGER]] if HOST_MANAGER else [[]]):
        try:
            r=subprocess.run(['systemctl','--user',*manager,'show',unit,'-p','Id','-p','LoadState','-p','ActiveState'],capture_output=True,text=True,timeout=20)
            values=dict(line.split('=',1) for line in r.stdout.splitlines() if '=' in line)
            if r.returncode or values.get('Id')!=unit: continue
            if values.get('LoadState')=='loaded' and values.get('ActiveState') in ('active','activating','reloading','deactivating'): return 'active'
            if values.get('LoadState') in ('loaded','not-found') and values.get('ActiveState') in ('inactive','failed'): return 'inactive'
        except (OSError,subprocess.SubprocessError):
            continue
    return 'unknown'

def protected(root, st, state=unit_state):
    """Only a frozen final-gate's registered coordinator/shard jobs own extra lanes.
    Unknown owned unit state protects the declared lanes, never implies completion.
    """
    root=Path(root); p=root/'shared/final-browser-leases.json'
    result={'protected':set(),'errors':[]}
    corrected=False
    if not p.exists(): return result
    try:
        d=json.loads(p.read_text()); lanes=d['lanes']
        if not isinstance(lanes,dict) or not lanes or not set(lanes)<=set(ALLOWED): raise ValueError('invalid final lanes')
        result['protected'].update(lanes)
        if d.get('owner')!='final-gate': raise ValueError('final-only authorization absent')
        it=st['items']['final-gate']; tree=Path(d['tree']); td=Path(d['turn_dir'])
        if it.get('kind')!='final-gate' or not re.fullmatch('[a-f0-9]{40}',d['sha']): raise ValueError('invalid owner/source')
        owned_dirs={str(Path(t['dir']).resolve()) for t in it.get('turns',[])}
        if it.get('gate_wait',{}).get('dir'): owned_dirs.add(str(Path(it['gate_wait']['dir']).resolve()))
        if str(td.resolve()) not in owned_dirs: raise ValueError('unowned evidence directory')
        corrected_path=root/'shared/corrected-final-lease.json'
        if corrected_path.exists():
            correction=json.loads(corrected_path.read_text())
            native_lanes={'5':correction.get('unit')}
            if set(lanes)=={'3','5'}:
                import corrected_shards
                _,frozen,_=corrected_shards.authority(root);native_lanes=frozen['units']
            if correction.get('sha')==d['sha'] and correction.get('tree')==str(tree) and correction.get('turn_dir')==str(td) and lanes==native_lanes:
                import corrected_final
                if not hasattr(corrected_final,'authorization') or not corrected_final.authorization(root,d['sha'],tree,td,state=state):raise ValueError('corrected final exact-source authorization absent')
                corrected=True
        units=[d['parent_unit'],*lanes.values()]
        for unit in units:
            if not re.fullmatch(re.escape(JOB_PREFIX)+r'[a-z0-9-]+\.service',unit): raise ValueError('foreign unit')
            # A child pending launch remains protected by the registered active parent.
        parent=[json.loads(p.read_text()) for p in (td/'jobs').glob('*.json')]
        if not any(row.get('unit')==d['parent_unit'] and Path(row['turn_dir']).resolve()==td.resolve() for row in parent): raise ValueError('parent job is not registered')
        # Recovery collectors retain the original frozen lane set until every
        # declared replacement has definitely exited. An original OOM parent
        # exiting cannot make its replacement's live stack available to reapers.
        recovery=d.get('recovery_jobs',[])
        if not isinstance(recovery,list):raise ValueError('malformed recovery ownership')
        for row in recovery:
            if not isinstance(row,dict):raise ValueError('malformed recovery owner')
            unit=row.get('unit');lane=row.get('lane')
            if lane not in lanes or row.get('source')!=d['sha'] or row.get('original_unit')!=lanes[lane]:raise ValueError('foreign recovery source/lane')
            if not re.fullmatch(re.escape(JOB_PREFIX)+r'[a-z0-9-]+\.service',unit or '') or unit in units:raise ValueError('foreign/duplicate recovery unit')
            if sum(row.get('unit')==unit and Path(row.get('turn_dir','')).resolve()==td.resolve() for row in parent)!=1:raise ValueError('recovery job is not uniquely registered')
            units.append(unit)
        states=[state(u) for u in units]
        if 'unknown' in states: raise ValueError('unit state unknown')
        if all(s=='inactive' for s in states):
            result['protected'].clear()
            marker=root/'shared/early-audit-overlap.json'
            overlap=json.loads(marker.read_text()) if marker.exists() else {}
            if not corrected and overlap.get('pending_corrected_final'):
                import final_supersession
                final_supersession.pending(root,overlap,d,{})
                result['protected'].add('5')
        else:
            if not (root/'shared/deliberate-pause.json').exists():
                import early_audit
                if not corrected and not early_audit.authorization(root,d['sha'],tree,td): raise ValueError('audit is not paused or authorized for exact-source overlap')
            import base_cache
            base_cache.candidate_identity(tree,d['sha'])
            branches=[it['branch']]
            submitted=json.loads((td/'result.json').read_text()) if (td/'result.json').exists() else {}
            if submitted.get('candidate_sha',submitted.get('branch_sha'))==d['sha'] and submitted.get('candidate_branch'): branches.append(submitted['candidate_branch'])
            if not any(subprocess.check_output(['git','-C',str(root/'repo.git'),'rev-parse',branch],text=True).strip()==d['sha'] for branch in branches): raise ValueError('owning branch/candidate moved')
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        result['errors'].append(str(exc))
        # Malformed registry is never authority to reassign a potentially live lane.
        if not result['protected']: result['protected'].update(ALLOWED)
    # A sealed settled shard can be used by normal repairs while another shard
    # remains live. Invalid release proof fails closed for every declared lane.
    try:
        marker=root/'shared/early-audit-overlap.json'
        data=json.loads(marker.read_text()) if marker.exists() else {}
        if not corrected and data.get('browser_partial_releases'):
            import final_partial
            result['protected'].difference_update(final_partial.released(root,data))
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        result['protected'].update(lanes if isinstance(locals().get('lanes'),dict) else ALLOWED);result['errors'].append('partial shard release: '+str(exc))
    return result

def census(data, project_root=None):
    if not isinstance(data,dict): raise ValueError('malformed list')
    if data.get('errors'): raise ValueError('list contains runner errors')
    ids={}
    def walk(suites,trail):
        for s in suites:
            t=trail+([s['title']] if s.get('title') else [])
            for sp in s.get('specs',[]):
                file=sp.get('file') or s.get('file','')
                if project_root is not None and Path(file).is_absolute():
                    try: file=str(Path(file).relative_to(Path(project_root).resolve()))
                    except ValueError: raise ValueError('reporter file outside project root')
                if not file or file.startswith('/') or '..' in Path(file).parts: raise ValueError('invalid reporter file')
                for test in sp.get('tests',[]):
                    tid=f"{file}::{' > '.join(t+[sp['title']])}::{test.get('projectName','')}"
                    expected=test.get('expectedStatus')
                    if expected not in ('passed','skipped'): raise ValueError('unexpected expectedStatus')
                    if tid in ids: raise ValueError('duplicate listed identity')
                    ids[tid]=expected
            walk(s.get('suites',[]),t)
    walk(data.get('suites',[]),[])
    if not ids: raise ValueError('empty census')
    return ids

def shards(expected,files,lanes):
    if not files or len(files)!=len(set(files)) or not lanes or len(lanes)!=len(set(lanes)):
        raise ValueError('empty or duplicate files/lanes')
    groups={f:[] for f in files}
    for tid,status in expected.items():
        file=tid.split('::',1)[0]
        match=[f for f in files if f==file or f==SPEC_ROOT+file]
        if len(match)!=1: raise ValueError('listed identity outside exact file census: '+file)
        groups[match[0]].append((tid,status))
    if any(not v for v in groups.values()): raise ValueError('uncollected requested file')
    assigned={n:[] for n in lanes}; weights={n:0 for n in lanes}
    # All cases in a file stay serial on one independently provisioned DB.
    for file,tests in sorted(groups.items(),key=lambda x:(-sum(1 if s=='passed' else .1 for _,s in x[1]),x[0])):
        n=min(lanes,key=lambda n:weights[n]); assigned[n].append(file)
        weights[n]+=sum(1 if s=='passed' else .1 for _,s in tests)
    return assigned,weights

def normalize_results(report, project_root):
    """The same explicit project-root normalization used for absolute list files."""
    out={}
    for tid,status in report.items():
        file,separator,tail=tid.partition('::')
        if Path(file).is_absolute():
            try: file=str(Path(file).relative_to(Path(project_root).resolve()))
            except ValueError: raise ValueError('reporter file outside project root')
        key=file+separator+tail
        if key in out: raise ValueError('duplicate normalized identity')
        out[key]=status
    return out

def union(expected, reports):
    import gate_compare
    merged={}
    for report,meta in reports:
        if not meta.get('complete'): raise ValueError('incomplete shard')
        for tid,status in report.items():
            if tid in merged: raise ValueError('overlapping shard identity')
            if tid not in expected: raise ValueError('unexpected identity or runner error')
            if status not in gate_compare.PASS|gate_compare.BAD|gate_compare.SKIP: raise ValueError('unknown status')
            if expected[tid]=='passed' and status in gate_compare.SKIP: raise ValueError('positive case skipped')
            merged[tid]=status
    if set(merged)!=set(expected): raise ValueError('missing census identities')
    return merged

def check_cheap(tree,td):
    import gate_order
    key=gate_order.tree_key(tree); rows=gate_order.latest_by_name(gate_order.rows(td),key)
    for p in Path(td).glob('gate-pending-*.json'):
        pending=json.loads(p.read_text())
        if pending.get('tree')==key and gate_order.TIERS.get(pending.get('tier'),0)<4: raise ValueError('cheap gate still pending')
    # Strict final gates cannot use tier skips/overrides as proof of cheap tiers.
    if any(gate_order.TIERS.get(r.get('tier'),0)<4 and r.get('rc') not in (0,None) for r in rows): raise ValueError('failed current-source gate')
    for tier in (1,2,3):
        if not any(gate_order.TIERS.get(r.get('tier'))==tier and r.get('rc')==0 and not r.get('skipped') and not r.get('override') for r in rows): raise ValueError('cheap tiers must pass first')

def available_memory_mb():
    return int(next(l.split()[1] for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith('MemAvailable:')))//1024

def independent_endpoints(config, lanes):
    """Non-secret endpoint/database identities from the operator's lane adapter."""
    selected={n:config['lanes'][n] for n in lanes}
    for field in ('api','web','database'):
        values=[selected[n][field] for n in lanes]
        if any(not isinstance(v,(str,int)) or isinstance(v,bool) or not str(v) for v in values) or len(set(values))!=len(lanes):
            raise ValueError('lanes share or lack endpoint/database identity')
    return selected

def stack_ready(root,lane,tree,sha):
    import early_audit
    cfg=early_audit.config(root);adapter=early_audit._adapter(root,cfg)
    check=getattr(adapter,'browser_stack_ready',None)
    if not callable(check) or check(str(lane),Path(tree),sha) is not True:
        raise ValueError('fully allocated exact-source browser stack/fixture health not ready')
    return True

def run(a):
    import base_cache,gate_compare
    td=Path(os.environ['DEBT_TURN_DIR']).resolve(); tree=Path(a.tree).resolve()
    if os.environ.get('DEBT_ITEM')!='final-gate': raise ValueError('final-gate only')
    if not re.fullmatch('[a-f0-9]{40}',a.sha): raise ValueError('full frozen commit required')
    base_cache.candidate_identity(tree,a.sha);check_cheap(tree,td)
    import early_audit
    overlap=early_audit.authorization(A,a.sha,tree,td)
    if not (A/'shared/deliberate-pause.json').exists() and not overlap: raise ValueError('audit must remain paused or sourcebound overlap authorized')
    files=Path(a.specs_file).read_text().splitlines()
    if len(files)!=len(set(files)) or not files: raise ValueError('duplicate/empty file selection')
    if any(not f.startswith(SPEC_ROOT) or '..' in Path(f).parts or not (tree/PROJ/f).is_file() for f in files): raise ValueError('select existing exact spec files')
    expected=census(json.loads(Path(a.list).read_text()),tree/PROJ)
    if not all(re.fullmatch('[a-z0-9-]+',step) for step in (a.step,a.parent_step)): raise ValueError('invalid step')
    run_dir=td/a.step
    if run_dir.exists(): raise ValueError('new step required; retained evidence cannot be overwritten')
    run_dir.mkdir()
    # Fresh browser-free collection verifies saved list against the exact current source.
    fresh=run_dir/'fresh-list.json'
    cmd='eval "$(bash '+shlex.quote(str(C/'lane.sh'))+' env '+shlex.quote(RUN_LANES[0])+')"\ncd '+shlex.quote(str(tree/PROJ))+'\nnode_modules/.bin/playwright test --config '+shlex.quote(PW+'/playwright.config.ts')+' --list --reporter=json '+shlex.join(files)
    with fresh.open('w') as out, (run_dir/'fresh-list.stderr').open('w') as err:
        r=subprocess.run(['bash','-c',cmd],stdout=out,stderr=err,timeout=120)
    if r.returncode or census(json.loads(fresh.read_text()),tree/PROJ)!=expected: raise ValueError('fresh list differs or failed')
    mem=available_memory_mb()
    if mem<6500: raise ValueError('insufficient memory for an independent final stack')
    count=min(2 if overlap else len(RUN_LANES),1+(mem-6500)//2200)
    if overlap and count!=2: raise ValueError('early overlap requires two admitted independent browser lanes')
    if overlap and early_audit.read(A/'shared/early-audit-overlap.json')['browser_lanes']!=list(RUN_LANES[:2]): raise ValueError('configured early/browser lanes differ')
    lanes=list(RUN_LANES[:count]); assigned,weights=shards(expected,files,lanes)
    reservation=json.loads((A/'shared/lane-reservations.json').read_text())['lanes']
    if not set(lanes)<=set(reservation): raise ValueError('selected lanes not campaign reserved')
    configs=independent_endpoints(json.loads(Path(os.environ.get('FINAL_BROWSER_LANE_CONFIG',str(A/'config/final-browser.json'))).read_text()),lanes)
    parent=JOB_PREFIX+a.parent_step+'.service'
    if overlap and early_audit.read(A/'shared/early-audit-overlap.json')['parent_unit']!=parent: raise ValueError('early overlap final parent mismatch')
    units={n:JOB_PREFIX+a.step+'-lane'+n+'.service' for n in lanes}
    lease={'owner':'final-gate','sha':a.sha,'tree':str(tree),'turn_dir':str(td),'parent_unit':parent,'lanes':units}
    if overlap: lease['readiness']={n:str(run_dir/('lane'+n+'-ready.json')) for n in lanes}
    with lease_lock():
        old=protected(A,json.loads((C/'state.json').read_text()))
        if old['protected'] or old['errors']: raise ValueError('existing final lane ownership must settle first')
        atomic(run_dir/'plan.json',dict(lease,endpoints=configs,files=assigned,weights=weights,mem_available_mb=mem,warmup_floor_mb=6500,extra_stack_reserve_mb=2200,expected_cases=len(expected),expected_pass=sum(v=='passed' for v in expected.values()),workers=1))
        prior=A/'shared/final-browser-leases.json'
        if prior.exists(): (run_dir/'previous-lease.json').write_bytes(prior.read_bytes())
        atomic(prior,lease)
        active=protected(A,json.loads((C/'state.json').read_text()))
        if active['errors'] or set(lanes)!=active['protected']: raise ValueError('lease admission failed: '+str(active['errors']))
    for n in lanes:
        base_cache.candidate_identity(tree,a.sha); check_cheap(tree,td)
        subprocess.run(['bash',str(C/'lane.sh'),'up',n,str(tree)],check=True,timeout=1800)
        if overlap:
            stack_ready(A,n,tree,a.sha)
            atomic(lease['readiness'][n],dict(sha=a.sha,tree=str(tree),lane=n,parent_unit=parent,unit=units[n],prepared_ts=time.time(),ready=True))
        spec=run_dir/('lane'+n+'.json');atomic(spec,assigned[n])
        script=run_dir/('lane'+n+'.sh')
        script.write_text('#!/bin/bash\nset -euo pipefail\ntrap '+shlex.quote('bash '+shlex.quote(str(C/'lane.sh'))+' down '+n)+' EXIT\nexec_args=()\npython3 '+shlex.quote(str(C/'final_browser.py'))+' shard --tree '+shlex.quote(str(tree))+' --sha '+a.sha+' --lane '+n+' --specs-file '+shlex.quote(str(spec))+' --out '+shlex.quote(str(run_dir/('lane'+n+'-results.json')))+'\n')
        subprocess.run(['bash',str(C/'job.sh'),a.step+'-lane'+n,str(script)],check=True,timeout=60)
    deadline=time.time()+10500
    while any(unit_state(u)!='inactive' for u in units.values()):
        if time.time()>deadline: raise ValueError('shard completion unknown/timeout; ownership retained')
        time.sleep(5)
    reports=[]
    for n in lanes:
        receipt=json.loads((td/'jobs'/(a.step+'-lane'+n+'.json')).read_text())
        if receipt.get('unit')!=units[n] or not Path(receipt['log']).read_text().rstrip().endswith('EXIT=0'): raise ValueError('shard job did not exit successfully')
        p=run_dir/('lane'+n+'-results.json'); meta=json.loads(Path(str(p)+'.meta.json').read_text())
        if meta.get('sha')!=a.sha or meta.get('fingerprint')!=base_cache.fingerprint('playwright',tree): raise ValueError('foreign-source/fixture shard')
        reports.append((normalize_results(gate_compare.load(p),tree/PROJ),meta))
    merged=union(expected,reports);base_cache.candidate_identity(tree,a.sha)
    base_cache.write_receipt(a.out,merged,{'sha':a.sha,'complete':True,'source':'mixed','lanes':lanes,'files':len(files),'cases':len(merged),'plan':str(run_dir/'plan.json')})
    return 0

def authorize_shard(root, state, tree, sha, lane):
    lease=protected(root,state)
    if lease['errors'] or lane not in lease['protected'] or os.environ.get('DEBT_ITEM')!='final-gate':
        raise ValueError('unowned shard lane')
    registered=json.loads((Path(root)/'shared/final-browser-leases.json').read_text())
    if registered['sha']!=sha or Path(registered['tree']).resolve()!=Path(tree).resolve():
        raise ValueError('shard source differs from owned frozen source')

def main():
    ap=argparse.ArgumentParser();sub=ap.add_subparsers(dest='cmd',required=True)
    p=sub.add_parser('authorize');p.add_argument('--lane',required=True)
    p=sub.add_parser('run')
    for key in ('tree','sha','list','specs-file','out','step','parent-step'):p.add_argument('--'+key,required=True)
    p=sub.add_parser('shard')
    for key in ('tree','sha','lane','specs-file','out'):p.add_argument('--'+key,required=True)
    a=ap.parse_args()
    try:
        if a.cmd=='authorize':
            st=json.loads((C/'state.json').read_text());leases=protected(A,st)
            return 0 if not leases['errors'] and a.lane in leases['protected'] and os.environ.get('DEBT_ITEM')=='final-gate' else 1
        if a.cmd=='run':return run(a)
        import base_cache
        st=json.loads((C/'state.json').read_text())
        authorize_shard(A,st,a.tree,a.sha,a.lane)
        args=argparse.Namespace(tree=a.tree,sha=a.sha,lane=a.lane,specs=json.loads(Path(a.specs_file).read_text()),out=a.out,item='final-gate',kind='playwright',workspace='',no_cache=False,lookup_only=False)
        return base_cache.resolve_candidate(args,print,lambda kind,tree,ws,files,lane:base_cache.run_playwright(tree,files,lane,print,'final-gate',prepare=False))[0]
    except (ValueError,OSError,KeyError,TypeError,AttributeError,subprocess.SubprocessError) as exc:
        print('final-browser: REFUSED '+str(exc),file=sys.stderr)
        if getattr(a,'out',None):
            import base_cache
            base_cache.write_receipt(a.out,{},dict(complete=False,source='invalid',note=str(exc)))
        return 1
if __name__=='__main__':sys.exit(main())
