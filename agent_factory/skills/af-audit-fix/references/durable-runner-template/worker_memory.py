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

def archived_ooms(root,stamp):
    """Only sealed, declared final browser jobs; never enumerate foreign services."""
    import unit_content as U
    root=Path(root).resolve();path=root/'shared/worker-oom-events.jsonl';out=[]
    try:lines=path.read_text().splitlines()
    except OSError:return out
    for line in lines:
        try:
            row=json.loads(line)
            if row.get('schema')!=1:continue
            values={}
            for key in ('declared_lease','job','native_metadata','journal'):
                source=Path(row[key]['path']).resolve()
                if not source.is_relative_to(root):raise ValueError('foreign resource evidence')
                U.checked_artifact(row[key])
                values[key]=U.read(source)
            lease,job,meta=values['declared_lease'],values['job'],values['native_metadata'];unit=job['unit'];sha=lease['sha'];started=float(job['started'])
            if (lease.get('owner')!='final-gate' or unit not in lease.get('lanes',{}).values() or not re.fullmatch('[a-f0-9]{40}',sha)
                or not re.fullmatch(r'[a-z0-9-]+\.service',unit) or meta.get('sha')!=sha or meta.get('kind')!='playwright'
                or job.get('turn_dir')!=lease.get('turn_dir')):continue
            events=[(int(e['__REALTIME_TIMESTAMP'])/1000000,str(e.get('message',''))) for e in values['journal'].get(unit,{}).get('rows',[])]
            if not any(abs(ts-started)<5 and message.startswith('Started '+unit) for ts,message in events):continue
            killed=[ts for ts,message in events if message.startswith(unit+':') and "Failed with result 'oom-kill'" in message and started<=ts<=stamp]
            if len(killed)!=1 or not started<=float(meta.get('ts',0))<=killed[0]:continue
            peak=None
            for _,message in events:
                match=re.search(r'([0-9.]+)([KMGT]) memory peak',message)
                if match:peak=round(float(match[1])*{'K':1/1024,'M':1,'G':1024,'T':1024**2}[match[2]],1)
            out.append(dict(unit=unit,sha=sha,started=started,ts=killed[0],verified_native_oom=True,memory_peak_mb=peak,proof=row))
        except (OSError,ValueError,TypeError,KeyError,AttributeError):continue
    return out

def ooms(rows,since,stamp):
    found={}
    for row in rows:
        try:
            if row.get('verified_native_oom') is True and since<=float(row['ts'])<=stamp and re.fullmatch(r'[a-z0-9-]+\.service',row['unit']) and re.fullmatch('[a-f0-9]{40}',row['sha']):found[(row['unit'],row['sha'],row['started'])]=row
        except (ValueError,TypeError,KeyError):continue
    return list(found.values())
