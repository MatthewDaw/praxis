"""Unit coherence changes bounded scheduling only, preserving all selected IDs."""
import collections,io,unittest

def sc_frozen_sweep_keeps_whole_units_and_exact_disjoint_coverage(e):
 tests=e.mod('test_sweep_units');out=io.StringIO();r=unittest.TextTestRunner(stream=out).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.Units));assert r.testsRun==6 and r.wasSuccessful(),out.getvalue()
 runner=e.mod('recheck_runner').Runner(e.tmp,{'lanes':[1,6,7,2],'extra_lanes':[]});cases=[f'C{i}'for i in range(95)];units={'U'+str(i):cases[i*11:(i+1)*11]for i in range(9)};runner.units=lambda:units
 fr=runner.p.start_final_pass(cases);fr.update(phase='sweep',tip='a'*40,run='frozen',round=1);e.core.wj(runner.p.final_file,fr);chunks=[]
 def execute(lane,tip,selected):
  chunks.append((lane,list(selected)));return {'verdicts':{c:('passed',None)for c in selected},'stalled':{}}
 runner.run_window=execute;result=runner.run_windows('a'*40,cases,[1,6,7,2]);flattened=[c for _,chunk in chunks for c in chunk]
 assert collections.Counter(flattened)==collections.Counter(cases) and len(set(flattened))==95 and all(len(chunk)<=20 for _,chunk in chunks)
 assert all(sum(bool(set(members)&set(chunk))for _,chunk in chunks)==1 for members in units.values())
 assert set(result['verdicts'])==set(cases) and not result['stalled'];assert not runner.p.final()['passed'],'scheduler invented verdict promotion'
SCENARIOS=[sc_frozen_sweep_keeps_whole_units_and_exact_disjoint_coverage]
