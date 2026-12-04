"""Canonical estimates may extend active work only within an exact bounded authority."""
import io,unittest

def sc_active_canonical_case_estimate_has_finite_registered_budget(e):
 tests=e.mod('test_recheck_stall_budget');suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c)for c in [tests.Budget,tests.Authority]);out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(suite);assert r.testsRun==17 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_active_canonical_case_estimate_has_finite_registered_budget]
