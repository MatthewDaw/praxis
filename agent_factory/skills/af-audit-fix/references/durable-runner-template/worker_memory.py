"""Read-only observations of one explicitly declared source-bound managed worker."""
import json,re,subprocess
from pathlib import Path

def parse_observation(show,status,declared,stamp,host_mb):
    fields=dict(line.split('=',1) for line in show.splitlines() if '=' in line)
    try:
        unit=declared['unit'];sha=declared['sha'];started=float(declared['started'])
        if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',unit) or not re.fullmatch('[a-f0-9]{40}',sha):return None
        if fields.get('Id')!=unit or fields.get('ActiveState')!='active':return None
        current=int(fields['MemoryCurrent']);maximum=int(fields['MemoryMax'])
        if not 0<maximum<2**60 or not 0<=started<=stamp or current<0:return None
        # Only the unit's own process census; unrelated model/browser workloads are not cold setup.
        task='checkout' if re.search(r'\bgit(?: -C \S+)? (?:worktree add|reset --hard)',status) else 'dependency-copy' if re.search(r'\bcp -a .*node_modules',status) else None
        return dict(unit=unit,sha=sha,started=started,ts=stamp,active=True,memory_current=current,memory_max=maximum,elapsed_s=round(stamp-started,1),host_mb=int(host_mb),task=task)
    except (ValueError,TypeError,KeyError):return None

def collect(root,declared,stamp,manager=()):
    """Unknown manager/ownership/data simply supplies no observation, never a resource action."""
    try:
        # Validate before constructing any manager command.
        unit=declared['unit']
        if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',unit):return []
        rows=[];path=Path(root)/'shared/worker-memory-samples.jsonl'
        if path.exists():
            for line in path.read_text().splitlines():
                row=json.loads(line)
                if row.get('unit')==unit and row.get('sha')==declared['sha'] and row.get('started')==declared['started']:rows.append(row)
        command=['systemctl','--user',*manager]
        result=subprocess.run(command+['show',unit,'--property=Id,ActiveState,MemoryCurrent,MemoryMax'],capture_output=True,text=True,timeout=10)
        if result.returncode:return rows
        status=subprocess.run(command+['status',unit,'--no-pager','--full'],capture_output=True,text=True,timeout=10)
        if status.returncode:return rows
        fields=dict(line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines() if ':' in line)
        row=parse_observation(result.stdout,status.stdout,declared,stamp,int(fields['MemAvailable'].split()[0])//1024)
        if row:rows.append(row)
        return rows
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):return []

def capped(rows,since,stamp):
    found={}
    for row in rows:
        try:
            current=int(row['memory_current']);maximum=int(row['memory_max']);ts=float(row['ts'])
            if (not row.get('active') or row.get('task') not in ('checkout','dependency-copy') or not since<=ts<=stamp
                or not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',row['unit']) or not re.fullmatch('[a-f0-9]{40}',row['sha'])
                or not 0<maximum<2**60 or current<maximum*.98 or float(row['elapsed_s'])<60 or int(row['host_mb'])<6500):continue
            key=(row['unit'],row['sha'],row['started']);found[key]=row
        except (ValueError,TypeError,KeyError):continue
    return list(found.values())


def dependency_copies(rows,since,stamp):
    found={}
    for row in rows:
        try:
            if (row.get('active') is True and row.get('task')=='dependency-copy' and since<=float(row['ts'])<=stamp
                and re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',row['unit']) and re.fullmatch('[a-f0-9]{40}',row['sha'])):
                found[(row['unit'],row['sha'],row['started'])]=row
        except (ValueError,TypeError,KeyError):continue
    return list(found.values())
