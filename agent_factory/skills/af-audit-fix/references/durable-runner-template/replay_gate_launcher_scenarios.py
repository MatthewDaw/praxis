"""Normal gate unit starts obey the same per-case frozen-sweep and lane ownership admission."""
import subprocess
from unittest.mock import patch

def sc_streamed_gate_normal_supervised_launcher(e):
    fp=e.fake();fp.candidate(e.core,'C1',{'apps/web/src/team.js':"export const saved = 'ok'\n"})
    gate=e.mod('landing_gate').Gate(fp.root,fp.gate_cfg,fp.pipeline_cfg)
    launcher=e.mod('gate_launcher');commands=[]
    def run(cmd,**kw):commands.append(cmd);return subprocess.CompletedProcess(cmd,0,'','')
    with patch.object(gate,'stream_sweep_admission',return_value=(True,'pinned exact failure',{})):
        out=launcher.launch_due(gate,'test-normal-gate',run=run,state=lambda unit:'inactive')
    assert out['launched'] and len(commands)==1 and commands[0][0]=='systemd-run'
    assert commands[0][-5:]==['--root',str(gate.root),'land','--slot','1']
    assert '--unit=test-normal-gate' in commands[0] and any(x.startswith('MemoryMax=') for x in commands[0]) and any(x.startswith('RuntimeMaxSec=') for x in commands[0])
    commands.clear()
    with patch.object(gate,'stream_sweep_admission',return_value=(False,'early repair stack held',{})):
        assert not launcher.launch_due(gate,'test-normal-gate',run=run,state=lambda unit:'inactive')['launched']
    assert not commands,'paused/stale/early-held candidate started a gate unit'
    with patch.object(gate,'stream_sweep_admission',return_value=(True,'pinned',{})):
        try:launcher.launch_due(gate,'test-normal-gate',run=run,state=lambda unit:'unknown')
        except ValueError:pass
        else:raise AssertionError('unknown unit ownership started duplicate gate')
        assert not launcher.launch_due(gate,'test-normal-gate',run=run,state=lambda unit:'active')['launched']
    assert not commands
    source=(e.bindir/'landing_gate.py').read_text()
    assert 'gate_launcher.launch_due' in source and 'sub.add_parser("kick"' in source,'normal command omitted admission-aware kickoff'

SCENARIOS=[sc_streamed_gate_normal_supervised_launcher]
