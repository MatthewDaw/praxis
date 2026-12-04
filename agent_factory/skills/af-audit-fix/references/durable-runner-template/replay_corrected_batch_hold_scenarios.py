"""Finite exact-source future-batch cache quiescence controls."""
import subprocess,sys
from pathlib import Path
def sc_corrected_native_hold_waits_only_between_batches_and_releases_finitely(env):
 subprocess.run([sys.executable,'-m','unittest','test_corrected_batch_hold.py','test_corrected_env_renewal.py'],cwd=Path(__file__).resolve().parent,check=True)
SCENARIOS=[sc_corrected_native_hold_waits_only_between_batches_and_releases_finitely]
