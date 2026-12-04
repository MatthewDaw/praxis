"""One reviewed machine proof and one all-source handoff; no legacy fallback."""
import copy,json,time
from pathlib import Path

def check(value,why):
    if not value:raise AssertionError(why)

def sc_joint_integration_exact_all_source_transfer(e):
    J=e.mod('joint_integration');areas=['area-a','area-b'];states={a:dict(area=a,lane=str(i+2),eligible=True,status='source-ready',proof=dict(area=a,sha=str(i+1)*40,required_ids=[a+'-family']))for i,a in enumerate(areas)}
    plan=J.select(states,areas,areas[0]);sources=plan['joint_sources'];lanes=plan['source_lanes'];leases={str(i+2):dict(item=a,unit=a+'.service',required_ids=[a+'-family'])for i,a in enumerate(areas)};rows=[dict(id=a+'-family',required=True,helper_unit=a+'.service',status='running')for a in areas];res=dict(lanes={l:dict(recovery_unit=v['unit'])for l,v in leases.items()});before=copy.deepcopy((rows,leases,res))
    out=J.transfer(rows,leases,res,sources,lanes,'joint.service','approved-request','retained-history')
    check((rows,leases,res)==before,'planning mutated live source inputs')
    check(all(x['helper_unit']=='joint.service'and x['status']=='integrating' for x in out[0]),'all source queue obligations not transferred')
    check(all(x['unit']=='joint.service'for x in out[1].values()),'second source lane remained producer owned')
    for bad in [dict(states,**{'area-b':dict(states['area-b'],eligible=False)}),dict(states,**{'area-b':dict(states['area-b'],status='working')})]:check(J.select(bad,areas,areas[0])is None,'incomplete source started joint integration')
    for kind in ['foreign-lane','missing-family','foreign-queue','empty-source','duplicate-source']:
        rr,ll,rs=copy.deepcopy(before);ss=copy.deepcopy(sources)
        if kind=='foreign-lane':rs['lanes']['3']['recovery_unit']='foreign.service'
        elif kind=='missing-family':ll['3']['required_ids']=[]
        elif kind=='foreign-queue':rr[1]['helper_unit']='foreign.service'
        elif kind=='empty-source':ss[1]['required_ids']=[]
        else:ss.append(ss[0])
        try:J.transfer(rr,ll,rs,ss,lanes,'joint.service','request','archive')
        except ValueError:pass
        else:raise AssertionError('unsafe joint ownership accepted: '+kind)

def sc_joint_integration_authoritative_readiness_and_divergence(e):
    J=e.mod('joint_integration');proof=dict(area='area-a',sha='a'*40,required_ids=['required-family'],family_proofs={'required-family':dict(actual_production=True,all_tiers_passed=True)})
    check(J.reviewed_source(proof,copy.deepcopy(proof),'ready-for-integration'),'complete authoritative proof refused by legacy historical status')
    for actual,status in [(dict(proof,sha='b'*40),'ready-for-integration'),(dict(proof,required_ids=[]),'ready-for-integration'),(proof,'failed')]:
        try:J.reviewed_source(proof,actual,status)
        except ValueError:pass
        else:raise AssertionError('unverified changed source admitted')
    root=e.tmp/'divergence';(root/'debt-campaign/control').mkdir(parents=True);path=root/'controller.json';(root/'debt-campaign/control/integration-controller-state').write_text(str(path));row=dict(status='source-ready',eligible=True,proof=proof,launch_state='launch-refused: required production family obligations incomplete');path.write_text(json.dumps({'area-a':row}));now=time.time()+1
    check(len(J.readiness_divergence(root,now-60,now))==1,'real source-ready/legacy-refused shape not detected')
    rows=J.readiness_divergence(root,now-60,now);E=e.mod('efficiency');rep=E.analyze(dict(turns=[],chunks=[],ledger=[],logs=[],capacity=[],engine=[],conc=[(0,1)],lanes={},readiness_divergence=rows),3600,now)
    check(any('FLAG READINESS_DIVERGENCE' in flag for flag in rep['flags']),'current ready/refused collector not surfaced as efficiency FLAG')
    for changed in [dict(row,eligible=False),dict(row,launch_state='launched'),dict(row,launch_state='launch-refused: source dirty')]:
        path.write_text(json.dumps({'area-a':changed}));check(not J.readiness_divergence(root,now-60,time.time()+1),'legitimate refusal falsely called divergence')

SCENARIOS=[sc_joint_integration_exact_all_source_transfer,sc_joint_integration_authoritative_readiness_and_divergence]
