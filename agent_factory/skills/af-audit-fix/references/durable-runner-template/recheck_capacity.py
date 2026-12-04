"""Serialize real per-lane leases; an alternate spare never creates a fifth audit."""
import contextlib,fcntl,time
from pathlib import Path
from types import SimpleNamespace

def lock_name(lane):return f'recheck-{int(lane)}.lock'

@contextlib.contextmanager
def claim(shared,lane,lanes,limit=4):
 root=Path(shared).resolve();lane=int(lane);declared=[int(n) for n in lanes]
 own=None;serial=None;result=SimpleNamespace(ok=False,why='unknown recheck capacity')
 try:
  if lane not in declared or len(declared)!=len(set(declared)) or limit!=4:raise ValueError('invalid explicit audit slot contract')
  paths=[root/lock_name(n) for n in declared]
  if any(p.is_symlink() for p in paths):raise ValueError('canonical audit lock is a symlink')
  serial=(root/'recheck-admission.lock').open('a')
  deadline=time.monotonic()+0.5
  while True:
   try:fcntl.flock(serial,fcntl.LOCK_EX|fcntl.LOCK_NB);break
   except BlockingIOError:
    if time.monotonic()>=deadline:raise
    time.sleep(0.005)
  busy=[]
  for n,path in zip(declared,paths):
   with path.open('a') as probe:
    try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:busy.append(n)
  if lane in busy:result.why='this audit lane already owns its canonical lock'
  elif len(busy)>=limit:result.why=f'{limit} actual audit lanes already own canonical locks'
  else:
   own=(root/lock_name(lane)).open('a');fcntl.flock(own,fcntl.LOCK_EX|fcntl.LOCK_NB);result.ok=True;result.why='bounded audit slot admitted'
 except (OSError,ValueError,TypeError) as error:result.why='audit capacity unknown/busy: '+type(error).__name__
 finally:
  if serial:serial.close()
 try:yield result
 finally:
  if own:own.close()
