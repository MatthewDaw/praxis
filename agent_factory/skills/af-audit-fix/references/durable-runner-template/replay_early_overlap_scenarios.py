"""Exact-source pending final gate overlaps one isolated normal audit lane; no host units."""
import argparse,fcntl,json,subprocess,types,tempfile
from pathlib import Path
from unittest.mock import patch

def setup(root):
    root.mkdir(parents=True,exist_ok=True)
    for name in ('shared','config','campaign','turn/jobs'):(root/name).mkdir(parents=True,exist_ok=True)
    cfg=dict(repo='repo.git',landing_tree='landing',landing_ref='audit-fix-landing',debt_ref='debt/main',campaign_dir='campaign',job_prefix='debt-job-final-gate-',audit_unit='audit-early7.service',adapter='explicit_site_adapter',browser_lanes=['4','5'],audit_lane='7',repair_lane='4',recheck_lanes=['2','3','5','7'],publication_locks=['work.lock','landing.lock','landing-tree.lock','recheck-2.lock','recheck-3.lock','recheck-5.lock','recheck-7.lock'],audit_idle_units=['audit-early7.service','audit-lane7.service','audit-supervisor7.service'])
    def put(path,data):(root/path).write_text(json.dumps(data))
    put('config/early-audit.json',cfg);put('shared/deliberate-pause.json',{'why':'owner'});put('shared/lane-reservations.json',{'lanes':{n:{'owner':'debt agents'} for n in ('2','3','4','5','7')}});put('shared/final-pass.json',{'mode':'rounds','phase':'fix','windows':{}});put('campaign/state.json',{'items':{'final-gate':{'kind':'final-gate','branch':'debt/main','status':'waiting-gates','turns':[{'dir':str(root/'turn')}]}}});(root/'shared/consolidation-queue.jsonl').write_text('')
    adapter=types.SimpleNamespace(recovery_leases=lambda:{'active':{'2':{},'3':{}},'errors':[]},prepare_audit_trees=lambda *args:(True,'exact normal audit trees'),repair_only=lambda:True,publication_idle=lambda:True,audit_worker_argv=lambda lane:['normal-recheck','--lane',lane])
    return cfg,adapter

