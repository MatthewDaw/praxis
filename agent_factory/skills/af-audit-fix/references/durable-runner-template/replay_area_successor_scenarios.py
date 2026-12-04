"""Area retirement preserves an exact independently sealed full-collector successor."""
import io,unittest

def sc_area_retirement_preserves_sealed_full_successor(e):
 for name in ['area_retirement','test_area_retirement','test_area_successor']:module=e.mod(name)
 suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(getattr(module,name)) for name in ['SuccessorRetirement','ActualSuccessorRetirement'])
 output=io.StringIO();result=unittest.TextTestRunner(stream=output).run(suite)
 assert result.testsRun==58 and result.wasSuccessful(),output.getvalue()
SCENARIOS=[sc_area_retirement_preserves_sealed_full_successor]
