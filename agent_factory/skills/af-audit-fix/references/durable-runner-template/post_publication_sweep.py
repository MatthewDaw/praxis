"""Admit an independent deferred first sweep after verified repair publication.
This changes scheduling only. Verdict, gate, repair and completion rules stay owned
by their existing validators. A single source-bound partial slice supplies scope.
"""
import hashlib,json,subprocess,sys
from pathlib import Path

def read(p):return json.loads(Path(p).read_text())
def need(ok,why):
 if not ok:raise ValueError(why)

def scope(fr,authority):
 need(authority.get('schema')==1 and authority.get('enabled') is True and authority.get('owner_authorized') is True,'explicit overlap authority absent')
 need(fr.get('mode')=='rounds' and fr.get('phase')=='fix' and not any(fr.get('windows',{}).values()),'not an idle source boundary')
 old=authority['old_sha'];boundary=authority['boundary_id'];ids=authority['required_ids']
 need(fr.get('tip')==old and isinstance(ids,list) and ids and len(ids)==len(set(ids)),'authority source/scope differs')
 slices=[s for s in fr.get('publication_slices',[]) if s.get('id')==boundary and s.get('sha')==old]
 need(len(slices)==1,'exact partial slice absent');event=slices[0]
 need(event.get('run')==fr.get('run') and event.get('round')==fr.get('round'),'partial run/round differs')
 need(event.get('complete') is False and event.get('fresh_gate_pass') is False and event.get('unchecked_ids')==sorted(ids),'unchecked slice scope differs')
 for identity in ids:
  row=fr.get('publication_deferred',{}).get(identity,{})
  need(row.get('required') is True and row.get('source_sha')==old and row.get('boundary_id')==boundary,'deferred obligation differs')
 census=event.get('census',{})
 need(all(census.get(k) is True for k in ['models_inactive','claims_released','controllers_inactive','canonical_locks_free']) and census.get('pending_submissions') is False,'prior checker retirement unproven')
 return old,ids

def admit(root,fr,authority,repair):
 root=Path(root).resolve();old,ids=scope(fr,authority)
 rows=repair.queue(root);cfg=repair.configuration(root);row=rows[cfg['queue_prefix']+old]
 path,_=repair.artifact(root,row['repair_transition'])
 sealed,_=repair.artifact(root,authority['partial_slice'])
 need(fr.get('publication_boundary_proof')==authority['partial_slice'] and read(sealed)==fr['publication_slices'][-1],'sealed partial slice differs')
 transition,*_=repair.validate(root,path)
 need(transition['old_sha']==old,'retained failed source differs')
 tip=repair.git(root,'rev-parse',cfg['target_branch']);new=transition['aggregate_sha']
 need(tip!=old,'corrected source not published')
 repair.git(root,'merge-base','--is-ancestor',new,tip)
 return {'kind':'published-repair-deferred-first-sweep','old_sha':old,'aggregate_sha':new,'sweep_sha':tip,'boundary_id':authority['boundary_id'],'required_ids':sorted(ids),'transition':{'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()},'scheduling_only':True}

def ready(root,fr):
 try:
  root=Path(root).resolve();sys.path.insert(0,str(root/'debt-campaign'))
  import final_repair
  return admit(root,fr,read(root/'shared/post-publication-sweep.json'),final_repair)
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return None

def corrected_base_reserved(root):
 """A genuinely registered corrected final can replace the old pending5 hold.
 Other audit lanes still use their normal memory, reservation and four-slot locks.
 """
 try:
  root=Path(root).resolve();sys.path.insert(0,str(root/'debt-campaign'))
  import corrected_final
  _,spec=corrected_final.authority(root)
  return corrected_final.authorization(root,spec['sha'],spec['tree'],spec['turn_dir']) is True
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return False