def sc_early_overlap_normal_tick_activation(e):
    E,F,bc,go=(e.mod(n) for n in ('early_audit','final_browser','base_cache','gate_order'));sha='a'*40
    for mode in ('good','source','third-browser','memory','unknown-lane','queue-loss','cheap-failed','warming','partial-warm'):
        root=e.tmp/mode;cfg,adapter=setup(root);td=root/'turn';launched=[False];commands=[]
        args=argparse.Namespace(tree=str(root/'tree'),sha=sha,turn_dir=str(td),parent_step='parent',landing_from=None)
        def run(cmd,**kw):
            commands.append(cmd)
            if cmd[0]=='systemd-run':launched[0]=True
            return subprocess.CompletedProcess(cmd,0,'','')
        def state(unit):
            if unit in cfg['audit_idle_units']:
                return ('active' if launched[0] else 'inactive') if mode!='unknown-lane' else 'unknown'
            return 'active'
        with patch.object(E,'_adapter',return_value=adapter),patch.object(E,'git',return_value=sha),patch.object(bc,'candidate_identity',return_value=sha),patch.object(go,'tree_key',return_value='key'),patch.object(F,'check_cheap'),patch.object(E.subprocess,'run',side_effect=run),patch.object(F,'unit_state',side_effect=state),patch.object(F,'available_memory_mb',return_value=6000 if mode=='memory' else 14000):
            data=E.prepare(root,args);assert E.obligation(root,sha)['status']=='running'
            lease={k:data[k] for k in ('sha','tree','turn_dir','parent_unit')};lease.update(owner='final-gate',lanes={n:'debt-job-final-gate-shard'+n+'.service' for n in cfg['browser_lanes']})
            if mode=='source':lease['sha']='b'*40
            if mode=='third-browser':lease['lanes']['7']='debt-job-final-gate-shard7.service'
            lease['readiness']={n:str(td/('ready'+n+'.json')) for n in lease['lanes']}
            for n,path in lease['readiness'].items():e.core.wj(Path(path),dict(sha=sha,tree=data['tree'],lane=n,parent_unit=data['parent_unit'],unit=lease['lanes'][n],ready=True,prepared_ts=1))
            if mode=='warming':lease.pop('readiness')
            e.core.wj(root/'shared/final-browser-leases.json',lease)
            for n,unit in enumerate([data['parent_unit'],*lease['lanes'].values()]):e.core.wj(td/'jobs'/f'{n}.json',{'unit':unit,'turn_dir':str(td)})
            if mode=='queue-loss':(root/'shared/consolidation-queue.jsonl').write_text('')
            before=(root/'shared/lane-reservations.json').read_bytes()
            with patch.object(F,'stack_ready',side_effect=ValueError('partial warming') if mode=='partial-warm' else None),patch.object(F,'protected',return_value={'protected':{'4','5'},'errors':[]}),patch.object(F,'check_cheap',side_effect=ValueError('cheap failed') if mode=='cheap-failed' else None):
                with (root/'campaign/campaign.lock').open('a') as held:
                    fcntl.flock(held,fcntl.LOCK_EX);out=E.drive(root,campaign_locked=True)
            if mode=='good':
                assert out['phase']=='active' and launched[0] and not (root/'shared/deliberate-pause.json').exists(),out
                assert any('MemoryMax=4G' in cmd for cmd in commands if cmd[0]=='systemd-run'), 'cold checkout/provisioning needs the normal bounded 4G worker budget'
                assert set(E.read(root/'shared/lane-reservations.json')['lanes'])=={'2','3','4','5'}
                assert E.work_hold(root),'writers/gates lost repair-stack hold'
                assert E.read(root/'shared/reverify-held.json')['resample_carried']==0
                with patch.object(F,'unit_state',return_value='unknown'):assert E.drive(root)['phase']=='not-ready','unknown liveworker falsely active'
                res=E.read(root/'shared/lane-reservations.json');res['lanes'].pop('4');e.core.wj(root/'shared/lane-reservations.json',res);E.release(root);assert not E.work_hold(root)
            else:
                assert out['phase']=='not-ready' and not launched[0] and (root/'shared/deliberate-pause.json').exists(),(mode,out)
                assert (root/'shared/lane-reservations.json').read_bytes()==before
    root=e.tmp/'malformed';cfg,_=setup(root)
    with patch.object(E,'activate',side_effect=AssertionError('unknown marker activated')):
        assert E.drive(root) is None
        (root/'shared/early-audit-overlap.json').write_text('{');assert E.drive(root)['phase']=='not-ready'
    assert E.work_hold(root) and E.protected(root,False)['errors']

def sc_early_overlap_real_attached_publication(e):
    E,F,bc=(e.mod(n) for n in ('early_audit','final_browser','base_cache'));root=e.tmp/'publisher';cfg,adapter=setup(root);repo=root/'repo.git'
    subprocess.run(['git','init','-q',str(repo)],check=True)
    def git(*args):return subprocess.check_output(['git','-C',str(repo),*args],text=True).strip()
    git('config','user.name','Replay');git('config','user.email','replay@local');(repo/'f').write_text('old');git('add','f');git('commit','-qm','old');old=git('rev-parse','HEAD');git('branch','debt/main');git('worktree','add','-qb','audit-fix-landing',str(root/'landing'),old)
    (repo/'f').write_text('new');git('add','f');git('commit','-qm','candidate');new=git('rev-parse','HEAD');td=root/'turn'
    args=argparse.Namespace(tree=str(repo),sha=new,turn_dir=str(td),parent_step='parent',landing_from=old,debt_main_from=old)
    with patch.object(E,'_adapter',return_value=adapter),patch.object(F,'check_cheap'):
        data=E.prepare(root,args)
        assert git('rev-parse','audit-fix-landing')==new and git('rev-parse','debt/main')==new
        assert (root/'landing/f').read_text()=='new' and not subprocess.check_output(['git','-C',str(root/'landing'),'status','--porcelain'],text=True)
        assert E.obligation(root,new)['status']=='running' and E.read(td/'early-publication-receipt.json')['pending_full_gate'] is True
        try:E.publish(root,args,data)
        except ValueError:pass
        else:raise AssertionError('stale publication CAS accepted')


