"""Diagnose refused configured audit capacity from retained actual observations.

The observer must supply source/config/host snapshots; this module never grants
admission, changes roles or lowers memory floors. Missing or unknown ownership
is not evidence of an eligible spare. Old/new controls can use retained code.
"""
import ast,json
from pathlib import Path
import unit_content as U

def supported(path):
 for node in ast.parse(Path(path).read_text()).body:
  if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='RECHECK_LANES' for t in node.targets):
   value=ast.literal_eval(node.value)
   if isinstance(value,(list,tuple)) and all(type(n) is int for n in value):return {str(n) for n in value}
 raise ValueError('actual supported audit slot declaration unknown')

def blocked(row):
 try:
  body=U.read(U.checked_artifact(row['observation']));code=U.checked_artifact(row['source'])
  U.require(body.get('managed_campaign') is True and body.get('configured_role')=='recheck','declared managed spare required')
  lane=str(body['lane']);U.require(body.get('work_left',0)>0 and type(body.get('actual_auditors')) is int and 0<=body['actual_auditors']<4,'work/capacity census absent')
  U.require(body.get('owner_state')=='inactive' and body.get('stack_state')=='inactive' and body.get('ports_free') is True and body.get('reserved') is False,'owned/unknown spare')
  floor=body.get('floor_mb');U.require(type(floor) is int and floor>=7500 and type(body.get('available_mb')) is int and body['available_mb']-body.get('warming_reserve_mb',0)>=floor,'normal memory admission unavailable')
  U.require(lane not in supported(code),'configured spare already supported')
  return dict(ts=body['ts'],lane=lane,work_left=body['work_left'],actual_auditors=body['actual_auditors'],available_mb=body['available_mb'],floor_mb=floor,observation=row['observation'],source=row['source'])
 except (OSError,ValueError,KeyError,TypeError,SyntaxError):return None

def collect(root,since,until):
 path=Path(root)/'shared/recheck-capacity-events.jsonl';out=[]
 if not path.exists():return out
 for line in path.read_text().splitlines():
  try:row=blocked(json.loads(line))
  except (ValueError,TypeError):continue
  if row and since<=row['ts']<=until:out.append(row)
 return out

def fixture_binding(row,root):
 """A real tool error on a declared lane exceeds a retained hard-coded DB cap."""
 import re
 try:
  root=Path(root).resolve();lane=str(row['lane']);assignment=U.checked_artifact(row['assignment']);events=U.checked_artifact(row['events']);source=U.checked_artifact(row['source']);configuration_path=U.checked_artifact(row['configuration']);configuration=U.read(configuration_path)
  U.require(source.is_relative_to(root) and configuration_path.is_relative_to(root),'foreign configured tool source')
  U.require(assignment.parent==events.parent and assignment.parent.is_relative_to(root/'lanes'/lane/'turns'),'foreign audit tool transcript')
  chosen=U.read(assignment);U.require(str(chosen.get('lane'))==lane and chosen.get('build')==row['sha'],'tool assignment source differs')
  declared=[r for r in configuration['lanes'] if str(r.get('n'))==lane];U.require(len(declared)==1 and type(declared[0].get('web')) is int and 1<=declared[0]['web']<=65535 and type(declared[0].get('pg')) is int and 1<=declared[0]['pg']<=65535,'lane not uniquely configured')
  cap=re.search(r'lane\s*>=\s*1\s*&&\s*lane\s*<=\s*(\d+)',source.read_text());U.require(cap and int(lane)>int(cap[1]),'no retained configured slot cap')
  found=False
  for line in events.read_text().splitlines():
   event=json.loads(line)
   for item in event.get('message',{}).get('content',[]):
    if item.get('type')=='tool_result' and item.get('is_error') is True and 'lane number does not match this origin' in str(item.get('content','')):found=True
  U.require(found,'actual owned tool rejection absent')
  return dict(ts=row['observed_ts'],lane=lane,sha=row['sha'],hard_cap=int(cap[1]),kind='fixture-binding',proof=row)
 except (OSError,ValueError,KeyError,TypeError,AttributeError):return None

def fixture_events(root,since,until):
 path=Path(root)/'shared/fixture-binding-events.jsonl';out=[]
 if not path.exists():return out
 for line in path.read_text().splitlines():
  try:row=fixture_binding(json.loads(line),root)
  except (ValueError,TypeError):continue
  if row and since<=row['ts']<=until:out.append(row)
 return out
