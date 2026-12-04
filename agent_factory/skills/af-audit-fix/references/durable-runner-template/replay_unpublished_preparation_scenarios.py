"""Unpublished observations permit isolated preparation, never canonical promotion."""
import io,unittest
def sc_unpublished_failure_preparation_is_quarantined(e):
 tests=e.mod('test_unpublished_preparation');suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in [tests.Quarantine,tests.BindIsolation]);out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(suite);assert r.testsRun==8 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_unpublished_failure_preparation_is_quarantined]