def sc_early_overlap_shared_holds_and_driver_hook(e):
    E,F,K=(e.mod(n) for n in ('early_audit','final_browser','campaign_core'))
    root=e.tmp/'driver';cfg,_=setup(root);(root/'shared/early-audit-overlap.json').write_text('{')
    calls=[]
    with patch.object(E,'drive',return_value={'phase':'not-ready','why':'both actual shards must be active'}):
        state={};assert K.drive_early_overlap(root,state,serialized=True)[1];assert not K.drive_early_overlap(root,state,serialized=True)[1]
        try:K.drive_early_overlap(root,state,serialized=False)
        except ValueError:pass
        else:raise AssertionError('automatic activation lacked normal driver serialization')
    p=e.pipeline(stream_sweep_failures=True)
    with patch.object(E,'work_hold',return_value=True):
        assert p.writers_allowed(20000,0,True)==0,'early repair-stack ownership allowed writer start'
        fp=e.fake();g=e.mod('landing_gate').Gate(fp.root,fp.gate_cfg,fp.pipeline_cfg)
        assert g.stream_sweep_admission('case')[0] is False
    with patch.object(F,'protected',return_value={'protected':{'4','5'},'errors':[]}),patch.object(E,'protected',return_value={'protected':{'7'},'errors':[]}):assert set(K.final_browser_lane_holders(root,{},lambda unit:'active'))=={'4','5','7'}
    assert not all(ok for _,ok in K.resume_checks({'early_audit_errors':['unknown']}))

def sc_worker_memory_cap(e):
    W,E=e.mod("worker_memory"),e.mod("efficiency")
    def assert_check(value,reason):
        assert value,reason
    declaration=dict(unit='audit-early7.service',sha='a'*40,started=1000)
    show='Id=audit-early7.service\nActiveState=active\nMemoryCurrent=943611904\nMemoryMax=943718400\n'
    status='git -C /project/repo.git worktree add -q --detach /project/recheck/source source'
    row=W.parse_observation(show,status,declaration,1100,9000)
    assert_check(row and row['task']=='checkout','actual cold checkout not recognized')
    data=dict(turns=[],chunks=[],ledger=[],logs=[],capacity=[],engine=[],lanes={},worker_memory=[row])
    assert_check(any('WORKER_MEMORY_CAP' in f for f in E.analyze(data,3600,1101)['flags']),'capped cold setup not flagged')
    assert_check(len(W.capped([row,row],0,1101))==1,'worker observations counted twice')
    for changes in [dict(active=False),dict(task=None),dict(memory_current=100),dict(memory_max=2**63),dict(host_mb=6499),dict(elapsed_s=59),dict(ts=1200),dict(unit='bad unit')]:
        assert_check(not W.capped([dict(row,**changes)],0,1101),'inactive/unmeasured/uncapped/low-host/young/future/invalid worker flagged')
    assert_check(not W.parse_observation(show.replace('audit-early7.service','foreign.service'),status,declaration,1100,9000),'foreign unit accepted')
    assert_check(W.parse_observation(show,'normal-browser',declaration,1100,9000)['task'] is None,'browser mislabeled cold setup')
    assert_check(not W.parse_observation(show.replace('943718400','infinity'),status,declaration,1100,9000),'unbounded worker accepted')
    copy=W.parse_observation(show,'cp -a /source/node_modules /target/node_modules',declaration,1100,0)
    assert_check(len(W.dependency_copies([copy,copy],0,1101))==1,'actual full module copy missed or counted twice')
    data['worker_memory']=[copy]
    assert_check(any('DEPENDENCY_COPY' in f for f in E.analyze(data,3600,1101)['flags']),'full module copy not flagged')
    assert_check(not W.dependency_copies([dict(copy,task=None)],0,1101),'hardlink or unrelated copy flagged')


