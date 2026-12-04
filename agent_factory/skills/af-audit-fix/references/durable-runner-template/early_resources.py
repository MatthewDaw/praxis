"""Retire completed failed browser resources; never close a final-gate obligation."""
import contextlib,fcntl,hashlib,json,os,re,time
from pathlib import Path

def read(path):return json.loads(Path(path).read_text())
def atomic(path,value):
    path=Path(path);tmp=path.with_name(path.name+'.resources.tmp')
    with tmp.open('w') as f:f.write(json.dumps(value,indent=1)+'\n');f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)
    fd=os.open(path.parent,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
def seal(path):
    path=Path(path).resolve();body=path.read_bytes()
    if not body:raise ValueError('empty retirement evidence')
    return {'path':str(path),'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body)}
def continuation_hold(root):
    path=Path(root)/'shared/early-audit-overlap.json'
    if not path.exists():return False
    try:
        d=read(path)
        return d.get('phase')=='active' and ('browser_recovery_request' in d or d.get('browser_retirement',{}).get('phase') in ('prepared','retired'))
    except (OSError,ValueError,TypeError,AttributeError):return True

def retire(root,data,cfg,recovery_leases,*,campaign_locked=False):
    import early_audit,final_browser,base_cache,gate_compare
    root=Path(root);marker=root/'shared/early-audit-overlap.json'
    if not campaign_locked:raise ValueError('normal serialized campaign ownership required')
    d=early_audit.validate(root,data)
    browser=cfg['browser_lanes'];wanted=set(browser)
    if len(browser)!=2 or len(wanted)!=2:raise ValueError('exact two browser lanes required')
    if d.get('phase')!='active':raise ValueError('active early overlap required')
    pending=early_audit.obligation(root,d['sha'])
    if pending['status']=='done':return {'phase':'waiting','why':'legitimate final closure uses normal resume'}
    if d.get('browser_retirement',{}).get('phase')=='retired':return d['browser_retirement']
    lease_path=root/'shared/final-browser-leases.json';lease=read(lease_path)
    if any(lease.get(k)!=d[k] for k in ('sha','tree','turn_dir','parent_unit')) or set(lease.get('lanes',{}))!=wanted:raise ValueError('source-bound browser lease differs')
    td=Path(d['turn_dir']).resolve();jobs={}
    for path in (td/'jobs').glob('*.json'):
        row=read(path)
        if Path(row.get('turn_dir','')).resolve()!=td:raise ValueError('foreign browser job turn')
        if row.get('unit') in jobs:raise ValueError('duplicate browser job registration')
        jobs[row.get('unit')]=row
    units=[d['parent_unit'],*lease['lanes'].values()]
    if any(not re.fullmatch(re.escape(cfg['job_prefix'])+r'[a-z0-9-]+\.service',unit or '') for unit in jobs):raise ValueError('foreign final job unit')
    for unit in units:
        if unit not in jobs:raise ValueError('required browser job registration missing')
        if final_browser.unit_state(unit)!='inactive':return {'phase':'waiting','why':'final browser parent/children live or unknown'}
    # Recheck all registered jobs, and the current owner model, before allowing a lane handoff.
    for unit in jobs:
        if final_browser.unit_state(unit)!='inactive':raise ValueError('another final job remains live or unknown')
    state=read(root/cfg['campaign_dir']/'state.json');item=state['items']['final-gate']
    if any(t.get('outcome')=='running' for t in item.get('turns',[])):raise ValueError('final owner model still running')
    if item.get('turns') and item['turns'][-1].get('unit'):
        unit=item['turns'][-1]['unit'];unit=unit if unit.endswith('.service') else unit+'.service'
        if not unit.startswith(cfg['model_prefix']) or final_browser.unit_state(unit)!='inactive':raise ValueError('final owner model inactive state unknown')
    def log_for(unit):
        path=Path(jobs[unit]['log']).resolve()
        if not path.is_relative_to(td):raise ValueError('foreign browser log')
        match=re.search(r'\n?EXIT=(\d+)\s*$',path.read_text())
        if not match:raise ValueError('browser terminal receipt missing')
        return path,int(match.group(1))
    parent_log,parent_rc=log_for(d['parent_unit'])
    if parent_rc==0:return {'phase':'waiting','why':'successful browser uses normal final closure'}
    reconciled=None
    if d.get('browser_reconciliation'):
        import final_reconciliation
        reconciled=final_reconciliation.selected(root,d,cfg)
    ready=lease.get('readiness',{})
    if set(ready)!=wanted:raise ValueError('browser plan provenance missing')
    directories={Path(path).resolve().parent for path in ready.values()}
    if len(directories)!=1:raise ValueError('browser plan directories differ')
    directory=directories.pop()
    if not directory.is_relative_to(td):raise ValueError('foreign full browser plan')
    plan_path=directory/'plan.json';plan=read(plan_path);fresh_path=directory/'fresh-list.json'
    if any(plan.get(k)!=lease.get(k) for k in ('sha','tree','turn_dir','parent_unit','lanes')):raise ValueError('native browser plan differs')
    expected=final_browser.census(read(fresh_path));merged={};artifacts=[lease_path,plan_path,fresh_path,parent_log]
    if plan.get('expected_cases')!=len(expected) or set(plan.get('files',{}))!=wanted:raise ValueError('native complete census differs')
    files=[f for group in plan['files'].values() for f in group]
    if len(files)!=len(set(files)):raise ValueError('overlapping native browser files')
    fingerprint=base_cache.fingerprint('playwright',Path(d['tree']))
    if reconciled:artifacts.append(Path(d['browser_reconciliation']['path']))
    for lane,unit in lease['lanes'].items():
        if reconciled:unit=reconciled['reports'][lane]['unit']
        log,rc=log_for(unit)
        if rc:raise ValueError('browser collector did not finish successfully')
        report_path=Path(reconciled['reports'][lane]['report']['path']) if reconciled else directory/('lane'+lane+'-results.json');meta_path=Path(str(report_path)+'.meta.json');meta=read(meta_path)
        if meta.get('complete') is not True or meta.get('sha')!=d['sha'] or meta.get('fingerprint')!=fingerprint:raise ValueError('incomplete or foreign browser collector')
        report=gate_compare.load(report_path)
        for identity,status in report.items():
            if identity in merged or identity not in expected or status not in gate_compare.PASS|gate_compare.BAD|gate_compare.SKIP:raise ValueError('invalid disjoint full browser identities')
            if getattr(final_browser,'SPEC_ROOT','e2e/safety-net/specs/')+identity.split('::',1)[0] not in plan['files'][lane]:raise ValueError('browser identity outside native assigned file')
            merged[identity]=status
        artifacts.extend([log,report_path,meta_path])
    if set(merged)!=set(expected):raise ValueError('full browser collection incomplete')
    released=set()
    if d.get('browser_partial_releases'):
        import final_partial
        released=final_partial.released(root,d)
    stacks=cfg.get('browser_stack_units');gates=cfg.get('normal_gate_units')
    if not isinstance(stacks,dict) or set(stacks)!=wanted or not isinstance(gates,list):raise ValueError('explicit stack/gate census required')
    for unit in [*[unit for lane,unit in stacks.items() if lane not in released],*([] if released else gates)]:
        if final_browser.unit_state(unit)!='inactive':raise ValueError('browser stack or normal gate live/unknown')
    for lane in wanted-released:
        if (root/'lanes'/lane/'debt-saved').exists():raise ValueError('browser lane target restoration incomplete')
    leases=recovery_leases()
    if leases.get('errors') or set(leases.get('protected',leases.get('active',{})))&wanted:raise ValueError('foreign or unknown recovery ownership')
    reservations_path=root/'shared/lane-reservations.json';reservations=read(reservations_path);lanes=reservations['lanes']
    retirement=d.get('browser_retirement',{})
    if retirement.get('phase')!='prepared' and not (wanted-released)<=set(lanes):raise ValueError('expected browser reservations missing')
    if any(lanes[n].get('owner') not in ('debt','debt agents','debt-campaign','campaign') for n in browser if n in lanes):raise ValueError('foreign browser reservation owner')
    with contextlib.ExitStack() as stack:
        for name in ('final-browser-leases.lock','work.lock','land.lock'):
            lock=stack.enter_context((root/'shared'/name).open('a'));fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if read(reservations_path)!=reservations or read(marker)!=d:raise ValueError('browser ownership moved')
        if any(final_browser.unit_state(unit)!='inactive' for unit in [*units,*[unit for lane,unit in stacks.items() if lane not in released],*([] if released else gates)]):raise ValueError('browser/gate census moved')
        if not retirement:
            backup=root/'shared/deploy-backups'/('failed-browser-resources-'+str(time.time_ns()));backup.mkdir(parents=True)
            for name,path in [('marker.json',marker),('reservations.json',reservations_path),('lease.json',lease_path)]: (backup/name).write_bytes(path.read_bytes())
            retirement=dict(phase='prepared',sha=d['sha'],prepared_ts=time.time(),backup=str(backup),proof=[seal(path) for path in artifacts],full_cases=len(merged),failed_cases=sum(v in gate_compare.BAD for v in merged.values()),positive_skips=sum(expected[k]=='passed' and v in gate_compare.SKIP for k,v in merged.items()),required_final_pending=True)
            d['browser_retirement']=retirement;atomic(marker,d)
        # Remove only the retired browser lanes. Selected audit lane and every recovery reservation survive.
        atomic(reservations_path,dict(reservations,lanes={n:row for n,row in lanes.items() if n not in wanted}))
        retirement.update(phase='retired',retired_ts=time.time());d['browser_retirement']=retirement;atomic(marker,d)
        atomic(Path(retirement['backup'])/'retirement.json',retirement)
        with (root/'shared/ops-notes.md').open('a') as stream:stream.write('\nFAILED FINAL BROWSER RESOURCES RETIRED: only inactive/restored browser browser lanes released; complete failing census retained, required final gate remains pending. Selected audit lane and recovery owners preserved. Backup '+retirement['backup']+'; undo requires reconciled inactive owners, never restore over live work.\n')
    return retirement
