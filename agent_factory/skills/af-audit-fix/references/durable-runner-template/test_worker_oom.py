import json,tempfile,time
from pathlib import Path
import worker_memory as W,unit_content as U,efficiency as E

def scenario(bad=None):
 with tempfile.TemporaryDirectory() as temp:
  root=Path(temp);(root/'shared').mkdir();unit='job-final-five.service';sha='a'*40
  artifacts={'declared_lease':dict(owner='final-gate',sha=sha,turn_dir='/turn',lanes={'5':unit}),'job':dict(unit=unit,turn_dir='/turn',started=1000),'native_metadata':dict(sha=sha,kind='playwright',ts=1050),'journal':{unit:{'rows':[dict(__REALTIME_TIMESTAMP='1000000000',message='Started '+unit+' - native collector'),dict(__REALTIME_TIMESTAMP='1100000000',message=unit+": Failed with result 'oom-kill'."),dict(__REALTIME_TIMESTAMP='1100000100',message=unit+': Consumed4G memory peak.')]}}}
  if bad=='source':artifacts['native_metadata']['sha']='b'*40
  if bad=='foreign-unit':artifacts['job']['unit']='foreign.service'
  if bad=='start':artifacts['job']['started']=1200
  if bad=='no-OOM':artifacts['journal'][unit]['rows']=artifacts['journal'][unit]['rows'][:1]
  if bad=='unknown-owner':artifacts['declared_lease']['owner']='foreign'
  row={'schema':1}
  for key,value in artifacts.items():p=root/(key+'.json');U.atomic(p,value);row[key]=U.artifact(p)
  if bad=='tamper':U.atomic(root/'job.json',{})
  (root/'shared/worker-oom-events.jsonl').write_text(json.dumps(row)+'\n'+json.dumps(row)+'\n')
  found=W.archived_ooms(root,1099 if bad=='future' else 1101);events=W.ooms(found,900,1101)
  if bad:assert not events,bad;return
  assert len(events)==1 and events[0]['memory_peak_mb']==4096 and events[0]['sha']==sha
  data=dict(turns=[],chunks=[],ledger=[],logs=[],capacity=[],engine=[],lanes={},worker_ooms=found)
  flags=E.analyze(data,3600,1101)['flags'];assert any('BROWSER_WORKER_OOM' in f for f in flags),flags
  assert not W.ooms([dict(events[0],verified_native_oom=False)],900,1101)
for bad in [None,'source','foreign-unit','start','no-OOM','unknown-owner','tamper','future']:scenario(bad)
print('worker OOM diagnosis: PASS (sealed declared source/job/native/journal only; actual OOM+peak flag, dedupe and source/foreign/unknown/tamper/time refusals)')
