"""Published cheap final source admits isolation; complete final closure still owns publication."""
import argparse,inspect,subprocess,copy
from unittest.mock import patch

def check(value,why):
    if not value:raise AssertionError(why)

def producer():
    return dict(source_sha='b'*40,verified_source_sha='b'*40,source_dirty=False,production_ready=True,positive_characterization=True,
                producer_state='inactive',live_jobs=[],census_known=True,required_ids=['required-family'],obligation_catalog=['whole-family'],verified_obligations=['whole-family'])
def facts():
    return dict(validated=True,sha='a'*40,verified_source_sha='a'*40,parent_state='active',source_clean=True,published_ancestor=True,
                cheap_tiers_passed=True,required_queue_bound=True,registered_parent=True,publication_receipt_bound=True,allows_publication=False)
def sc_early_integration_isolation_before_full_final_closure(e):
    I=e.mod('integration_core');items={'final-gate':{'status':'running'},'merge-landing':{'status':'pending'}}
    # The old policy actually returns transition blockers, rather than failing
    # because a newly added optional argument did not exist.
    kwargs={'census_known':True}
    if 'early_snapshot'in inspect.signature(I.preparation_admission).parameters:kwargs['early_snapshot']=facts()
    check(not I.preparation_admission(items,[producer()],**kwargs),'valid published cheap snapshot still waits full final browser before isolated preparation')
    for key,value in [('validated',False),('verified_source_sha','c'*40),('parent_state','unknown'),('parent_state','inactive'),('source_clean',False),('published_ancestor',False),('cheap_tiers_passed',False),('required_queue_bound',False),('registered_parent',False),('publication_receipt_bound',False),('allows_publication',True)]:
        bad={**facts(),key:value};check(I.preparation_admission(items,[producer()],census_known=True,early_snapshot=bad),'invalid early snapshot admitted isolation: '+key)
    check(I.preparation_admission(items,[{**producer(),'producer_state':'active'}],census_known=True,early_snapshot=facts()),'live producer admitted on valid early snapshot')
    args=dict(census_known=True,owner_unit='integrator.service',expected_owner_unit='integrator.service',owner_state='active',aggregate_sha='c'*40,aggregate_verified=True,expected_tip='a'*40,observed_tip='a'*40,owner_pause=False,stamp=1000)
    for closed in [None,False,'unknown']:
        check(I.publication_plan({'phase':'fix'},{},**args,final_transition_closed=closed)=={'status':'waiting-full-final-closure'},'pending full final allowed publication at empty fix boundary')
    check(I.publication_plan({'phase':'fix'},{},**args,final_transition_closed=True)['status']=='ready','legitimately closed final cannot publish')

def sc_early_integration_reuses_actual_published_source_validator(e):
    I,E,F,G=(e.mod(n)for n in ['integration_core','early_audit','final_browser','gate_order']);kit=e.mod('replay_early_overlap_scenarios');root=e.tmp/'actual-published';cfg,adapter=kit.setup(root);repo=root/'repo.git'
    subprocess.run(['git','init','-q',str(repo)],check=True)
    def git(*args):return subprocess.check_output(['git','-C',str(repo),*args],text=True).strip()
    git('config','user.name','Replay');git('config','user.email','replay@example.test');(repo/'source').write_text('old');git('add','.');git('commit','-qm','old');old=git('rev-parse','HEAD');git('branch','debt/main');git('worktree','add','-qb','audit-fix-landing',str(root/'landing'),old);(repo/'source').write_text('candidate');git('add','.');git('commit','-qm','candidate');sha=git('rev-parse','HEAD');key=git('rev-parse','HEAD^{tree}');td=root/'turn'
    (td/'gate-timings.jsonl').write_text(''.join(__import__('json').dumps(dict(name=t,tier=t,tree=key,rc=0))+'\n'for t in ['typecheck','unit','debt']))
    args=argparse.Namespace(tree=str(repo),sha=sha,turn_dir=str(td),parent_step='parent',landing_from=old,debt_main_from=old)
    with patch.object(E,'_adapter',return_value=adapter):data=E.prepare(root,args)
    e.core.wj(td/'jobs/parent.json',dict(unit=data['parent_unit'],turn_dir=str(td)))
    before={p:p.read_bytes()for p in [root/'shared/early-audit-overlap.json',root/'shared/consolidation-queue.jsonl',td/'early-publication-receipt.json']}
    actual=I.read_published_preparation(root,lambda unit:'active');check(I.verified_early_snapshot(actual),'actual source/cheap receipts not accepted');check(all(p.read_bytes()==v for p,v in before.items()),'readiness validator mutated publication evidence')
    for state in ['unknown','inactive']:
        try:I.read_published_preparation(root,lambda unit:state)
        except ValueError:pass
        else:raise AssertionError('unknown/inactive final parent accepted')
    receipt=E.read(td/'early-publication-receipt.json');e.core.wj(td/'early-publication-receipt.json',{**receipt,'sha':'d'*40})
    try:I.read_published_preparation(root,lambda unit:'active')
    except ValueError:pass
    else:raise AssertionError('stale publication receipt accepted')
    e.core.wj(td/'early-publication-receipt.json',receipt);(repo/'source').write_text('dirty')
    try:I.read_published_preparation(root,lambda unit:'active')
    except (ValueError,RuntimeError):pass
    else:raise AssertionError('dirty/advanced final source accepted')

SCENARIOS=[sc_early_integration_isolation_before_full_final_closure,sc_early_integration_reuses_actual_published_source_validator]
