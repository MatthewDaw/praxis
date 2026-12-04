"""Source-specific semantic review and conservative parser admission for two workers."""
import io,os,unittest

def sc_readonly_parallel_requires_exact_reviewed_batch(e):
 e.mod('readonly_parallel');tests=e.mod('test_readonly_parallel');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.ReadonlyParallel));assert r.testsRun==18 and r.wasSuccessful(),out.getvalue()

def sc_readonly_parallel_actual_ast_and_configured_grammar(e):
 e.mod('readonly_parallel');tests=e.mod('test_readonly_parallel');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.ActualReadonlyAst));assert r.testsRun==2 and r.wasSuccessful(),out.getvalue()

SCENARIOS=[sc_readonly_parallel_requires_exact_reviewed_batch]
# TypeScript is a project dependency; absent configuration does not count an AST pass.
if os.environ.get('READONLY_TEST_TYPESCRIPT'):SCENARIOS.append(sc_readonly_parallel_actual_ast_and_configured_grammar)
