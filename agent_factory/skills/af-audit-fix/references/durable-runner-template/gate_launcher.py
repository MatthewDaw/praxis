"""Admission-aware normal gate supervision; never a sweep-wide launch waiver."""
import os,re,subprocess,sys
from pathlib import Path
import pipeline_core as core

def due_cases(gate):
    return [p.stem for p in sorted(gate.p.candidates.glob('*.json'))
            if float(core.rj(p,{}).get('next_gate_at') or 0)<=core.now()
            and gate.stream_sweep_admission(p.stem)[0]]

def launch_due(gate,unit,*,run=None,state=None,manager=None):
    """Recheck per-case admission, then launch the ordinary locked gate CLI.
    The CLI claims and revalidates cases itself; no candidate is pre-settled here.
    External dispatchers call this instead of suppressing all kicks during sweeps.
    """
    if not re.fullmatch(r'[A-Za-z0-9_@.-]+',unit or ''):raise ValueError('explicit valid gate unit required')
    due=due_cases(gate)
    if not due:return {'launched':False,'why':'no currently admitted due candidate'}
    import final_browser
    exact=unit if unit.endswith('.service') else unit+'.service'
    live=(state or final_browser.unit_state)(exact)
    if live=='active':return {'launched':False,'why':'normal gate unit already active'}
    if live!='inactive':raise ValueError('normal gate unit state unknown')
    runner=run or subprocess.run
    host=manager if manager is not None else os.environ.get('AUDIT_HOST_MANAGER','')
    control=['systemd-run','--user']+(['--machine='+host] if host else [])
    command=control+['--unit='+exact.removesuffix('.service'),'--collect','-p','MemoryMax='+str(int(gate.cfg['check_mem_mb'])+512)+'M','-p','RuntimeMaxSec='+str(int(gate.cfg['loop_s'])+60),'-p','Nice=5',sys.executable,str(Path(__file__).with_name('landing_gate.py')),'--root',str(gate.root),'land','--slot',str(gate.slot)]
    result=runner(command,capture_output=True,text=True,timeout=60)
    if result.returncode:raise ValueError('normal supervised gate launch failed')
    return {'launched':True,'unit':exact,'cases':due,'command':command}
