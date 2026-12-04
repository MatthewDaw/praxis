"""Exact-source pending final gate overlaps one isolated normal audit lane; no host units."""
import argparse,fcntl,json,subprocess,types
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
        root=e.tmp/mode;cfg,adapter=setup(root);td=root/'turn';launched=[False]
        args=argparse.Namespace(tree=str(root/'tree'),sha=sha,turn_dir=str(td),parent_step='parent',landing_from=None)
        def run(cmd,**kw):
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

SCENARIOS=[sc_early_overlap_normal_tick_activation,sc_early_overlap_real_attached_publication,sc_early_overlap_shared_holds_and_driver_hook]
