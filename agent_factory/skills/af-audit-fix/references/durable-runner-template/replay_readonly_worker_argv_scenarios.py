"""Future-only exact readonly worker argv admission controls."""
import subprocess,sys
from pathlib import Path
def sc_readonly_worker_argv_preserves_explicit_serial_and_unknown_selections(env):
 here=Path(__file__).resolve().parent
 subprocess.run(['node',str(here/'test_readonly_worker_argv.cjs')],check=True)
 subprocess.run([sys.executable,'-m','unittest','test_readonly_worker_env.py'],cwd=here,check=True)
SCENARIOS=[sc_readonly_worker_argv_preserves_explicit_serial_and_unknown_selections]
