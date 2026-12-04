"""Bounded source-owner yield for new audit landing gates; no verdict authority."""
import json,math,re,subprocess,time
from pathlib import Path

def read(path):return json.loads(Path(path).read_text())
def admitted(row,*,source,owners,stamp):
 if not isinstance(row,dict) or row.get('schema')!=1 or row.get('owner_authorized') is not True:return False
 start,end=row.get('created'),row.get('until')
 if any(type(x) not in (int,float) or not math.isfinite(x) for x in (start,end,stamp)):return False
 if not start<=stamp<end<=start+1800:return False
 return bool(re.fullmatch('[a-f0-9]{40}',row.get('source_sha','')) and row['source_sha']==source and isinstance(row.get('owner_unit'),str) and row['owner_unit'] in owners)

def active(root,*,stamp=None):
 root=Path(root).resolve();path=root/'shared/integration-source-hold.json'
 if not path.exists():return None
 try:
  row=read(path);stamp=time.time() if stamp is None else stamp
  # Validate the independent configured branch and actual source-owner registry.
  cfg=read(root/'shared/final-repair-config.json');repo=(root/cfg['repo_dir']).resolve()
  if not repo.is_relative_to(root):return None
  result=subprocess.run(['git','-C',str(repo),'rev-parse',cfg['target_branch']],capture_output=True,text=True,timeout=10)
  if result.returncode:return None
  leases=read(root/'shared/recovery-leases.json')
  if not isinstance(leases,dict) or any(not isinstance(x,dict) for x in leases.values()):return None
  owners={x.get('unit') for x in leases.values() if isinstance(x.get('unit'),str)}
  return row if admitted(row,source=result.stdout.strip(),owners=owners,stamp=stamp) else None
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return None
