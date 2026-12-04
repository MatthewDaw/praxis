"""A current role protects repurposed lanes from stale original-audit cleanup."""
import io,unittest

def sc_current_role_protects_recheck_and_repair_from_retained_audit_cleanup(e):
 tests=e.mod('test_lane_role');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.CurrentRole));assert r.testsRun==2 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_current_role_protects_recheck_and_repair_from_retained_audit_cleanup]
