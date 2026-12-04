"""Area resource completion is independent of the still-required global full final.
Read-only admission for the normal hashed finisher; never closes global rows.
Call under the controller/finisher's existing campaign, hotspot and lane locks.
"""
from pathlib import Path
import hashlib,re,subprocess
import final_repair as F

def ready(root,run,ret,*,source_validator,aggregate_validator,gate_census,unit_state=None):
 try:
  validate(root,run,ret,source_validator=source_validator,aggregate_validator=aggregate_validator,gate_census=gate_census,unit_state=unit_state);return True
 except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):return False

def successor_reservations(root,run,reservations,owners,aggregate_sha,integrator_unit=None,require_registered_successor=True):
 """Validate a sealed subordinate collector without retiring its successor ownership."""
 successors={}
 registry_path=Path(root)/'shared/final-browser-leases.json'
 registered=F.read(registry_path).get('lanes',{}) if registry_path.exists() else {}
 F.need(isinstance(registered,dict),'full collector registry malformed')
 for lane in owners:
  entry=reservations.get(lane,{})
  if require_registered_successor and lane in registered:F.need('corrected_full_successor' in entry,'registered pending full successor reservation missing')
  if 'corrected_full_successor' not in entry:continue
  proof=entry['corrected_full_successor']
  F.need(isinstance(proof,dict) and Path(proof.get('integration_run','')).resolve()==run,'successor integration identity differs')
  try:
   import corrected_prepublication as P
  except ImportError as exc:raise ValueError('successor validator unavailable') from exc
  replacement=P.successor(root,lane,entry)
  F.need(isinstance(replacement,dict) and replacement.get('corrected_full_successor')==proof,'sealed successor reservation differs')
  F.need(replacement.get('recovery_unit')==proof.get('unit') and replacement['recovery_unit'] not in set(owners.values())|{integrator_unit},'successor unit identity differs')
  F.git(root,'merge-base','--is-ancestor',proof['sha'],aggregate_sha)
  successors[lane]=replacement
 return successors

def validate(root,run,ret,*,source_validator,aggregate_validator,gate_census,unit_state=None):
 root=Path(root).resolve();run=Path(run).resolve();cfg=F.configuration(root);state=unit_state or F.modules(root)[0].unit_state
 F.need(callable(source_validator) and callable(aggregate_validator) and callable(gate_census),'normal machine validators and authoritative gate census required')
 request=F.read(run/'approved-request.json');ref=request['failed_final_repair_transition'];path,_=F.artifact(root,ref)
 d,old,required_final,_,_=F.validate(root,path,state=state)
 F.need({k:v for k,v in request.items() if k!='failed_final_repair_transition'}==F.obj(root,d['approved_request']),'retirement source request changed after publication approval')
 F.need(run==Path(d['integration_run']).resolve(),'retirement integration run differs')
 F.need(required_final.get('status') in ('queued','running') or F.retained_obligation_closed(root,old,state=state),'global final obligation neither pending nor genuinely closed')
 F.git(root,'merge-base','--is-ancestor',d['aggregate_sha'],cfg['target_branch'])
 result=F.read(run/'result.json');manifest=F.read(run/'manifest.json');retpath=run/'retirement-request.json'
 F.need(F.read(retpath)==ret and result.get('retirement_request_sha256')==hashlib.sha256(retpath.read_bytes()).hexdigest(),'exact hashed retirement request differs')
 F.need(result.get('status')=='ready-for-retirement' and result.get('aggregate_sha')==ret.get('aggregate_sha')==d['aggregate_sha'],'published aggregate retirement identity differs')
 F.need(Path(ret['request_path']).resolve()==run/'approved-request.json','retirement approved request path differs')
 F.need(ret.get('request_sha256')==hashlib.sha256((run/'approved-request.json').read_bytes()).hexdigest(),'approved request hash differs')
 script=Path(ret['finish_script']).resolve();F.need(script.is_relative_to(run) and script.is_file() and hashlib.sha256(script.read_bytes()).hexdigest()==ret['finish_script_sha256'],'retirement transaction source differs')
 F.need(result.get('gate_manifest')==ret.get('gate_manifest'),'aggregate manifest differs')
 aggregate_validator(ret['gate_manifest'],root/cfg['repo_dir'],d['aggregate_sha'])
 F.need(state(manifest['unit'])=='inactive','integrator active or unknown')
 prefix=cfg.get('area_job_prefix','');F.need(re.fullmatch('[a-z0-9-]+',prefix),'configured area job prefix required')
 F.need(not gate_census(prefix+manifest['job_item']+'-'),'integrator gate jobs live or unknown')
 ids=set();owners={};sources=request['sources'];F.need(len(sources)==len({s['area'] for s in sources}),'duplicate approved source area')
 for source in sources:
  p=Path(source['proof_path']).resolve();F.need(p.is_relative_to(root) and hashlib.sha256(p.read_bytes()).hexdigest()==source['proof_sha256'],'approved source proof seal differs')
  verified=source_validator(p.parent,root/cfg['repo_dir'])
  F.need(verified['sha']==source['sha'] and set(verified['required_ids'])==set(source['required_ids']),'actual source readiness proof differs')
  producer=F.read(p.parent/'manifest.json');F.need(state(producer['unit'])=='inactive','producer active or unknown')
  F.need(not gate_census(prefix+source['area']+'-'),'producer gate jobs live or unknown')
  F.git(root,'merge-base','--is-ancestor',source['sha'],d['aggregate_sha'])
  lane=str(producer['lane']);F.need(lane not in owners,'approved source lane collision');owners[lane]=producer['unit'];ids.update(source['required_ids'])
 F.need(set(ret['retired_lanes'])==set(owners) and len(ret['retired_lanes'])==len(owners),'all and only approved source lanes must retire')
 F.need(set(ret['required_ids'])==ids and len(ret['required_ids'])==len(ids),'area retirement cannot close global or omit source obligations')
 leases=F.read(root/'shared/recovery-leases.json');reservations=F.read(root/'shared/lane-reservations.json')['lanes']
 successors=successor_reservations(root,run,reservations,owners,d['aggregate_sha'],manifest['unit'],require_registered_successor=required_final.get('status') in ('queued','running'))
 complete=F.read(run/'finish-exit.json') if (run/'finish-exit.json').exists() else None
 if complete:
  receipt=F.read(run/'retirement-result.json');F.need(complete.get('rc')==0 and receipt.get('aggregate_sha')==d['aggregate_sha'] and set(receipt.get('retired_lanes',[]))==set(owners),'completed retirement receipt differs')
  rows=F.queue(root)
  F.need(all(rows.get(i,{}).get('required') is True and rows[i].get('status')=='done' and rows[i].get('landed_sha')==d['aggregate_sha'] and rows[i].get('evidence') for i in ids),'area completion rows differ')
  F.need(all(l not in leases and (l not in reservations or l in successors and reservations[l]==successors[l]) for l in owners),'completed source lane still reserved or successor changed')
 else:
  for lane,owner in owners.items():
   F.need(lane in leases and lane in reservations,'source lane ownership missing')
   allowed={owner,manifest['unit']};F.need(leases[lane].get('unit') in allowed and reservations[lane].get('recovery_unit') in allowed,'foreign source lane ownership')
 return {'aggregate_sha':d['aggregate_sha'],'retired_lanes':sorted(owners),'required_ids':sorted(ids),'global_final_id':required_final['id'],'global_final_status':required_final['status'],'global_final_closed':False,'successor_reservations':successors}
