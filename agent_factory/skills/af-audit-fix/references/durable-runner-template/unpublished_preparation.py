"""Quarantined source-only diagnosis of an unpublished, genuinely observed failure.
Canonical leases, attempt counts, candidates, application stacks and verdicts stay
outside this namespace. Prepared edits need normal publication and eligibility.
"""
import hashlib,json,math,re,time
from pathlib import Path

def validate(control,final,packet,canonical_lease_hash,stamp):
    created,expires=control.get('created'),control.get('expires')
    if any(type(x)not in(int,float)or not math.isfinite(x)for x in(created,expires,stamp))or not created<=stamp<expires<=created+7200:raise ValueError('finite preparation authority required')
    sha=control.get('source')
    if control.get('schema')!=1 or control.get('owner_authorized')is not True or control.get('enabled')is not True or not re.fullmatch('[a-f0-9]{40}',sha or''):raise ValueError('exact enabled owner authority required')
    if final.get('tip')!=sha or final.get('round')!=control.get('round')or final.get('unpublished_audit',{}).get('accepted')is not False:raise ValueError('unpublished frozen source changed')
    cid=packet['case_id'];row=packet['verdict'];case=packet['case'];result=case['result'];run=row.get('run')
    if packet.get('source')!=sha or row.get('build')!=sha or row.get('round')!=final['round']or row.get('verdict')!='failed'or result.get('status')!='failed'or result.get('build')!=sha or not result.get('evidence'):raise ValueError('actual exact-source failure evidence required')
    if final.get('cases',{}).get(cid)!=row:raise ValueError('failure receipt changed')
    registered=(run==final.get('run')and final.get('registered')is True)or any(x.get('registered')is True and x.get('run')==run and cid in x.get('ids',[])for x in final.get('aux_runs',[]))
    if not registered or packet.get('canonical_lease_sha256')!=canonical_lease_hash:raise ValueError('registered observation and unchanged canonical lease required')
    if type(control.get('critical_lane'))is not int or control['critical_lane']<1:raise ValueError('configured critical lane required')
    if type(control.get('max_workers'))is not int or not 1<=control['max_workers']<=6:raise ValueError('bounded writer count required')
    return sha

def read(path):return json.loads(Path(path).read_text())
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def context(root,case):
    root=Path(root);control=read(root/'shared/unpublished-preparation-control.json');sha=control.get('source','');namespace=root/'shared/unpublished-preparation'/sha[:12];packet_file=namespace/'packets'/(case+'.json')
    if not re.fullmatch('[A-Za-z0-9_.-]+',case):raise ValueError('safe exact case identity required')
    if digest(packet_file)!=control.get('packets',{}).get(case):raise ValueError('sealed failure packet required')
    packet=read(packet_file);canonical=root/'shared/repair-leases'/(case+'.json');validate(control,read(root/'shared/final-recheck.json'),packet,digest(canonical),time.time())
    import prepublication_audit as PA
    authority=PA.authority(root)
    if not authority or authority[1]['sha']!=sha:raise ValueError('current exact candidate authority required')
    return dict(control=control,packet=packet,root=root,namespace=namespace,sha=sha,tree=root/'repair-preparation'/sha[:12],branch='audit-preparation/'+sha[:12])

def bind_worker(rq,case,ctx):
    """Worker-local bindings only; never run the canonical dispatcher in this scope."""
    import fcntl,subprocess
    root,ns,tree,sha=ctx['root'],ctx['namespace'],ctx['tree'],ctx['sha'];control=ctx['control']
    def git(*args):return subprocess.check_output(['git','-C',str(tree),*args],text=True).strip()
    if git('rev-parse','HEAD')!=sha or git('branch','--show-current')!=ctx['branch']:raise ValueError('quarantine worktree/source differs')
    # A fresh caller must separately prove critical readiness and the normal projected floor.
    ready=root/control['critical_ready_receipt']['path']
    proof=read(ready);checked=proof.get('checked_at');stamp=time.time()
    if type(checked)not in(int,float)or not math.isfinite(checked)or not 0<=stamp-checked<=30:raise ValueError('fresh current critical readiness proof required')
    current_source=subprocess.check_output(['git','-C',str(root/'lanes'/str(control['critical_lane'])/'target'),'rev-parse','HEAD'],text=True).strip()
    if current_source!=sha:raise ValueError('current critical source changed')
    if digest(ready)!=control['critical_ready_receipt']['sha256']or proof.get('ready')is not True or proof.get('source')!=sha or str(proof.get('lane'))!=str(control['critical_lane']) or proof.get('cold_reservation_released')is not True:raise ValueError('critical readiness/reservation release proof required')
    if control['expires']-time.time()<90:raise ValueError('insufficient bounded preparation time')
    balance=rq.rj(root/'shared/balance.json',{});floor=max(rq.MEM_FLOOR_MB,int(balance.get('mem_floor_mb',rq.MEM_FLOOR_MB)))+rq.warming_recheck_reserve_mb(balance)
    live=rq.running_workers()
    if len(live)>=control['max_workers']or rq.mem_avail_mb()-rq.TURN_RESERVE_MB<floor:raise ValueError('normal projected writer floor/cap refused')
    ns.mkdir(parents=True,exist_ok=True)
    admission=(ns/'admission.lock').open('a');fcntl.flock(admission,fcntl.LOCK_EX|fcntl.LOCK_NB)
    for name in('fix-handoff','repair-leases','repair-candidates','file-claims','turns'):(ns/name).mkdir(parents=True,exist_ok=True)
    rq.SH=ns;rq.HANDOFF=ns/'fix-handoff';rq.LEASE=ns/'repair-leases';rq.CAND=ns/'repair-candidates';rq.CLAIMS=ns/'file-claims';rq.PREPARATION_TURNS=ns/'turns';rq.pin_sha=lambda:sha
    for name in('SH','HANDOFF','LEASE','CAND'):
        if hasattr(rq.AL,name):setattr(rq.AL,name,getattr(rq,name))
    rq.AL.WORK=tree;rq.AL.WORK_BRANCH=ctx['branch']
    def source_tree(_case):
        if git('rev-parse','HEAD')!=sha:raise ValueError('preparation source changed')
        lock=(ns/'work.lock').open('a');fcntl.flock(lock,fcntl.LOCK_SH);return lock,tree
    def refuse(*args,**kwargs):raise RuntimeError('quarantined source preparation cannot verify, gate, publish or use an application stack')
    rq.take_tree=source_tree;rq.use_stack=refuse;rq.finish=refuse;rq.pipeline=refuse;rq.kick_gate_steps=refuse
    hand=dict(ctx['packet']['case_packet']);hand['quarantined_unpublished']=True;rq.wj(rq.HANDOFF/(case+'.json'),hand)
    lease=dict(ctx['packet']['canonical_lease']);lease.update(state='running',started=time.time(),preparation_only=True,quarantined_unpublished=True,auto_handson_active=False,owner_hands_on=False)
    rq.wj(rq.LEASE/(case+'.json'),lease)
    budget=rq.WP.model_budget
    rq.WP.model_budget=lambda lease,total_s:min(budget(lease,total_s),max(60,int(control['expires']-time.time()-30)))
    try:return rq.worker(case)
    finally:admission.close()
