"""A deliberate partial slice preserves every unverified identity and live checker."""
import io,unittest
def sc_cooperative_publication_boundary(e):
 e.mod('unit_content');e.mod('sweep_boundary');tests=e.mod('test_sweep_boundary');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.Boundary));assert r.testsRun==8 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_cooperative_publication_boundary]

def sc_publication_deferred_survives_retry_metadata(e):
 import time
 p=e.pipeline();fr=p.start_final_pass([]);fr.update(mode='rounds',phase='fix',tip='a'*40,run='frozen',round=1,publication_deferred={'unknown':{'required':True}},unverifiable={'unknown':{'why':'old stall'}})
 e.core.wj(p.final_file,fr)
 p.set_recheck('unknown',state='failed-after-repair');p.save_lease('unknown',{'state':'exhausted'})
 assert p.case_status('unknown',fr,p.recheck()['cases']['unknown'],p.lease('unknown'),{})=='open'
 assert 'unknown' in p.universe(fr) and 'unknown' in p.unclean_cases()
 request=dict(id='slice',status='requested',owner_authorized=True,mode='after-current-turn',created=time.time()-10,expires=time.time()+60,sha=fr['tip'],run='frozen',round=1,lanes=['6','7'])
 e.core.wj(p.sh/'sweep-publication-boundary.json',request)
 assert 'publication boundary' in p.fix_wait()
 assert p.rounds_advance('b'*40)['phase']=='fix'
 request['status']='released';e.core.wj(p.sh/'sweep-publication-boundary.json',request)
 assert 'unknown' in p.start_sweep('b'*40,{}, {})['run_cases']
SCENARIOS.append(sc_publication_deferred_survives_retry_metadata)

def sc_unchecked_carried_neighbor_requires_fresh_pass(e):
 p=e.pipeline();fr=p.start_final_pass(['neighbor']);fr.update(mode='rounds',phase='fix',tip='a'*40,run='frozen',round=1,passed={'neighbor':{'build':'b'*40,'round':0}},publication_deferred={'neighbor':{'required':True}})
 e.core.wj(p.final_file,fr)
 assert p.case_status('neighbor',fr,{}, {}, {})=='open'
 assert 'neighbor' in p.unclean_cases()
 fresh=p.start_sweep('c'*40,{}, {})
 assert 'neighbor' in fresh['run_cases']
 p.record_verdict('neighbor','passed','c'*40)
 assert 'neighbor' not in p.final().get('publication_deferred',{})
 assert p.case_status('neighbor',p.final(),{}, {}, {})=='passed'
 assert 'neighbor' not in p.unclean_cases()
SCENARIOS.append(sc_unchecked_carried_neighbor_requires_fresh_pass)
