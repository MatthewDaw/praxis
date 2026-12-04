"""Diagnose network-only vetoes of actual normal native positive assertions.
Read only: never changes a verdict, grants a replay or validates a latency claim.
"""
from pathlib import Path
import hashlib,json,re

def load(p):return json.loads(Path(p).read_text())
def inspect(closure,root):
 closure=Path(closure).resolve();root=Path(root).resolve()
 if not closure.is_relative_to(root):return None
 try:
  d=load(closure);td=closure.parent
  if d.get('quiet_positive') is not False:return None
  expected={'base':d['base_sha'],'candidate':d['candidate_sha']}
  if any(not re.fullmatch('[a-f0-9]{40}',x or '') for x in expected.values()):return None
  reports=d['actual_live_reports']
  if len(reports)!=2:return None
  windows=d['casewindows'];total=0;events=0;proof=[]
  for side,path in zip(['base','candidate'],reports):
   p=Path(path).resolve()
   if not p.is_relative_to(root):return None
   m=load(str(p)+'.meta.json');r=load(p);w=windows[side]
   if m.get('sha')!=expected[side] or m.get('source')!='live' or m.get('complete') is not True or m.get('errors') or m.get('unreported_files'):return None
   if not r or any(v not in ('passed','expected','skipped','pending','disabled','todo') for v in r.values()):return None
   cases=w['cases']
   if w.get('source_sha')!=expected[side] or w.get('complete') is not True or not cases or set(cases)!=set(w['test_ids']) or not w.get('new_source_native_verification'):return None
   for identity,case in cases.items():
    # This detector cannot certify a target timing measurement. Require a separate
    # case-specific timing review instead of diagnosing it as a positive-only veto.
    if re.search(r'latency|speed|load.time|response.time|target.*ms|timing',identity,re.I):return None
    if case.get('status')!='passed' or r.get(identity) not in ('passed','expected') or case.get('source_sha')!=expected[side]:return None
    c=case['finite_execution_census']
    if c.get('rc')!=0 or c.get('valid_json') is not True or not isinstance(c.get('events'),list):return None
    total+=1;events+=len(c['events'])
   proof.extend([p,Path(str(p)+'.meta.json')])
  if not events:return None
  logs=[p for p in td.glob('*.log') if p.is_file() and p.resolve().is_relative_to(root)]
  veto=[]
  for p in logs:
   s=p.read_text(errors='replace')
   if 'quiet-positive proof incomplete' in s and 'AssertionError:' in s and s.rstrip().endswith('EXIT=1'):veto.append(p)
  if not veto:return None
  rows=[json.loads(x) for x in (td/'gate-timings.jsonl').read_text().splitlines() if x.strip()]
  latest={x.get('name'):x for x in rows if x.get('tier')=='browser'}
  failed=[x for x in latest.values() if x.get('rc')==1 and not any(x.get(k) for k in ['pending','skipped','override'])]
  if not failed:return None
  return {'turn_dir':str(td),'source_sha':expected['candidate'],'base_sha':expected['base'],'native_positive_cases':total,'observed_network_events':events,'veto_logs':[str(p) for p in veto],'closure_sha256':hashlib.sha256(closure.read_bytes()).hexdigest(),'ts':max(p.stat().st_mtime for p in veto),'diagnosis_only':True,'latency_or_failed_assertion_rescue_authorized':False,'raw_evidence_unchanged':True}
 except (OSError,ValueError,KeyError,TypeError,AttributeError):return None

def collect(root,campaign_dir='debt-campaign'):
 root=Path(root);paths=list((root/campaign_dir/'turns').glob('*/*/native-browser-closure.json'))+list((root/'shared').glob('*/families/*/fu*/turn-*/native-browser-closure.json'))
 return [r for p in paths if (r:=inspect(p,root))]
