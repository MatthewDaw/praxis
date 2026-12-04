"""Sealed failed-final handoff frees verified area resources, never global PASS."""
import inspect,io,unittest

def sc_verified_failed_final_breaks_dependency_cycle(e):
    I,R,T=(e.mod(n) for n in ('integration_core','final_repair','test_final_repair'))
    b=T.RepairRoute('test_complete_failed_census_admits_publication_but_never_completion');b.setUp()
    try:
        assert R.publication_ready(b.r,b.run,b.state), 'actual native failed census proof rejected'
        if hasattr(I,'read_failed_publication'):facts=I.read_failed_publication(b.r,b.run,b.state)
        else:
            d,old,new,failed,expected=R.validate(b.r,b.r/'transition.json',b.run,publication=True,state=b.state)
            facts=dict(validated=True,aggregate_sha=b.new,publication_base_sha=b.old,old_sha=b.old,full_final_pending=True,old_row_retained=True,required_replacement=True,old_native_lineage_verified=True,failed_ids=failed,expected_cases=len(expected),transition_sha256=b.ref('transition.json')['sha256'])
        args=dict(census_known=True,owner_unit='integrator.service',expected_owner_unit='integrator.service',owner_state='active',aggregate_sha=b.new,aggregate_verified=True,expected_tip=b.old,observed_tip=b.old,owner_pause=False,stamp=1000,final_transition_closed=False)
        if 'repair_publication' in inspect.signature(I.publication_plan).parameters:args['repair_publication']=facts
        assert I.publication_plan({'phase':'fix'},{},**args)['status']=='ready', 'genuinely verified repair publication still deadlocks on failed old full final'
        assert not b.closed() and b.oq['status']!='done' and b.nq['status']=='queued', 'failed source or pending corrected full was silently closed'
    finally:b.doCleanups()

def sc_failed_final_lineage_retirement_and_sole5_controls(e):
    suite=unittest.TestSuite()
    modules=[('test_final_repair','RepairRoute'),('test_area_retirement','AreaRetirement'),('test_corrected_final','CorrectedFinal'),('test_corrected_transfer','CorrectedTransfer'),('test_superseded_repair','SupersededRepair'),('test_final_supersession','Supersession'),('test_repair_adapters','RepairAdapters'),('test_repair_protection','RepairProtection')]
    for name,cls in modules:suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(getattr(e.mod(name),cls)))
    output=io.StringIO();result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    assert result.testsRun==131 and result.wasSuccessful(),output.getvalue()

SCENARIOS=[sc_verified_failed_final_breaks_dependency_cycle,sc_failed_final_lineage_retirement_and_sole5_controls]
