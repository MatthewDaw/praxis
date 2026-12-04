"""Adversarial controls must never follow a descriptor into native evidence."""
import importlib.util
import json
import subprocess
import sys


def sc_fixture_control_original_descriptor_old_failure_new_rejection(e):
    victim = e.tmp / 'synthetic-native.json'
    victim.write_text('{"complete": true}')
    descriptor = {'path': str(victim)}
    # Reproduce the original unsafe action only on a disposable synthetic file.
    def unsafe_negative_control(reference):
        target = victim.__class__(reference['path'])
        data = json.loads(target.read_bytes())
        data['complete'] = False
        target.write_text(json.dumps(data))
    unsafe_negative_control(descriptor)
    if json.loads(victim.read_bytes())['complete'] is not False:
        raise AssertionError('old direct-reference mutation did not reproduce')
    victim.write_text('{"complete": true}')
    spec = importlib.util.spec_from_file_location('fixture_isolation_scenario', e.bindir / 'fixture_isolation.py')
    isolation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(isolation)
    guard = isolation.ProtectedArtifacts([victim])
    sandbox = isolation.FixtureSandbox(e.tmp / 'private-controls')
    descriptor['sha256'] = isolation.digest(victim)
    try:
        sandbox.rewrite_json(descriptor, lambda data: data.update(complete=False))
    except isolation.FixtureIsolationError:
        pass
    else:
        raise AssertionError('the exact original escaping descriptor was accepted')
    guard.verify()
    result = subprocess.run([sys.executable, '-m', 'unittest', 'test_fixture_isolation', '-v'], cwd=e.bindir, capture_output=True, text=True, timeout=30)
    if result.returncode or 'Ran 11 tests' not in result.stderr or '\nOK\n' not in result.stderr:
        raise AssertionError('fixture isolation negative controls failed: ' + result.stdout + result.stderr)


SCENARIOS = [sc_fixture_control_original_descriptor_old_failure_new_rejection]
