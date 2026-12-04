"""Fresh sealed admission for the already reviewed readonly worker policy."""
from pathlib import Path
import argparse,json,time,shlex,subprocess
import response_drain as D,readonly_parallel as P,corrected_shards as S,final_repair as R

def environment(root,lane):
 root=Path(root).resolve();D.admission(root,lane);path=root/'shared/readonly-worker-argv-authority-v3.json';a=json.loads(path.read_text());spec,plan,_=S.authority(root);F,_=R.modules(root)
 R.need(a['approved_by']=='coordinator'and a['mode']=='future-readonly-argv'and time.time()<a['expires'],'readonly argv approval invalid/expired')
 R.need(a['sha']==spec['sha']and a['source_spec']==plan['source_spec']and a['units']==plan['units']and a['project']==str(Path(spec['tree'])/'mvpvu')and a['tree']==spec['tree']and a['floor_mb']==spec['floor_mb'],'readonly argv authority mismatch')
 R.need(a['preload_sha256']==D.digest(root/'debt-campaign/readonly_worker_argv.cjs'),'readonly argv preload changed')
 R.need(a['memory_max_bytes']==6*1024**3,'readonly argv memory cap differs')
 R.need(subprocess.check_output(['systemctl','--user','show',plan['units'][lane],'-p','MemoryMax','--value'],text=True).strip()==str(a['memory_max_bytes']),'readonly argv actual cgroup cap differs')
 R.need(F.unit_state(plan['units'][lane])=='active','readonly argv native owner inactive')
 manifest=R.obj(root,a['readonly_authority']);R.need(a['readonly_authority']==spec['readonly_parallel_authority']and P.authorized(root,Path(spec['tree']),spec['sha'],list(manifest['files']),a['readonly_authority']),'readonly argv semantic review changed')
 return 'export READONLY_WORKER_AUTHORITY='+shlex.quote(str(path))+' READONLY_WORKER_AUTHORITY_SHA256='+shlex.quote(D.digest(path))+'\nexport NODE_OPTIONS="${NODE_OPTIONS:-}"'+shlex.quote(' --require='+str(root/'debt-campaign/readonly_worker_argv.cjs'))
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--lane',required=True);a=p.parse_args();print(environment(a.root,a.lane))
if __name__=='__main__':main()
