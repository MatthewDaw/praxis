"""Frozen source admission never substitutes setup, old verdicts or publication."""
import io,unittest

def sc_corrected_prepublication_disjoint_native_and_retained_obligations(e):
    module=e.mod('test_corrected_prepublication')
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(module.FrozenAdmission)
    output=io.StringIO();result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    assert result.testsRun>=21 and result.wasSuccessful(),output.getvalue()

def sc_corrected_native_handoff_requires_actual_full_and_publication(e):
    module=e.mod('test_corrected_handoff')
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(module.Handoff)
    output=io.StringIO();result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    assert result.testsRun>=10 and result.wasSuccessful(),output.getvalue()

SCENARIOS=[sc_corrected_prepublication_disjoint_native_and_retained_obligations,sc_corrected_native_handoff_requires_actual_full_and_publication]

def sc_active_corrected_census_retains_failed_predecessor_publication_lineage(e):
    module=e.mod('test_retained_predecessor')
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(module.RetainedPredecessor)
    output=io.StringIO();result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    assert result.testsRun==11 and result.wasSuccessful(),output.getvalue()

SCENARIOS.append(sc_active_corrected_census_retains_failed_predecessor_publication_lineage)


def sc_corrected_batch_cache_refresh_preserves_complete_native_identities(e):
    module=e.mod('test_batch_cache_refresh')
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(module.BatchCacheRefresh)
    output=io.StringIO();result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    assert result.testsRun==9 and result.wasSuccessful(),output.getvalue()

SCENARIOS.append(sc_corrected_batch_cache_refresh_preserves_complete_native_identities)


def sc_corrected_fresh_environment_holds_memory_before_browser(e):
    module=e.mod('test_corrected_env')
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(module.CorrectedEnv)
    output=io.StringIO();result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    assert result.testsRun==8 and result.wasSuccessful(),output.getvalue()

SCENARIOS.append(sc_corrected_fresh_environment_holds_memory_before_browser)
