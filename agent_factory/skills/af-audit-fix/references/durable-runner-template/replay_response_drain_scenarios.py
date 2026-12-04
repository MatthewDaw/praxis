"""External response clone draining preserves assertions and response semantics."""
import subprocess,sys
from pathlib import Path
def sc_response_drain_preserves_native_error_semantics(env):
 here=Path(__file__).resolve().parent
 subprocess.run(['node',str(here/'test_browser_response_drain.cjs')],check=True)
 subprocess.run([sys.executable,'-m','unittest','test_response_drain.py'],cwd=here,check=True)
SCENARIOS=[sc_response_drain_preserves_native_error_semantics]
