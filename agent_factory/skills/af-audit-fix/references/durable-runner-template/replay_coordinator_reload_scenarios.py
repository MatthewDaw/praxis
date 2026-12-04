import io,unittest
def sc_coordinator_stale_import_reloads_only_between_admissions(e):
 e.mod('coordinator_reload');tests=e.mod('test_coordinator_reload');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.Reload));assert r.testsRun==3 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_coordinator_stale_import_reloads_only_between_admissions]