def sc_cold_prepare_sparse_hardlinks(e):
    import tempfile
    C=e.mod("cold_prepare")
    with tempfile.TemporaryDirectory() as t:
     root=Path(t);repo=root/'repo';repo.mkdir()
     def git(*args):return subprocess.check_output(['git','-C',str(repo),*args],text=True).strip()
     git('init','-q');git('config','user.name','Test');git('config','user.email','test@local')
     (repo/'project').mkdir();(repo/'project/package-lock.json').write_text('{}');(repo/'project/app').mkdir();(repo/'project/app/index.ts').write_text('export {}')
     (repo/'unrelated').mkdir();(repo/'unrelated/large.bin').write_bytes(b'retained source not needed by cold stack');(repo/'.gitignore').write_text('node_modules/\n');git('add','.');git('commit','-qm','source');sha=git('rev-parse','HEAD')
     source=repo/'project';nm=source/'node_modules';nm.mkdir();(nm/'package.js').write_text('installed');(nm/'.audit-deps-lock').write_text(git('hash-object','project/package-lock.json'))
     nested=source/'app/node_modules';nested.mkdir();(nested/'workspace.js').write_text('installed nested')
     target=root/'prepared';C.checkout(repo,target,sha,'project')
     assert (target/'project/app/index.ts').read_text()=='export {}' and not (target/'unrelated').exists(),'cold checkout materialized foreign project'
     assert C.link_dependencies(source,target/'project')==2
     assert (target/'project/node_modules/package.js').stat().st_ino==(nm/'package.js').stat().st_ino,'full dependency copy happened'
     assert (target/'project/app/node_modules/workspace.js').stat().st_ino==(nested/'workspace.js').stat().st_ino
     assert not git('status','--porcelain'),'source content changed'
     C.checkout(repo,target,sha,'project')
     try:C.link_dependencies(source,target/'project')
     except ValueError:pass
     else:raise AssertionError('partial dependency tree silently overwritten')
     target2=root/'mismatch';C.checkout(repo,target2,sha,'project');(nm/'.audit-deps-lock').write_text('wrong')
     try:C.link_dependencies(source,target2/'project')
     except ValueError:pass
     else:raise AssertionError('mismatched installed dependencies accepted')
     assert not (target2/'project/node_modules').exists(),'failed provenance wrote dependencies'
     (nm/'.audit-deps-lock').write_text(git('hash-object','project/package-lock.json'));(nm/'.audit-deps-lock').rename(nm/'.debt-canon-lock')
     target3=root/'canonical';C.checkout(repo,target3,sha,'project');assert C.link_dependencies(source,target3/'project')==2,'canonical installed lock receipt refused'
     assert (target3/'project/node_modules/package.js').stat().st_ino==(nm/'package.js').stat().st_ino


