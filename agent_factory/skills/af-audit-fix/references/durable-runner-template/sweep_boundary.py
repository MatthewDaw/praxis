"""Explicit expiring after-current-turn publication fence; no verdict authority."""
import json,time
from pathlib import Path

def request(root,*,stamp=None,final_file="final-pass.json"):
 root=Path(root);stamp=time.time() if stamp is None else stamp;path=root/'shared/sweep-publication-boundary.json'
 if not path.exists():return None
 try:
  d=json.loads(path.read_text());fr=json.loads((root/'shared'/final_file).read_text())
  if d.get('status')!='requested' or d.get('owner_authorized') is not True or d.get('mode')!='after-current-turn':return None
  if not (type(d.get('created')) in (int,float) and type(d.get('expires')) in (int,float) and d['created']<=stamp<d['expires']<=d['created']+3600):return None
  if fr.get('mode')!='rounds' or fr.get('tip')!=d.get('sha') or fr.get('run')!=d.get('run') or fr.get('round')!=d.get('round'):return None
  return d
 except (OSError,ValueError,TypeError,KeyError):return None

def held(root,*,lane=None,build=None,stamp=None):
 d=request(root,stamp=stamp)
 return bool(d and (lane is None or str(lane) in d.get('lanes',[])) and (build is None or build==d['sha']))


def transition(fr,req,*,census,stamp):
 """Pure bounded slice closure; never claims unchecked identities were tested."""
 if req.get('owner_authorized') is not True or req.get('status')!='requested' or req.get('mode')!='after-current-turn' or not (req.get('created',stamp+1)<=stamp<req.get('expires',0)<=req.get('created',0)+3600):raise ValueError('explicit unexpired owner publication request required')
 if fr.get('tip')!=req['sha'] or fr.get('run')!=req['run'] or fr.get('round')!=req['round'] or fr.get('phase')!='sweep':raise ValueError('source/round publication boundary moved')
 if census.get('models_inactive') is not True or census.get('claims_released') is not True or census.get('controllers_inactive') is not True or census.get('pending_submissions') is not False or census.get('canonical_locks_free') is not True:raise ValueError('current checker/controller proof incomplete')
 expected=set(fr.get('run_cases',[]))|set(fr.get('run_neighbours',fr.get('run_neighbors',[])));observed={i:r for i,r in fr.get('cases',{}).items() if i in expected and r.get('build')==fr['tip'] and r.get('run')==fr['run'] and r.get('round')==fr['round'] and r.get('verdict') in ('passed','failed')}
 unchecked=sorted(expected-set(observed));deferred=dict(fr.get('publication_deferred',{}))
 for identity in unchecked:deferred[identity]=dict(required=True,source_sha=fr['tip'],reason='owner publication boundary: not verified',boundary_id=req['id'])
 event=dict(id=req['id'],sha=req['sha'],run=req['run'],round=req['round'],ended=stamp,expected_ids=sorted(expected),observed_ids=sorted(observed),unchecked_ids=unchecked,complete=False,fresh_gate_pass=False,census=census)
 out=dict(fr,phase='fix',fix_started_ts=stamp,windows={},checked_ts=stamp,why='owner publication boundary: gated publication; all unverified cases required next sweep',publication_deferred=deferred,publication_slices=list(fr.get('publication_slices',[]))+[event])
 return out,event

def renewal(req,facts,*,stamp,not_after):
 """Short renewable hold only for an exact active integrator doing real work."""
 if not (req.get('status')=='requested' and req.get('owner_authorized') is True and stamp<req.get('expires',0)):raise ValueError('expired/released boundary cannot rearm')
 if facts.get('predecessor_sha')!=req['sha'] or facts.get('active') is not True or not facts.get('unit') or facts.get('source_bound') is not True:raise ValueError('exact active source owner absent')
 if not 0<=stamp-facts.get('heartbeat_ts',0)<=90 or not 0<=stamp-facts.get('progress_ts',0)<=180:raise ValueError('integrator heartbeat/progress stale')
 bound=req.get('extension_owner')
 if bound and bound!=facts['unit']:raise ValueError('integrator owner changed')
 cap=min(float(not_after),float(req['created'])+3600)
 if stamp>=cap:raise ValueError('maximum boundary expired')
 return dict(req,expires=min(cap,max(req.get('initial_expires',req['expires']),stamp+75)),initial_expires=req.get('initial_expires',req['expires']),extension_owner=facts['unit'],extension_last_facts=facts)
