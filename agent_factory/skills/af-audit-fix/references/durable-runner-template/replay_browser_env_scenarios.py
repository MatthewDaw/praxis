"""Fail closed before browser execution when the owned lane environment is refused."""
import io,unittest
def sc_browser_environment_admission(e):
 e.mod('base_cache');tests=e.mod('test_browser_env');out=io.StringIO();result=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.BrowserEnv));assert result.testsRun==3 and result.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_browser_environment_admission]
