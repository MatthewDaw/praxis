"""Provisional source work cannot confer publication or completion."""
import copy,io,unittest
from unittest.mock import patch

def sc_candidate_audit_bounded_control_and_actual_frozen_registry(e):
 for name,case,count in [('test_prepublication_audit','Provisional',2),('test_integration_source_hold','Hold',2)]:
  module=e.mod(name);out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(getattr(module,case)));assert r.testsRun==count and r.wasSuccessful(),out.getvalue()
 source=e.mod('recheck_source');assert source.select_build('a'*40,recheck=True,staged='b'*40)=='a'*40
 assert source.select_build('a'*40,recheck=False,staged='b'*40)=='b'*40
 for value in ['',None,'bad']:
  try:source.select_build(value,recheck=True,staged='b'*40)
  except ValueError:pass
  else:raise AssertionError('malformed configured source accepted')

def sc_candidate_verdicts_wait_for_exact_publication(e):
 p=e.pipeline(stream_sweep_failures=True);P=e.mod('prepublication_audit');fr=p.start_final_pass(['A','B']);fr.update(phase='sweep',tip='a'*40,run='candidate',round=14,run_cases=['A','B'],run_neighbors=[],unpublished_audit=dict(accepted=False,lanes=['1','6','7']),publication_deferred={x:dict(required=True)for x in ['A','B']});e.core.wj(p.final_file,fr)
 p.set_recheck('A',state='landed');p.record_verdict('A','passed','a'*40);p.record_verdict('B','failed','a'*40,dict(status='failed',actual='observed'))
 fr=p.final();assert not fr['passed'] and set(fr['publication_deferred'])=={'A','B'} and p.recheck()['cases']['A']['state']=='landed';assert not p.all_leases() and 'handled_ts'not in fr['cases']['B'];assert not p.sweep_left(fr);assert 'publication'in p.fix_wait();assert p.final_failed('B','test')=='unpublished-candidate-held'
 assert any('publication'in x for x in p.completion_blockers())
 old=P.accepted
 try:
  P.accepted=lambda *_:False;p.rounds_advance('b'*40);assert P.pending(p.final()) and not p.all_leases()
  P.accepted=lambda *_:dict(accepted=True,accepted_ts=1000);p.rounds_advance('a'*40);fr=p.final();assert fr['unpublished_audit']['accepted'] is True and 'A'in fr['passed'] and 'A'not in fr['publication_deferred'];assert p.recheck()['cases']['A']['state']=='repaired';assert 'B'in fr['publication_deferred'] and p.lease('B')['final_pass'] is True
 finally:P.accepted=old
SCENARIOS=[sc_candidate_audit_bounded_control_and_actual_frozen_registry,sc_candidate_verdicts_wait_for_exact_publication]