def sc_early_failed_resources(e):
    R,E,F,B,G=(e.mod(n) for n in ('early_resources','early_audit','final_browser','base_cache','gate_compare'))
    sha='a'*40

    def scenario(bad=None):
     with tempfile.TemporaryDirectory() as temp:
      root=Path(temp);sh=root/'shared';sh.mkdir();td=root/'turn';(td/'jobs').mkdir(parents=True);run=td/'full';run.mkdir();(root/'campaign').mkdir();(sh/'ops-notes.md').write_text('')
      def put(p,d):p.write_text(json.dumps(d))
      units={'4':'job-final-four.service','5':'job-final-five.service'};parent='job-final-parent.service'
      d=dict(phase='active',sha=sha,tree=str(root/'tree'),turn_dir=str(td),parent_unit=parent,audit_unit='audit-early7.service')
      put(sh/'early-audit-overlap.json',d);queue=dict(id='debt-final-gate-'+sha,required=True,status='running',sha=sha,evidence=[]);(sh/'consolidation-queue.jsonl').write_text(json.dumps(queue)+'\n')
      reservations={'lanes':{n:{'owner':'debt agents'} for n in ['2','3','4','5','8']}};put(sh/'lane-reservations.json',reservations)
      lease=dict(d,owner='final-gate',lanes=units,readiness={n:str(run/('lane'+n+'-ready.json')) for n in units});put(sh/'final-browser-leases.json',lease)
      for i,unit in enumerate([parent,*units.values()]):
       log=td/(str(i)+'.log');log.write_text('actual collection\nEXIT='+('1' if unit==parent else '0')+'\n');put(td/'jobs'/(str(i)+'.json'),dict(unit=unit,turn_dir=str(td),log=str(log)))
      put(root/'campaign/state.json',{'items':{'final-gate':{'turns':[{'unit':'owner-final-1','outcome':'waiting'}]}}})
      listed={'suites':[{'title':'','specs':[{'file':name,'title':'case','tests':[{'projectName':'desktop','expectedStatus':'passed'}]} for name in ['a.spec.ts','b.spec.ts']]}]};put(run/'fresh-list.json',listed);expected=F.census(listed)
      plan={k:lease[k] for k in ('sha','tree','turn_dir','parent_unit','lanes')};plan.update(files={'4':['e2e/safety-net/specs/a.spec.ts'],'5':['e2e/safety-net/specs/b.spec.ts']},expected_cases=2);put(run/'plan.json',plan)
      for n,key in zip(units,expected):
       p=run/('lane'+n+'-results.json');put(p,{key:'passed' if n=='4' else 'failed'});put(Path(str(p)+'.meta.json'),dict(sha=sha,fingerprint='fingerprint',complete=True))
      cfg=dict(browser_lanes=['4','5'],campaign_dir='campaign',job_prefix='job-final-',model_prefix='owner-final-',browser_stack_units={'4':'audit-lane4.service','5':'audit-lane5.service'},normal_gate_units=['audit-gate.service'])
      def state(unit):return 'active' if bad=='live-parent' and unit==parent or bad=='live-child' and unit==units['5'] else 'unknown' if bad=='unknown' and unit==parent else 'active' if bad=='live-stack' and unit=='audit-lane4.service' else 'inactive'
      if bad=='missing':(run/'lane5-results.json').write_text('{}')
      if bad=='foreign-meta':put(run/'lane5-results.json.meta.json',dict(sha='b'*40,fingerprint='fingerprint',complete=True))
      if bad=='partial':put(run/'lane5-results.json.meta.json',dict(sha=sha,fingerprint='fingerprint',complete=False))
      if bad=='model':put(root/'campaign/state.json',{'items':{'final-gate':{'turns':[{'unit':'owner-final-1','outcome':'running'}]}}})
      if bad=='positive-skip':
       key=list(expected)[1];put(run/'lane5-results.json',{key:'skipped'})
      if bad=='no-terminal':(td/'0.log').write_text('still no terminal receipt')
      if bad=='restoration':(root/'lanes/4/debt-saved').mkdir(parents=True)
      if bad=='foreign-reservation':reservations['lanes']['4']['owner']='foreign';put(sh/'lane-reservations.json',reservations)
      before=(sh/'lane-reservations.json').read_bytes();qbefore=(sh/'consolidation-queue.jsonl').read_bytes()
      with patch.object(E,'validate',return_value=d),patch.object(F,'unit_state',side_effect=state),patch.object(B,'fingerprint',return_value='fingerprint'):
       try:out=R.retire(root,d,cfg,lambda:{'active':{'2':{},'3':{}},'protected':{'2','3'},'errors':[]},campaign_locked=True)
       except (OSError,ValueError,KeyError):
        assert bad not in (None,'positive-skip'),bad;assert (sh/'lane-reservations.json').read_bytes()==before;return
      assert (sh/'consolidation-queue.jsonl').read_bytes()==qbefore,'required final gate changed'
      if bad in ('live-parent','live-child','unknown'):
       assert out['phase']=='waiting' and (sh/'lane-reservations.json').read_bytes()==before;return
      assert bad in (None,'positive-skip'),bad
      assert out['phase']=='retired' and out['full_cases']==2 and out['required_final_pending'] is True
      assert set(R.read(sh/'lane-reservations.json')['lanes'])=={'2','3','8'}
      assert R.read(sh/'early-audit-overlap.json')['phase']=='active' and R.continuation_hold(root)
      assert not e.mod('campaign_core').final_continuation_allowed(root),'retired final owner can reclaim lanes/resume'
      assert out['positive_skips']==(1 if bad=='positive-skip' else 0),'positive skip hidden'
    for bad in [None,'positive-skip','live-parent','live-child','unknown','live-stack','missing','foreign-meta','partial','model','no-terminal','restoration','foreign-reservation']:scenario(bad)

def sc_early_cheap_failure_separation(e):
    F,G=(e.mod(n) for n in ('final_browser','gate_order'))
    with tempfile.TemporaryDirectory() as temp:
     root=Path(temp);rows=[{'tier':tier,'rc':0} for tier in ('typecheck','unit','debt')]+[{'tier':'browser','rc':1}]
     with patch.object(G,'tree_key',return_value='key'),patch.object(G,'rows',return_value=[]),patch.object(G,'latest_by_name',return_value=rows):
      F.check_cheap(root,root)
      for tier in ['typecheck','unit','debt']:
       for row in rows:
        if row['tier']==tier:row['rc']=1
       try:F.check_cheap(root,root)
       except ValueError:pass
       else:raise AssertionError('cheap failure ignored')
       for row in rows:
        if row['tier']==tier:row['rc']=0

def sc_early_stream_accepted_results(e):
    S,E=(e.mod(n) for n in ('early_stream','early_audit'))
    with tempfile.TemporaryDirectory() as temp:
     root=Path(temp);(root/'shared').mkdir();p=root/'shared/early-audit-overlap.json'
     with patch.object(E,'validate') as valid,patch.object(E,'config',return_value={'result_sync_argv':['normal-sync','--final-sync']}),patch.object(S.subprocess,'run') as run:
      assert not S.once(root);assert not run.called
      p.write_text(json.dumps({'phase':'released'}));assert not S.once(root);assert not run.called
      p.write_text(json.dumps({'phase':'active'}));assert S.once(root);valid.assert_called_once_with(root,{'phase':'active'},source=False)
      assert run.call_args.args[0]==['normal-sync','--final-sync'];assert run.call_args.kwargs['timeout']==300
      valid.side_effect=ValueError('source obligation missing');run.reset_mock()
      try:S.once(root)
      except ValueError:pass
      else:raise AssertionError('invalid source streamed')
      assert not run.called


