"""Bounded owner-authorized external browser body-drain correction admission."""
from pathlib import Path
import argparse,hashlib,json,shlex,time
import corrected_shards as S,corrected_final as C,final_repair as R,base_cache as B

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def admission(root,lane):
 root=Path(root).resolve();path=root/'shared/corrected-response-drain-authority-v2.json';a=json.loads(path.read_text());F,_=R.modules(root);spec,plan,_=S.authority(root)
 R.need(a['approved_by']=='coordinator' and a['mode']=='native-full' and time.time()<a['expires'],'response drain authority invalid/expired')
 R.need(lane in S.LANES and a['units']==plan['units'] and a['sha']==spec['sha'] and a['project']==str(Path(spec['tree'])/'mvpvu'),'response drain source/unit mismatch')
 R.need(a['source_spec']==plan['source_spec'],'response drain spec seal mismatch')
 group=Path('/proc/self/cgroup').read_text().strip().split(':')[-1];R.need(group.endswith('/'+a['units'][lane]),'response drain foreign native unit')
 S.ownership(root,spec,plan,state=F.unit_state);B.candidate_identity(Path(spec['tree']),spec['sha']);F.stack_ready(root,lane,Path(spec['tree']),spec['sha']);F.check_cheap(Path(spec['tree']),Path(spec['turn_dir']))
 R.need(C.available_mb()>=spec['floor_mb'],'response drain host floor refused')
 R.need(digest(root/'debt-campaign/browser_response_drain.cjs')==a['preload_sha256'],'response drain preload changed')
 for proof in a['proofs']+a['inputs']:
  R.need(digest(proof['path'])==proof['sha256'],'response drain sealed proof/input changed')
 return path,a

def environment(root,lane):
 path,a=admission(root,lane);preload=Path(root).resolve()/'debt-campaign/browser_response_drain.cjs'
 return 'export RESPONSE_DRAIN_AUTHORITY='+shlex.quote(str(path))+' RESPONSE_DRAIN_AUTHORITY_SHA256='+shlex.quote(digest(path))+'\nexport NODE_OPTIONS="${NODE_OPTIONS:-}"'+shlex.quote(' --require='+str(preload))
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--lane',required=True);a=p.parse_args();print(environment(a.root,a.lane))
if __name__=='__main__':main()
