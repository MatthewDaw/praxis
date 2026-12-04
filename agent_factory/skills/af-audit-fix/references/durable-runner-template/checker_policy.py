"""Explicit next-turn checker policy, selected from retained actual case history."""
import json,re,math
from pathlib import Path

def _number(value):
    try:
        if isinstance(value,bool):return 0
        value=float(value)
        return value if math.isfinite(value) else 0
    except (ValueError,TypeError):return 0

def history_reasons(history):
    """Retained failed-attempt and explicit strong-model owner history only."""
    reasons=[]
    for field,minimum in [('attempts',2),('converge_stops',1),('auto_handson_turns',1)]:
        if _number(history.get(field))>=minimum:reasons.append(field)
    if history.get('owner_hands_on') is True:reasons.append('owner_hands_on')
    if _number(history.get('extra_opus_attempt'))>0:reasons.append('extra_opus_attempt')
    if history.get('converge') is True:
        if _number(history.get('handson_released'))>0:reasons.append('handson_released')
        signatures=history.get('fail_sigs')
        if isinstance(signatures,list) and any(isinstance(sig,str) and sig.strip() for sig in signatures):reasons.append('converge_fail_sigs')
    return reasons

def select(root,ids,cfg,unit,states):
    policy=cfg.get('checker_policy') or {}
    default=policy.get('default_model')
    if default is None:
        default='haiku' if unit.get('kind')=='api-loop' and not any(s.get('force_sonnet') for s in states) else cfg['model']
    if default not in ('haiku','sonnet','opus'):raise ValueError('unknown checker model policy')
    hard=[];evidence={}
    for case in ids:
        path=Path(root)/'shared/repair-leases'/(case+'.json')
        try:history=json.loads(path.read_text())
        except (OSError,ValueError):continue
        if not isinstance(history,dict):continue
        reasons=history_reasons(history)
        if reasons:hard.append(case);evidence[case]=reasons
    role=policy.get('hard_repeat_role');model=policy.get('hard_repeat_model','opus')
    if hard and role:
        if not isinstance(role,str) or not re.fullmatch('[a-z][a-z0-9-]*',role) or model not in ('sonnet','opus'):raise ValueError('invalid hard checker role/model')
        return dict(role=role,model=model,hard_cases=hard,history_reasons=evidence,reason='retained repeated repair/convergence history')
    return dict(role='audit-checker',model=default,hard_cases=[],reason='configured default checker model')


def launch_binding(selection,engine):
    """Use this SAME selected role for engine resolution, binds and wrapper.
    Call only when admitting a new turn; never replace an active claim.
    """
    role=selection['role'];chosen=engine.engine_for(role)
    readonly,writable=engine.sandbox_binds([role]) if chosen=='codex' else ([],[])
    return dict(selection,engine=chosen,readonly=readonly,writable=writable,wrapper=engine.wrap(role,chosen))
