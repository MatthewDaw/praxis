"""Explicit frozen candidate audit; results stay provisional until genuine publication."""
import fcntl,hashlib,json,math,re,subprocess,sys,time
from pathlib import Path

def read(path):return json.loads(Path(path).read_text())
def need(ok,why):
 if not ok:raise ValueError(why)
def ref(path):
 path=Path(path).resolve();return dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
def pending(fr):return isinstance(fr.get('unpublished_audit'),dict) and fr['unpublished_audit'].get('accepted') is not True

def control(row,*,stamp):
 need(row.get('schema')==1 and row.get('enabled') is True and row.get('owner_authorized') is True,'explicit candidate audit authority absent')
 start,end=row.get('created'),row.get('until')
 need(all(type(x) in (int,float) and math.isfinite(x) for x in (start,end,stamp)) and start<=stamp<end<=start+7200,'candidate audit authority expired/invalid')
 need(all(isinstance(row.get(k),str) and re.fullmatch('[a-f0-9]{40}',row[k]) for k in ['source_sha','source_base']) and row['source_sha']!=row['source_base'],'exact candidate/base required')
 lanes=row.get('lanes');need(isinstance(lanes,list) and lanes and len(lanes)==len(set(lanes)) and all(isinstance(x,str) and re.fullmatch('[0-9]+',x) for x in lanes),'explicit unique configured audit lanes required')
 return row

def authority(root,*,stamp=None):
 root=Path(root).resolve();sys.path.insert(0,str(root/'debt-campaign'))
 path=root/'shared/prepublication-audit-authority.json';row=control(read(path),stamp=time.time() if stamp is None else stamp)
 import corrected_final as C,corrected_prepublication as P,final_repair as R
 approved,spec=C.authority(root);need(row['corrected_spec']==approved['spec'] and spec['sha']==row['source_sha'] and spec.get('prepublication') is True,'candidate audit/native frozen authority differs')
 # Reuse the actual three gate and immutable isolated source validators.
 F,_=R.modules(root);P.validate(root,spec,state=F.unit_state)
 native=R.obj(root,spec['source_approval']);need(not set(row['lanes']).intersection({str(spec['lane']),str(native['integrator_browser_lane']),str(native.get('dedicated_full_lane','3'))}),'audit lanes overlap native/integrator ownership')
 return row,spec,ref(path)

def ready(root,fr):
 try:
  root=Path(root).resolve();row,spec,sealed=authority(root)
  import final_repair as R,post_publication_sweep as S
  scoped=read(root/'shared/post-publication-sweep.json');old,ids=S.scope(fr,scoped)
  need(R.obj(root,spec['preparation'])['old_sha']==old,'candidate audit names another predecessor')
  need(fr.get('publication_boundary_proof')==scoped['partial_slice'] and R.obj(root,scoped['partial_slice'])==fr['publication_slices'][-1],'retained95 sealed slice differs')
  need(R.git(root,'rev-parse',R.configuration(root)['target_branch'])==row['source_base'],'candidate base moved')
  return dict(kind='unpublished-frozen-first-sweep',sweep_sha=row['source_sha'],old_sha=old,required_ids=sorted(ids),authority=sealed,corrected_spec=row['corrected_spec'],source_base=row['source_base'],lanes=row['lanes'],accepted=False,scheduling_only=True)
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return None

def accepted(root,fr):
 """Only the unchanged complete repair validator can promote provisional results."""
 if not pending(fr):return False
 try:
  root=Path(root).resolve();sys.path.insert(0,str(root/'debt-campaign'));import final_repair as R
  proof=fr['unpublished_audit'];R.artifact(root,proof['authority']);spec=R.obj(root,proof['corrected_spec'])
  need(spec['sha']==proof['sweep_sha']==fr['tip'],'provisional source differs')
  row=R.queue(root)[R.configuration(root)['queue_prefix']+proof['old_sha']];path,_=R.artifact(root,row['repair_transition']);transition,*_=R.validate(root,path)
  need(transition['aggregate_sha']==fr['tip'] and transition['old_sha']==proof['old_sha'],'another candidate published')
  R.git(root,'merge-base','--is-ancestor',fr['tip'],R.configuration(root)['target_branch'])
  return dict(transition=ref(path),accepted_ts=time.time(),accepted=True)
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return False

def promote(fr,receipt):
 need(pending(fr) and receipt.get('accepted') is True,'verified publication receipt required')
 for identity,row in fr.get('unpublished_passes',{}).items():
  if row.get('build')==fr.get('tip') and row.get('run')==fr.get('run') and row.get('round')==fr.get('round') and row.get('verdict')=='passed' and fr.get('cases',{}).get(identity)==row:
   fr.setdefault('passed',{})[identity]={k:v for k,v in row.items() if k not in ('orig','verdict')};fr.get('publication_deferred',{}).pop(identity,None)
 fr['unpublished_audit'].update(receipt)
 return fr

def publication_compatible(root,sha):
 """Normal generic frozen registry proves each window independently immutable."""
 try:
  root=Path(root).resolve();row,spec,sealed=authority(root);fr=read(root/'shared/final-recheck.json')
  need(pending(fr) and fr['tip']==sha==row['source_sha'] and fr.get('mode')=='rounds' and fr.get('phase')=='sweep','not this frozen candidate sweep')
  need(fr['unpublished_audit']['authority']==sealed and fr['unpublished_audit']['corrected_spec']==row['corrected_spec'],'sweep authority changed')
  import final_repair as R,sweep_gate as G
  from types import SimpleNamespace
  need(R.git(root,'rev-parse',R.configuration(root)['target_branch'])==row['source_base'],'publication CAS base changed')
  p=SimpleNamespace(root=root,sh=root/'shared');meta,directory,config,registry=G.paths(p,fr)
  manifest=read(Path(spec['integration_run'])/'manifest.json');foreign={Path(spec['tree']).resolve(),Path(manifest['worktree']).resolve()}
  with G.lock(directory/'registry.lock',shared=True):
   need(read(config)==meta,'frozen configuration changed');state=read(registry);need(all(state.get(k)==v for k,v in meta.items()) and isinstance(state.get('windows'),dict) and state['windows'],'unknown window registry');seen=set()
   for lane,window in state['windows'].items():
    ids=window.get('cases');need(lane in row['lanes'] and window.get('run')==fr['run'] and isinstance(ids,list) and ids and len(ids)==len(set(ids)) and not seen.intersection(ids),'foreign/overlapping window');seen.update(ids)
    need(set(ids)<=set(fr.get('run_cases',[])+fr.get('run_neighbors',[])),'foreign case membership')
    lane_dir=root/'lanes'/lane;tree=(lane_dir/'target').resolve(strict=True);need(tree.is_relative_to(root) and tree not in foreign and (lane_dir/'state/build').read_text().strip()==sha,'mutable/foreign source')
    for args,wanted in [(['rev-parse','HEAD'],sha),(['status','--porcelain'],'')]:
     result=G._git(tree,*args);need(result.returncode==0 and result.stdout.strip()==wanted,'dirty/changed source')
    need(G._git(tree,'symbolic-ref','-q','HEAD').returncode==1 and G._live(directory/('lane-'+lane+'.lock')),'attached/unowned source')
  return True
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return False
