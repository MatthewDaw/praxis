"""Actual source-bound input reuse transactions and negative assertions."""
import os,subprocess,sys
from pathlib import Path
def sc_reviewed_docs_cheap_inputs_reuse_formal_transaction(e):
 p=Path(e.bindir) if hasattr(e,'bindir') else Path(__file__).parent
 r=subprocess.run([sys.executable,str(p/'test_docs_cheap_reuse.py')],env=dict(os.environ,PYTHONPATH=str(p)),capture_output=True,text=True)
 assert r.returncode==0,r.stdout+r.stderr
def sc_browser_input_equivalence_full_census_provenance(e):
 p=Path(e.bindir) if hasattr(e,'bindir') else Path(__file__).parent
 r=subprocess.run([sys.executable,str(p/'test_browser_input_reuse.py')],env=dict(os.environ,PYTHONPATH=str(p)),capture_output=True,text=True)
 assert r.returncode==0,r.stdout+r.stderr
SCENARIOS=[sc_reviewed_docs_cheap_inputs_reuse_formal_transaction,sc_browser_input_equivalence_full_census_provenance]
