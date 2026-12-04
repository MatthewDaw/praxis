"""Functional final-recheck focus remains exact and finite."""
import subprocess
import sys
from pathlib import Path

def sc_final_recheck_prompt_focus_preserves_functional_contracts(e):
    result = subprocess.run([sys.executable, str(Path(e.bindir) / "test_recheck_prompt_focus.py")], capture_output=True, text=True)
    assert result.returncode == 0 and "Ran 26 tests" in result.stderr, result.stdout + result.stderr

SCENARIOS = [sc_final_recheck_prompt_focus_preserves_functional_contracts]
