"""Exact candidate publication boundary retains normal gate obligations."""
import io,unittest
def sc_exact_frozen_publication_boundary(e):
 tests=e.mod('test_publication_boundary');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.Boundary));assert r.testsRun==8 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_exact_frozen_publication_boundary]
