"""Plan a single reviewed aggregate and atomically transfer its idle source leases.
Host adapters prove clean exact sources, inactive jobs and acquire every lane lock.
No source, queue, publication or completion writes occur in this module.
"""
import copy,re


def select(states, areas, leader):
    if not areas or len(areas)!=len(set(areas)) or leader not in areas or set(states)!=set(areas):
        raise ValueError('exact joint area census required')
    if not all(states[a].get('eligible') is True and states[a].get('status')=='source-ready' for a in areas):
        return None
    lanes=[str(states[a]['lane']) for a in areas]
    if any(not x for x in lanes) or len(lanes)!=len(set(lanes)):raise ValueError('exact disjoint source lanes required')
    sources=[states[a]['proof'] for a in areas]
    ids=[]
    for area,proof in zip(areas,sources):
        if proof.get('area')!=area or not re.fullmatch('[a-f0-9]{40}',proof.get('sha','')) or not proof.get('required_ids'):
            raise ValueError('exact reviewed joint source proof required')
        ids+=proof['required_ids']
    if len(ids)!=len(set(ids)):
        raise ValueError('joint source obligations overlap')
    return dict(states[leader],joint_sources=sources,source_lanes={a:str(states[a]['lane']) for a in areas})


def transfer(rows, leases, reservations, sources, source_lanes, unit, request, archive):
    if not isinstance(unit,str) or not re.fullmatch(r'[a-zA-Z0-9_.@-]+\.service',unit):raise ValueError('exact joint owner unit required')
    if not sources or len(sources)!=len({s['area'] for s in sources}):raise ValueError('nonempty unique source census required')
    for source in sources:
        if not re.fullmatch('[a-f0-9]{40}',source.get('sha','')) or not source.get('required_ids') or len(source['required_ids'])!=len(set(source['required_ids'])):raise ValueError('exact nonempty source proof required')
    if set(source_lanes)!={s['area'] for s in sources} or len(set(source_lanes.values()))!=len(source_lanes):
        raise ValueError('exact disjoint joint source lanes required')
    new_rows=copy.deepcopy(rows);new_leases=copy.deepcopy(leases);new_res=copy.deepcopy(reservations)
    by_id={r['id']:r for r in new_rows}
    if len(by_id)!=len(new_rows):raise ValueError('duplicate queue IDs')
    for source in sources:
        lane=source_lanes[source['area']];old=leases.get(lane,{})
        ids=set(source['required_ids'])
        if not isinstance(old.get('unit'),str) or not old['unit'].endswith('.service'):raise ValueError('source owner unit missing')
        if old.get('item')!=source['area'] or set(old.get('required_ids',[]))!=ids:
            raise ValueError('joint source lease family census differs')
        reservation=reservations.get('lanes',{}).get(lane,{})
        if reservation.get('recovery_unit') not in (None,old.get('unit')):
            raise ValueError('foreign joint source lane owner')
        for rid in ids:
            row=by_id.get(rid,{})
            if row.get('required') is not True or row.get('helper_unit')!=old.get('unit'):
                raise ValueError('joint queue source ownership differs')
            row.update(producer_unit=old['unit'],helper_unit=unit,status='integrating',integration_request=str(request),prior_queue_archive=str(archive))
        new_leases[lane]=dict(old,unit=unit,producer_unit=old['unit'],integration_source_sha=source['sha'])
        new_res.setdefault('lanes',{})[lane]=dict(reservation,owner='recovery helper',recovery_unit=unit,item=source['area'],required_ids=sorted(ids))
    return new_rows,new_leases,new_res


def reviewed_source(source, actual_proof, result_status):
    """Both admission sites consume the SAME authoritative machine proof.
    Historical failure/correction rows remain immutable, but never substitute
    a second legacy status heuristic for this proof of all required work.
    """
    if result_status!='ready-for-integration' or source!=actual_proof:
        raise ValueError('required production family obligations incomplete or reviewed proof changed')
    return True


def readiness_divergence(root, since, now):
    """Report current exact-source proofs rejected by another readiness rule.
    An explicit in-workspace locator avoids guessing a project controller path.
    This is diagnostic only and grants no admission or evidence reuse.
    """
    from pathlib import Path
    import json
    root=Path(root).resolve();locator=root/'debt-campaign/control/integration-controller-state'
    if not locator.is_file():return []
    try:
        path=Path(locator.read_text().strip()).resolve()
        if not path.is_relative_to(root):return []
        stamp=path.stat().st_mtime
        if not since<=stamp<=now:return []
        states=json.loads(path.read_text());out=[]
        for area,row in states.items():
            launch=str(row.get('launch_state',''));proof=row.get('proof',{})
            if (row.get('eligible') is True and row.get('status')=='source-ready'
                and re.fullmatch('[a-f0-9]{40}',proof.get('sha',''))
                and launch.startswith('launch-refused:')
                and re.search(r'readiness|obligations.*incomplete|reviewed proof changed',launch,re.I)):
                out.append(dict(area=area,source_sha=proof['sha'],ts=stamp))
        return out
    except (OSError,ValueError,TypeError,AttributeError):return []
