"""Normal positive verdicts survive diagnostic network overlap; failed/timed claims do not gain authority."""
import io,unittest
def sc_post_native_positive_network_veto(e):
    for name in ('native_positive','worker_memory','efficiency'):e.mod(name)
    tests=e.mod('test_native_positive');out=io.StringIO()
    r=unittest.TextTestRunner(stream=out,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.PositiveVeto))
    assert r.testsRun==11 and r.wasSuccessful(),out.getvalue()
SCENARIOS=[sc_post_native_positive_network_veto]
