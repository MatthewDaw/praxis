"""One-use coordinator setup admission emits a real normal gate result."""
import io,unittest

def sc_sealed_gate_infrastructure_continuation_preserves_failures(e):
 e.mod('gate_order');tests=e.mod('test_gate_infrastructure');out=io.StringIO();result=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.InfrastructureContinuation));assert result.testsRun==25 and result.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_sealed_gate_infrastructure_continuation_preserves_failures]
