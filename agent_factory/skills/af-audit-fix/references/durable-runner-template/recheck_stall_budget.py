"""Bound a recently active final-recheck turn by its canonical case estimates.

This affects only no-verdict scheduling time. It cannot create a verdict, change a
case, reset a stall or extend the supervisor's existing absolute turn deadline.
"""
import math

def seconds(base, remaining, units, assigned, started, reference, now, activity, deadline):
    fallback = base * len(remaining)
    try:
        numeric=(base,started,reference,now,activity,deadline)
        if any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in numeric):return fallback
        if not (base>0 and started<=reference<=now and started<=activity<=now and now-activity<=120 and now<deadline):return fallback
        wanted=set(remaining);all_ids=set(assigned)
        if not wanted or len(wanted)!=len(remaining) or not wanted<=all_ids or len(all_ids)!=len(assigned):return fallback
        estimates=[];covered=set();whole=0
        for unit in units:
            ids=unit['sub_checks'];estimate=unit['estimated_minutes']
            if not isinstance(ids,list)or not ids or len(set(ids))!=len(ids):return fallback
            if isinstance(estimate,bool)or not isinstance(estimate,(int,float))or not math.isfinite(estimate)or not 0<estimate<=60:return fallback
            selected=set(ids)&all_ids
            if not selected:continue
            if covered&selected:return fallback
            covered|=selected;whole+=estimate
            estimates.append(estimate*60*len(set(ids)&wanted)/len(ids))
        if covered!=all_ids:return fallback
        # Same hard runtime as supervisor.turn_minutes: ceil(estimate*1.5+4),8..25min.
        hard=min(25,max(8,math.ceil(whole*1.5+4)))*60
        proposed=max(fallback,sum(estimates))
        absolute=min(started+hard,deadline)
        return max(0,min(proposed,absolute-reference))
    except (KeyError,TypeError,ValueError,OverflowError):return fallback

def allowance(root,lane,configured,final,checkpoint,remaining,reference,now,base=360,
              control_path='shared/final-recheck-estimate-guard.json',
              inventory_path='inventory/inventory.units.json'):
    """Exact registered window adapter. Unknown contexts keep the normal baseline."""
    import hashlib,json,re
    from pathlib import Path
    fallback=base*len(remaining)
    try:
        root=Path(root);control=json.loads((root/control_path).read_text())
        created,expires=control['created'],control['expires']
        if any(isinstance(x,bool)or not isinstance(x,(int,float))or not math.isfinite(x)for x in(created,expires,now)):return fallback
        if not created<=now<expires<=created+7200:return fallback
        if (control.get('schema'),control.get('owner_authorized'),control.get('purpose'))!=(1,True,'bounded-canonical-case-estimate'):return fallback
        source=control['source'];assigned=checkpoint['case_ids'];run=configured['praxis']['run']
        if not isinstance(source,str)or not re.fullmatch('[a-f0-9]{40}',source):return fallback
        if lane not in control['lanes']or final.get('phase')!='sweep'or final.get('round')not in control['rounds']or final.get('tip')!=source or configured.get('build')!=source:return fallback
        if checkpoint.get('state')!='running'or not set(assigned)<=set(final['windows'].get(str(lane),[]))or not set(assigned)<=set(configured['cases']):return fallback
        registered=(final.get('run')==run and final.get('registered')is True)or any(x.get('registered')is True and x.get('lane')==lane and x.get('run')==run and set(assigned)<=set(x.get('ids',[]))for x in final.get('aux_runs',[]))
        if not registered:return fallback
        turn=Path(checkpoint['last_turn']);parent=root/'lanes'/str(lane)/'turns'
        if turn.is_symlink()or not turn.name.isdigit()or turn.resolve().parent!=parent.resolve():return fallback
        assignment=json.loads((turn/'assignment.json').read_text())
        if assignment.get('build')!=source or assignment.get('run')!=run or assignment.get('lane')!=lane or set(assignment.get('case_ids',[]))!=set(assigned):return fallback
        raw=(root/inventory_path).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=control['inventory_sha256']:return fallback
        units=json.loads(raw)['units'];wanted=set(checkpoint.get('unit_ids')or[checkpoint.get('unit_id')]);selected=[u for u in units if u['unit_id']in wanted]
        if {u['unit_id']for u in selected}!=wanted:return fallback
        events=turn/'events.jsonl'
        if events.is_symlink()or not events.is_file():return fallback
        return seconds(base,remaining,selected,assigned,checkpoint['last_started'],reference,now,events.stat().st_mtime,expires)
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return fallback
