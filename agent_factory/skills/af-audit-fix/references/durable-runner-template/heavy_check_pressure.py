"""Measured repair-worker Node memory kills; diagnostic only, never test evidence."""
from pathlib import Path
import re,datetime
RX=re.compile(r'^(\S+) ACTION wire=memory-guard .*killed node pid (\d+) \((\d+) MB\) in (\S+);')
def collect(path,since,now):
 rows=[];seen=set()
 try: lines=Path(path).read_text().splitlines()
 except OSError:return []
 for line in lines:
  m=RX.search(line)
  if not m or 'repairturn-'not in m[4]:continue
  try:stamp=datetime.datetime.fromisoformat(m[1]).timestamp()
  except ValueError:continue
  key=m.groups()
  if since<=stamp<=now and key not in seen:
   seen.add(key);rows.append(dict(ts=stamp,pid=int(m[2]),mb=int(m[3]),unit=m[4]))
 return rows if len(rows)>=2 else []
