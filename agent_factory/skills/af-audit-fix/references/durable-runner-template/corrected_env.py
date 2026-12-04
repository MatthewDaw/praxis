"""Fresh per-batch corrected native admission, executed before the browser starts."""
from pathlib import Path
import argparse,json,shlex,time
import corrected_shards as S,corrected_final as C,final_repair as R,base_cache as B

def admit(root,lane):
 root=Path(root).resolve();F,_=R.modules(root);spec,plan,_=S.authority(root);R.need(lane in S.LANES,'unplanned corrected browser lane')
 unit=plan['units'][lane];group=Path('/proc/self/cgroup').read_text().strip().split(':')[-1];R.need(group.endswith('/'+unit),'only exact declared native unit may admit browser')
 S.ownership(root,spec,plan,state=F.unit_state);end=time.monotonic()+1200;waits=0
 while True:
  available=C.available_mb()
  if available>=spec['floor_mb']:break
  R.need(time.monotonic()<end,'bounded corrected native memory wait expired')
  print(f'corrected-env: waiting before browser; available {available} MB; required {spec["floor_mb"]} MB',flush=True);time.sleep(10);waits+=1
 S.ownership(root,spec,plan,state=F.unit_state);B.candidate_identity(Path(spec['tree']),spec['sha']);F.check_cheap(Path(spec['tree']),Path(spec['turn_dir']))
 record=dict(sha=spec['sha'],unit=unit,lane=lane,available_mb=available,floor_mb=spec['floor_mb'],waits=waits,ts=time.time())
 with (Path(spec['turn_dir'])/('shard-'+lane+'-fresh-env-admission.jsonl')).open('a')as log:log.write(json.dumps(record)+'\n')
 return record

def emit(root,lane):
 return shlex.join(['python3',str(Path(__file__).resolve()),'--root',str(Path(root).resolve()),'--lane',lane])+' || exit $?'

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--lane',required=True);p.add_argument('--emit',action='store_true');a=p.parse_args()
 if a.emit:print(emit(a.root,a.lane))
 else:
  if (a.root/'shared/corrected-native-batch-hold-renewal.json').exists():
   import corrected_batch_hold as H
   H.wait(a.root,a.lane,control_name='corrected-native-batch-hold-renewal.json')
  admit(a.root,a.lane)
if __name__=='__main__':main()
