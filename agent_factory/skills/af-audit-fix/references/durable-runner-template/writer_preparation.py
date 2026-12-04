"""Source-only repair preparation while a frozen verification lane is occupied.
Preparation never verifies, publishes, refunds, or creates another attempt.
The host adapter must validate exact source ownership and archive owned edits.
"""
import json
from pathlib import Path
import re


def eligible(hand, context):
    result = hand.get('case', {}).get('result', {})
    return (context is not None and hand.get('build') == context['sha']
            and result.get('build') == context['sha'] and result.get('status') == 'failed'
            and isinstance(result.get('evidence'), list) and bool(result['evidence']))


def continuation(lease, total_s):
    p = lease.get('preparation', {})
    used = p.get('used_seconds')
    return (lease.get('state') == 'prepared' and p.get('phase') == 'prepared'
            and isinstance(p.get('turn'), str) and Path(p['turn']).is_dir()
            and p.get('attempt') == lease.get('attempts')
            and isinstance(used, (int, float)) and 0 <= used < total_s - 60)


def complete(lease, turn, ref, files, source_sha, started, stamp, total_s):
    if lease.get('state') != 'running' or not lease.get('preparation_only'):
        raise ValueError('only an owned running preparation can be archived')
    if not re.fullmatch('[a-f0-9]{40}', source_sha) or not Path(turn).is_dir():
        raise ValueError('exact source and retained preparation turn required')
    used = max(0, int(stamp - started))
    if used >= total_s - 60:
        raise ValueError('preparation exhausted aggregate attempt time; coordinator review required')
    p = dict(phase='prepared', attempt=lease['attempts'], turn=str(turn), ref=ref,
             files=list(files), used_seconds=used, prepared_ts=stamp, source_sha=source_sha, verified=False)
    out = dict(lease, state='prepared', preparation=p, next_at=0, preparation_only=False,
               last_note='Repair prepared; browser verification and normal gates still required')
    return out


def model_budget(lease, total_s, preparation_cap_s=480):
    if lease.get('preparation_only'):
        return min(preparation_cap_s, total_s // 2)
    return max(60, total_s - int(lease.get('preparation', {}).get('used_seconds', 0)))


def read(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def waits(root, since, stamp, min_age_s=120):
    """Diagnostic only: confirmed frozen failures blocked by the whole writer hold.
    No claim of free capacity; actual starts still reserve warming/model memory.
    """
    shared = Path(root) / 'shared'
    early = read(shared / 'early-audit-overlap.json', {})
    control = read(shared / 'writer-preparation-control.json', {})
    if early.get('phase') != 'active' or not re.fullmatch('[a-f0-9]{40}', early.get('sha', '')):
        return []
    if control.get('enabled') is True and control.get('sha') == early['sha']:
        return []
    rows = []
    for path in (shared / 'fix-handoff').glob('*.json'):
        hand = read(path, {}); lease = read(shared / 'repair-leases' / path.name, {})
        ts = max(float(lease.get('final_pass_ts') or 0), path.stat().st_mtime)
        if (eligible(hand, early) and lease.get('state', 'new') in ('new', 'retry')
                and int(lease.get('attempts', 0)) < int(lease.get('attempt_cap', 2))
                and since <= ts <= stamp - min_age_s):
            rows.append(dict(case=path.stem, sha=early['sha'], ts=ts, waited_s=int(stamp-ts)))
    return rows
