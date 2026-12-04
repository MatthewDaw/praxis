"""Source-only preparation is a pending split attempt, never a pass/candidate."""
import json
from pathlib import Path
from unittest.mock import patch


def sc_writer_preparation_same_attempt_and_mandatory_verification(e):
    w=e.mod('writer_preparation');E=e.mod('early_audit');p=e.pipeline(stream_sweep_failures=True)
    sha='a'*40;context=dict(phase='active',sha=sha);case='prepared-case'
    p.sh.mkdir(parents=True,exist_ok=True)
    e.core.wj(p.final_file,dict(mode='rounds',phase='sweep'))
    e.core.wj(p.sh/'writer-preparation-control.json',dict(enabled=True,sha=sha))
    e.core.wj(p.sh/'early-audit-overlap.json',context)
    e.core.wj(p.handoffs/(case+'.json'),dict(build=sha,case={'result':dict(build=sha,status='failed',evidence=[{'uri':'retained'}])}))
    p.save_lease(case,dict(state='running',attempts=2,preparation_only=True))
    turn=e.tmp/'preparation-turn';turn.mkdir()
    with patch.object(E,'work_hold',return_value=True),patch.object(E,'validate',return_value=context):
        assert p.source_preparation_allowed(case)
        assert p.writers_allowed(20000,0,True)>0
        lease=p.record_writer_preparation(case,turn,'refs/audit-wip/retained',['view.ts'],sha,100,200,1200)
        assert lease['state']=='prepared' and lease['attempts']==2 and lease['preparation']['verified'] is False
        assert not (p.candidates/(case+'.json')).exists()
        assert p.case_status(case,{}, {},lease,{})=='repairing'
        assert w.continuation(lease,1200) and w.model_budget(lease,1200)==1100
        try:p.start_prepared_continuation(case,1200)
        except ValueError:pass
        else:raise AssertionError('verification resumed over owned browser lane')
        e.core.wj(p.sh/'writer-preparation-control.json',dict(enabled=True,sha='b'*40))
        assert p.writers_allowed(20000,0,True)==0
    with patch.object(E,'work_hold',return_value=False):
        lease=p.start_prepared_continuation(case,1200)
        assert lease['attempts']==2 and lease['state']=='running' and lease['preparation']['phase']=='verifying'
    assert not w.continuation(lease,1200),'same preparation resumed twice'
    assert not w.eligible(dict(build=sha,case={'result':dict(build=sha,status='passed',evidence=[1])}),context)
    assert not w.eligible(dict(build=sha,case={'result':dict(build='b'*40,status='failed',evidence=[1])}),context)
    bad=dict(lease,preparation_only=True)
    try:w.complete(bad,turn,None,[],sha,0,1200,1200)
    except ValueError:pass
    else:raise AssertionError('preparation reset aggregate model time')


def sc_writer_preparation_hold_diagnostic(e):
    import os,time
    w=e.mod('writer_preparation');E=e.mod('efficiency');root=e.tmp/'prep-diagnostic';sh=root/'shared'
    (sh/'fix-handoff').mkdir(parents=True);(sh/'repair-leases').mkdir()
    now=time.time();sha='a'*40
    e.core.wj(sh/'early-audit-overlap.json',dict(phase='active',sha=sha))
    hand=sh/'fix-handoff/case.json'
    e.core.wj(hand,dict(build=sha,case={'result':dict(build=sha,status='failed',evidence=[1])}))
    os.utime(hand,(now-400,now-400));e.core.wj(sh/'repair-leases/case.json',dict(state='new',attempts=1,attempt_cap=2))
    rows=w.waits(root,now-3600,now);assert len(rows)==1 and rows[0]['waited_s']==400
    e.core.wj(sh/'writer-preparation-control.json',dict(enabled=True,sha=sha));assert not w.waits(root,now-3600,now)
    assert 'WRITER_PREPARATION_HOLD' in Path(E.__file__).read_text()

SCENARIOS=[sc_writer_preparation_same_attempt_and_mandatory_verification,sc_writer_preparation_hold_diagnostic]
