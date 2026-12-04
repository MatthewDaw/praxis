import json,tempfile
from pathlib import Path
import checker_policy as P
with tempfile.TemporaryDirectory() as temp:
 root=Path(temp);leases=root/'shared/repair-leases';leases.mkdir(parents=True);path=leases/'HARD.json';cfg={'model':'sonnet','checker_policy':{'default_model':'sonnet','hard_repeat_role':'audit-checker-hard','hard_repeat_model':'opus'}}
 for history,reason in [({'extra_opus_attempt':1796075996.8226395},'extra_opus_attempt'),({'converge':True,'fail_sigs':['actual prior gate failure']},'converge_fail_sigs'),({'converge':True,'handson_released':123},'handson_released'),({'attempts':'malformed','owner_hands_on':True},'owner_hands_on')]:
  path.write_text(json.dumps(history));plan=P.select(root,['HARD'],cfg,{},[]);assert plan['role']=='audit-checker-hard' and plan['model']=='opus' and reason in plan['history_reasons']['HARD'],history
 for history in [{'converge':True},{'converge':True,'fail_sigs':[]},{'converge':True,'fail_sigs':'malformed'},{'converge':True,'handson_released':'malformed'},{'extra_opus_attempt':'malformed'},{'extra_opus_attempt':float('inf')},{'fail_sigs':['single marker without convergence']},{'attempts':1}]:
  path.write_text(json.dumps(history));assert P.select(root,['HARD'],cfg,{},[])['role']=='audit-checker',history
print('retained hard checker history: PASS (prior explicit Opus grant, actual convergence signatures/release, independent owner proof; marker-only/malformed/nonfinite/default controls)')
