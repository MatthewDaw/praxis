"""Actual Git read-only source admission for a sandboxed final checker."""
import subprocess
import sys
from pathlib import Path

def sc_recheck_source_binds_exact_worktree_and_git_administration(e):
    result = subprocess.run([sys.executable, str(Path(e.bindir) / "test_recheck_source_bindings.py")], capture_output=True, text=True)
    assert result.returncode == 0 and "Ran 19 tests" in result.stderr, result.stdout + result.stderr

SCENARIOS = [sc_recheck_source_binds_exact_worktree_and_git_administration]
