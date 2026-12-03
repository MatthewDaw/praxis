#!/usr/bin/env python3
"""Silent-partial-replay guard (row 139; env: GATE_STRIP_PREFIX, REPLAY_PROJECT_SUBDIR, REPLAY_PLAYWRIGHT_CONFIG). Generate Playwright replay selectors and validate --list before a live replay.

plan --base ORIGINAL --cand RAW_CANDIDATE --side base|candidate --json PLAN
     [--base-rerun COMPLETED --cand-rerun COMPLETED]
validate --plan PLAN --report LIST_REPORT
list --plan PLAN --tree WORKTREE --out LIST_REPORT
run --plan PLAN --tree WORKTREE --out LIVE_REPORT

Already executed cases are omitted per tree. Every run first collects the exact
identity set without a browser. run then executes only that validated selection.
No lane or application process is started by this helper.
"""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

import gate_compare as GC

PROJ = os.environ.get("REPLAY_PROJECT_SUBDIR", "")   # npm project directory below the tree root ("" = the root)
PW_CONFIG = os.environ.get("REPLAY_PLAYWRIGHT_CONFIG", "playwright.config.ts")   # relative to that project


def cases(report):
    d = json.loads(Path(report).read_text())
    if not isinstance(d, dict) or 'suites' not in d or d.get('errors'):
        raise ValueError('an error-free raw Playwright JSON report is required')
    out = {}

    def walk(suites, trail):
        for s in suites:
            titles = trail + ([s['title']] if s.get('title') else [])
            for sp in s.get('specs', []):
                file = (sp.get('file') or s.get('file', ''))
                file = file.split(GC.STRIP)[-1] if GC.STRIP else file
                for test in sp.get('tests', []):
                    project = test.get('projectName', '')
                    tid = f"{file}::{' > '.join(titles + [sp['title']])}::{project}"
                    if not file or not isinstance(sp.get('line'), int) or sp['line'] < 1:
                        raise ValueError('missing source location: ' + tid)
                    if tid in out:
                        raise ValueError('ambiguous duplicate test identity: ' + tid)
                    out[tid] = {'selector': f"{file}:{sp['line']}", 'title': sp['title'], 'project': project}
            walk(s.get('suites', []), titles)

    walk(d['suites'], [])
    return out


def plan(base, candidate, base_rerun=None, cand_rerun=None, side='candidate'):
    b, c = GC.load(base), GC.load(candidate)
    if GC.coverage_errors(b, c):
        raise ValueError('original reports have incomplete coverage')
    wanted = set(GC.differing(b, c, []))
    prior_b, prior_c = GC.load(base_rerun), GC.load(cand_rerun)
    if side not in ('base', 'candidate'):
        raise ValueError('side must be base or candidate')
    for receipt in (base_rerun, cand_rerun):
        if receipt:
            meta = Path(str(receipt) + '.meta.json')
            if meta.exists() and json.loads(meta.read_text()).get('source') != 'live':
                raise ValueError('prior replay must be live, not cache-sourced')
    prior = prior_b if side == 'base' else prior_c
    done = {t for t in wanted if prior.get(t) in GC.BAD | GC.PASS}
    ids = sorted(wanted - done)
    if not ids:
        raise ValueError('no unexecuted differing tests remain; never run an empty selection')
    entries = cases(candidate)
    if any(t not in entries for t in ids):
        raise ValueError('raw candidate report cannot locate every differing identity')
    # Playwright --test-list trims title tokens, so it cannot select generated
    # titles ending in spaces. File/line plus a tag-aware leaf matcher preserves
    # the exact title bytes. --list equality rejects ambiguous duplicate titles.
    grep = '|'.join('(?:^| )' + re.escape(entries[t]['title']) + r'(?: @\S+)*$' for t in ids)
    return {'side': side, 'ids': ids, 'completed_ids': sorted(done),
            'selectors': sorted({entries[t]['selector'] for t in ids}),
            'projects': sorted({entries[t]['project'] for t in ids}), 'grep': grep}


def validate(selection, report):
    p = json.loads(Path(selection).read_text())
    expected = set(p['ids'])
    got = set(cases(report))
    if not expected or expected != got:
        raise ValueError(f'REPLAY SELECTION INVALID: expected {len(expected)}, listed {len(got)}, missing {len(expected-got)}, extra {len(got-expected)}')
    return len(expected)


def execute(selection, tree, out, live=False):
    if live and Path(out).exists():
        raise ValueError('live replay receipt already exists; preserve it and plan only missing identities')
    p = json.loads(Path(selection).read_text())
    if not p.get('ids') or not p.get('selectors') or not p.get('grep'):
        raise ValueError('empty selection must never start Playwright')
    mv = Path(tree).resolve() / PROJ
    cmd = [str(mv / 'node_modules/.bin/playwright'), 'test', '--config', PW_CONFIG,
           *p['selectors'], '--grep', p['grep'], '--reporter=json']
    for project in p.get('projects', []):
        if project:
            cmd += ['--project', project]
    listed = Path(str(out) + '.selection.json') if live else Path(out)
    with listed.open('w') as f:
        result = subprocess.run(cmd + ['--list'], cwd=mv, stdout=f, timeout=120)
    if result.returncode:
        raise ValueError('Playwright listing failed; no browser execution')
    n = validate(selection, listed)
    print(f'Validated {n} exact identities before browser execution', flush=True)
    if not live:
        return 0
    with Path(out).open('x') as f:
        result = subprocess.run(cmd, cwd=mv, stdout=f)
    validate(selection, out)
    return result.returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan')
    for a in ('base', 'cand', 'json'):
        p.add_argument('--' + a, required=True)
    p.add_argument('--base-rerun'); p.add_argument('--cand-rerun')
    p.add_argument('--side', choices=['base', 'candidate'], required=True)
    p = sub.add_parser('validate')
    p.add_argument('--plan', required=True); p.add_argument('--report', required=True)
    for command in ('list', 'run'):
        p = sub.add_parser(command)
        for name in ('plan', 'tree', 'out'):
            p.add_argument('--' + name, required=True)
    a = ap.parse_args()
    try:
        if a.command == 'plan':
            d = plan(a.base, a.cand, a.base_rerun, a.cand_rerun, a.side)
            Path(a.json).write_text(json.dumps(d, indent=1))
            print(f"Planned {len(d['ids'])} unexecuted {a.side} identities; retained {len(d['completed_ids'])} completed identities")
        elif a.command == 'validate':
            print(f'Validated {validate(a.plan, a.report)} exact identities before browser execution')
        else:
            return execute(a.plan, a.tree, a.out, a.command == 'run')
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        print(str(e)); return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
