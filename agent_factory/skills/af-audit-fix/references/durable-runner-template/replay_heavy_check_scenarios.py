"""Real child-process admission and exact memory-kill diagnostic controls."""
import subprocess,sys,os
def sc_heavy_checks_share_kernel_slot_and_fail_closed(e):
 env=dict(os.environ);env.pop('NODE_OPTIONS',None)
 p=subprocess.run(['node',str(e.bindir/'heavy-check-slot.test.cjs')],cwd=e.bindir,env=env,capture_output=True,text=True,timeout=30)
 if p.returncode or 'heavy-check-slot: PASS'not in p.stdout:raise AssertionError(p.stdout+p.stderr)
 p=subprocess.run([sys.executable,'-m','unittest','test_heavy_check_pressure'],cwd=e.bindir,env=env,capture_output=True,text=True,timeout=30)
 if p.returncode:raise AssertionError(p.stdout+p.stderr)
SCENARIOS=[sc_heavy_checks_share_kernel_slot_and_fail_closed]