def sc_checker_history_role_admission(e):
    P=e.mod('checker_policy')
    with tempfile.TemporaryDirectory() as temp:
     root=Path(temp);(root/'shared/repair-leases').mkdir(parents=True);cfg={'model':'sonnet','checker_policy':{'default_model':'sonnet','hard_repeat_role':'audit-checker-hard','hard_repeat_model':'opus'}}
     assert P.select(root,['C'],cfg,{'kind':'api-loop'},[])['model']=='sonnet'
     p=root/'shared/repair-leases/C.json';p.write_text(json.dumps({'attempts':1,'converge':True}));assert P.select(root,['C'],cfg,{},[])['role']=='audit-checker'
     for history in [{'attempts':2},{'converge_stops':1},{'auto_handson_turns':1},{'owner_hands_on':True}]:
      p.write_text(json.dumps(history));result=P.select(root,['C'],cfg,{},[]);assert result['role']=='audit-checker-hard' and result['model']=='opus' and result['hard_cases']==['C']
     p.write_text('{');assert P.select(root,['C'],cfg,{},[])['role']=='audit-checker'
     assert P.select(root,['C'],{'model':'sonnet'},{'kind':'api-loop'},[])['model']=='haiku','unconfigured legacy policy changed'
     assert P.select(root,['C'],{'model':'sonnet'},{'kind':'api-loop'},[{'force_sonnet':True}])['model']=='sonnet'
    calls=[]
    engine=types.SimpleNamespace(engine_for=lambda role:calls.append(('resolve',role)) or 'codex',sandbox_binds=lambda roles:(calls.append(('bind',roles)) or (['ro'],['rw'])),wrap=lambda role,chosen:calls.append(('wrap',role,chosen)) or ['wrapper','--role',role])
    plan=P.launch_binding({'role':'audit-checker-hard','model':'opus'},engine)
    assert calls==[('resolve','audit-checker-hard'),('bind',['audit-checker-hard']),('wrap','audit-checker-hard','codex')],calls
    assert plan['engine']=='codex' and plan['model']=='opus' and plan['readonly']==['ro'] and plan['writable']==['rw']



def sc_final_recovery_owned_missing_only_protocol(e):
    import io,unittest
    e.mod('final_recovery');tests=e.mod('test_final_recovery');output=io.StringIO()
    result=unittest.TextTestRunner(stream=output,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.RecoveryTests))
    assert result.testsRun==6 and result.wasSuccessful(),output.getvalue()



def sc_final_reconciliation_failed_native_lineage(e):
    for name in ('unit_content','final_reconciliation','early_resources','early_audit','final_browser','base_cache','gate_compare'):e.mod(name)
    # Concrete two-file Git-independent native census: complete recovery plus
    # positive-skip retention and live/unknown/partial/foreign/tamper refusals.
    e.mod('test_final_reconciliation')



def sc_browser_worker_oom_verified_diagnosis(e):
    for name in ('unit_content','worker_memory','efficiency'):e.mod(name)
    e.mod('test_worker_oom')


def sc_checker_retained_explicit_strong_history(e):
    e.mod('checker_policy');e.mod('test_checker_history')


def sc_settled_shard_and_recovery_ownership(e):
    for name in ('unit_content','early_audit','base_cache','gate_compare','final_browser','early_resources','final_partial','settled_lane','efficiency'):e.mod(name)
    e.mod('test_recovery_protection');e.mod('test_final_partial')

SCENARIOS=[sc_settled_shard_and_recovery_ownership,sc_checker_retained_explicit_strong_history,sc_browser_worker_oom_verified_diagnosis,sc_final_reconciliation_failed_native_lineage,sc_final_recovery_owned_missing_only_protocol,sc_checker_history_role_admission,sc_early_failed_resources,sc_early_cheap_failure_separation,sc_early_stream_accepted_results,sc_cold_prepare_sparse_hardlinks,sc_worker_memory_cap,sc_early_overlap_normal_tick_activation,sc_early_overlap_real_attached_publication,sc_early_overlap_shared_holds_and_driver_hook]
