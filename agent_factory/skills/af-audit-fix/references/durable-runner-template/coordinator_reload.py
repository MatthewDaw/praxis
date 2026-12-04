"""Reload only a coordinator between admissions when its declared code changes.

Install this guard on a fresh coordinator start. No producer/model/gate is
restarted. The caller's normal admission lock serializes reexec with launches.
"""
import contextlib,fcntl,hashlib,json,os,sys
from pathlib import Path

def fingerprint(paths):
 rows={}
 for path in paths:
  p=Path(path).resolve();body=p.read_bytes()
  if not body:raise ValueError('empty declared coordinator code')
  rows[str(p)]=hashlib.sha256(body).hexdigest()
 return rows

class Guard:
 def __init__(self,paths,lock,receipt=None):
  self.paths=[Path(p) for p in paths];self.lock=Path(lock);self.loaded=fingerprint(self.paths)
  if receipt:
   p=Path(receipt);tmp=p.with_name(p.name+'.tmp');tmp.write_text(json.dumps(dict(pid=os.getpid(),loaded=self.loaded),indent=1)+'\n');os.replace(tmp,p)
 def check(self,*,exec_fn=os.execv):
  current=fingerprint(self.paths)
  if current==self.loaded:return False
  with self.lock.open('a') as handle:
   try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
   except BlockingIOError as exc:raise ValueError('coordinator code changed; admission transaction still in flight') from exc
   if fingerprint(self.paths)!=current:raise ValueError('coordinator code still changing')
   exec_fn(sys.executable,[sys.executable,*sys.argv])
   return True
