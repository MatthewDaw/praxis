"""Finite source-bound future-batch hold; never interrupts an active native case."""
from pathlib import Path
import argparse,json,re,time
import corrected_shards as S,final_repair as R,base_cache as B,response_drain as D

def terminal(root,a,state):
 p=Path(a['critical_job']);log=Path(a['critical_log']);root=Path(root).resolve()
 R.need(p.resolve().is_relative_to(root)and log.resolve().is_relative_to(root),'foreign critical job/log')
 if not p.exists()or not log.exists():return False
 job=json.loads(p.read_text());R.need(job['unit']==a['critical_unit']and Path(job['log']).resolve()==log.resolve(),'critical job identity changed')
 return state(a['critical_unit'])=='inactive'and re.search(r'\n?EXIT=\d+\s*$',log.read_text())is not None

def wait(root,lane,*,control_name="corrected-native-batch-hold.json"):
 root=Path(root).resolve();R.need(control_name in ('corrected-native-batch-hold.json','corrected-native-batch-hold-renewal.json'),'unknown hold control');path=root/'shared'/control_name
 if not path.exists():return False
 a=json.loads(path.read_text());spec,plan,_=S.authority(root);F,_=R.modules(root);now=time.time()
 R.need(a['schema']==1 and a['approved_by']=='coordinator'and re.fullmatch('[a-z0-9-]+',a['claim_id'])and a['created']<=now and a['created']<a['expires']<=a['created']+600,'invalid finite batch hold')
 R.need(lane in S.LANES and a['sha']==spec['sha']and a['units']==plan['units']and a['source_spec']==plan['source_spec'],'batch hold source/owner differs')
 item=Path(spec['integration_run']).parent.name;R.need(a['critical_unit'].startswith(R.configuration(root)['area_job_prefix']+item+'-'),'foreign critical job prefix')
 group=Path('/proc/self/cgroup').read_text().strip().split(':')[-1];R.need(group.endswith('/'+plan['units'][lane]),'foreign held native unit')
 S.ownership(root,spec,plan,state=F.unit_state);B.candidate_identity(Path(spec['tree']),spec['sha']);seal=D.digest(path)
 if now>=a['expires']or terminal(root,a,F.unit_state):return False
 ack=Path(spec['turn_dir'])/('shard-'+lane+'-batch-hold-'+a['claim_id']+'-ack.json');record=dict(claim=dict(path=str(path),sha256=seal),sha=spec['sha'],unit=plan['units'][lane],lane=lane,ts=now,scope='At future browser shell boundary after prior batch returned and cache checkpoint; no active native case interrupted.')
 if not ack.exists():
  with ack.open('x')as f:f.write(json.dumps(record,indent=2))
 else:R.need(json.loads(ack.read_text())['claim']==record['claim'],'held claim acknowledgment drift')
 print('corrected-batch-hold: waiting at safe next-batch boundary '+lane,flush=True)
 while time.time()<a['expires']and not terminal(root,a,F.unit_state):
  R.need(D.digest(path)==seal,'held claim changed');time.sleep(2)
 R.need(D.digest(path)==seal,'held claim changed before release')
 with ack.with_name(ack.stem+'-released.json').open('x')as f:f.write(json.dumps(dict(claim_sha256=seal,ts=time.time(),terminal=terminal(root,a,F.unit_state),expired=time.time()>=a['expires'])))
 return True

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--lane',required=True);a=p.parse_args();wait(a.root,a.lane)
if __name__=='__main__':main()
