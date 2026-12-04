"""Harvest accepted live sweep results while normal repair wake is held."""
import json,subprocess,time
from pathlib import Path

def once(root):
 import early_audit
 root=Path(root);path=root/'shared/early-audit-overlap.json'
 if not path.exists():return False
 d=json.loads(path.read_text())
 if d.get('phase')!='active':return False
 early_audit.validate(root,d,source=False)
 # Existing final.lock, source/run matching and queue admission own all mutations.
 cfg=early_audit.config(root);argv=cfg.get('result_sync_argv')
 if not isinstance(argv,list) or not argv or any(not isinstance(x,str) for x in argv):raise ValueError('explicit existing result-sync argv required')
 subprocess.run(argv,check=True,timeout=300)
 return True

def worker(root):
 until=time.time()+21000
 while time.time()<until:
  if not once(root):return
  time.sleep(60)

if __name__=='__main__':
 import sys
 worker(Path(sys.argv[1]).resolve())
