"""Real tracked executable source modes preserve the browser input boundary."""
import io,unittest

def sc_browser_content_preserves_ordinary_executable_modes(e):
 e.mod('browser_content');tests=e.mod('test_browser_content_modes');out=io.StringIO();result=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.BrowserModeTests))
 assert result.testsRun==4 and result.wasSuccessful(),out.getvalue()

SCENARIOS=[sc_browser_content_preserves_ordinary_executable_modes]
