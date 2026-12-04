"""Verified publication admits scheduling; retained repair and final obligations stay strict."""
import io,unittest

def sc_post_publication_source_bound_scheduling(e):
 e.mod('post_publication_sweep');tests=e.mod('test_post_publication_sweep');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.Admission));assert r.testsRun==3 and r.wasSuccessful(),out.getvalue()

def sc_first_sweep_overlaps_pending_repairs_without_completion_shortcut(e):
 p=e.pipeline();p.cfg['stream_sweep_failures']=True;fr=p.start_final_pass(['unchecked']);fr.update(phase='fix',tip='a'*40,run='old-run',round=1,publication_deferred={'unchecked':{'required':True}});e.core.wj(p.final_file,fr)
 p.save_lease('repair',{'state':'running'});e.core.wj(p.candidates/'candidate.json',{'audit_id':'candidate'})
 helper=e.mod('post_publication_sweep');old=helper.ready
 try:
  helper.ready=lambda root,fr:None
  assert 'repairs in flight' in p.fix_wait()
  helper.ready=lambda root,fr:{'scheduling_only':True,'sweep_sha':'b'*40}
  assert p.fix_wait() is None
  fresh=p.start_sweep('b'*40,{},{});assert fresh['phase']=='sweep' and 'unchecked' in fresh['run_cases'] and fresh['scheduling_overlap']['scheduling_only']
  assert p.lease('repair')['state']=='running' and (p.candidates/'candidate.json').exists()
  p.record_verdict('unchecked','passed','b'*40)
  held=p.start_sweep('b'*40,{},{});assert held['phase']!='done'
 finally:helper.ready=old
SCENARIOS=[sc_post_publication_source_bound_scheduling,sc_first_sweep_overlaps_pending_repairs_without_completion_shortcut]
