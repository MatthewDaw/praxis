"""Read-only diagnostic of retained reservations for sealed completed shards."""
import json,math,re
from pathlib import Path
import unit_content as U

def collect(root,since,stamp):
 root=Path(root).resolve();out=[]
 try:lines=(root/'shared/settled-lane-hold-events.jsonl').read_text().splitlines()
 except OSError:return out
 seen=set()
 for line in lines:
  try:
   row=json.loads(line);observed=float(row['observed_ts']);receipt_path=U.checked_artifact(row['receipt']);reserved_path=U.checked_artifact(row['reservations'])
   U.require(all(p.is_relative_to(root/'shared/deploy-backups') for p in [receipt_path,reserved_path]),'undeclared archive')
   receipt=U.read(receipt_path);lane=receipt['lane'];unit=receipt['unit'];sha=receipt['sha']
   U.require(receipt.get('required_final_pending') is True and receipt.get('fresh_gate_pass') is False and re.fullmatch('[a-f0-9]{40}',sha),'invalid settled source/obligation')
   U.require(U.read(reserved_path)['lanes'][lane]['owner'] in ('debt','debt agents','debt-campaign','campaign'),'foreign reservation')
   for proof in receipt['proof']:
    U.require(Path(proof['path']).resolve().is_relative_to(root),'foreign proof');U.checked_artifact(proof)
   bypath={p['path']:p for p in receipt['proof']}
   def named(name):
    paths=[p for p in receipt['proof'] if Path(p['path']).name==name];U.require(len(paths)==1,'ambiguous native proof');return U.read(U.checked_artifact(paths[0]))
   plan=named('plan.json');U.require(all(plan.get(k)==receipt.get(k) for k in ('sha','tree','turn_dir','parent_unit')) and plan['lanes'][lane]==unit,'native ownership differs')
   import final_browser as F,gate_compare as G
   expected=F.census(named('fresh-list.json'));reports=[p for p in receipt['proof'] if Path(p['path']).name=='lane'+lane+'-results.json'];U.require(len(reports)==1,'native report absent')
   report=G.load(U.checked_artifact(reports[0]));specroot=getattr(F,'SPEC_ROOT','e2e/safety-net/specs/')
   U.require(set(report)=={i for i in expected if specroot+i.split('::',1)[0] in plan['files'][lane]} and len(report)==receipt['cases'],'native identity proof differs')
   jobs=[]
   for proof in receipt['proof']:
    if Path(proof['path']).parent.name=='jobs':jobs.append(U.read(U.checked_artifact(proof)))
   for owned,success in [(unit,True),(receipt['parent_unit'],False)]:
    selected=[j for j in jobs if j.get('unit')==owned and j.get('turn_dir')==receipt['turn_dir']];U.require(len(selected)==1,'job registration missing')
    log=selected[0]['log'];U.require(log in bypath,'job terminal proof missing');match=re.search(r'\n?EXIT=(\d+)\s*$',Path(U.checked_artifact(bypath[log])).read_text());U.require(match and ((int(match[1])==0)==success),'job terminal differs')
   metadata=[U.read(U.checked_artifact(p)) for p in receipt['proof'] if p['path'].endswith('lane'+lane+'-results.json.meta.json')]
   U.require(len(metadata)==1 and metadata[0].get('complete') is True and metadata[0].get('sha')==sha,'partial/source drift')
   completed=float(metadata[0]['ts']);U.require(math.isfinite(completed) and math.isfinite(observed) and since<=observed<=stamp and 120<=observed-completed<=86400,'unknown/future/short hold')
   key=(unit,sha,completed)
   if key in seen:continue
   seen.add(key);out.append(dict(verified=True,unit=unit,lane=lane,sha=sha,cases=receipt['cases'],held_seconds=int(observed-completed),observed_ts=observed,receipt=row['receipt']))
  except (OSError,ValueError,KeyError,TypeError,AttributeError):continue
 return out
