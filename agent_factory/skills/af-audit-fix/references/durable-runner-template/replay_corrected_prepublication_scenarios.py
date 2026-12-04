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
