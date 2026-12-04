"""Explicit next-turn checker policy, selected from retained actual case history."""
import json,re
from pathlib import Path

def select(root,ids,cfg,unit,states):
    policy=cfg.get('checker_policy') or {}
    default=policy.get('default_model')
    if default is None:
        default='haiku' if unit.get('kind')=='api-loop' and not any(s.get('force_sonnet') for s in states) else cfg['model']
    if default not in ('haiku','sonnet','opus'):raise ValueError('unknown checker model policy')
    hard=[]
    for case in ids:
        path=Path(root)/'shared/repair-leases'/(case+'.json')
        try:history=json.loads(path.read_text())
        except (OSError,ValueError):continue
        if not isinstance(history,dict):continue
        try:
            if int(history.get('attempts') or 0)>=2 or int(history.get('converge_stops') or 0)>0 or int(history.get('auto_handson_turns') or 0)>0 or history.get('owner_hands_on') is True:hard.append(case)
        except (TypeError,ValueError):continue
    role=policy.get('hard_repeat_role');model=policy.get('hard_repeat_model','opus')
    if hard and role:
        if not isinstance(role,str) or not re.fullmatch('[a-z][a-z0-9-]*',role) or model not in ('sonnet','opus'):raise ValueError('invalid hard checker role/model')
        return dict(role=role,model=model,hard_cases=hard,reason='retained repeated repair/convergence history')
    return dict(role='audit-checker',model=default,hard_cases=[],reason='configured default checker model')


def launch_binding(selection,engine):
    """Use this SAME selected role for engine resolution, binds and wrapper.
    Call only when admitting a new turn; never replace an active claim.
    """
    role=selection['role'];chosen=engine.engine_for(role)
    readonly,writable=engine.sandbox_binds([role]) if chosen=='codex' else ([],[])
    return dict(selection,engine=chosen,readonly=readonly,writable=writable,wrapper=engine.wrap(role,chosen))
