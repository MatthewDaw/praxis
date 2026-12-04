"""Configured alternative slots share four actual lane leases, never a fifth."""
import io,unittest
def sc_configured_recheck_spare_capacity(e):
 e.mod('recheck_capacity');tests=e.mod('test_recheck_capacity');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.Capacity));assert r.testsRun==4 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_configured_recheck_spare_capacity]

def sc_configured_spare_refused_flag(e):
 e.mod('unit_content');e.mod('spare_audit');tests=e.mod('test_spare_audit');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.SpareFlag));assert r.testsRun==2 and r.wasSuccessful(),out.getvalue()
SCENARIOS.append(sc_configured_spare_refused_flag)

def sc_fixture_configured_slot_actual_error(e):
 e.mod('unit_content');e.mod('spare_audit');tests=e.mod('test_spare_audit');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.FixtureBinding));assert r.testsRun==1 and r.wasSuccessful(),out.getvalue()
SCENARIOS.append(sc_fixture_configured_slot_actual_error)
