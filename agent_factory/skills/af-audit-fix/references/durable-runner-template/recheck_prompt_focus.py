#!/usr/bin/env python3
"""Finite exact-source final-recheck cosmetic annotation focus; verdict rules stay intact."""
import hashlib
import json
import math
import time
from pathlib import Path


def _read(path):
    return json.loads(Path(path).read_text())


def apply(prompt, root, *, lane, build, run, ids, recheck, now=None,
          control_path='shared/final-recheck-prompt-focus.json',
          final_path='shared/final-recheck.json', config_path=None):
    """Return (prompt, receipt). Any unknown context preserves the complete original prompt."""
    root = Path(root)
    try:
        c = _read(root / control_path)
        t = time.time() if now is None else now
        created, expires = c['created'], c['expires']
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in (created, expires, t)):
            return prompt, None
        if not (created <= t < expires <= created + 7200):
            return prompt, None
        if (c.get('schema'), c.get('approved_by'), c.get('purpose')) != (1, 'owner', 'final-recheck-functional-focus'):
            return prompt, None
        if not recheck or isinstance(lane, bool) or lane not in c['lanes'] or build != c['source']:
            return prompt, None
        role = root / 'lanes' / str(lane) / 'role'
        if lane != 5 and role.read_text().strip() != 'recheck':
            return prompt, None
        cfg = _read(root / (config_path or ('config/recheck.json' if lane == 5 else f'config/recheck-{lane}.json')))
        fr = _read(root / final_path)
        wanted = set(ids)
        if (not wanted or len(wanted) != len(ids) or cfg['build'] != build or cfg['praxis']['run'] != run
                or not wanted <= set(cfg.get('active') or cfg['cases']) or not wanted <= set(cfg['cases'])):
            return prompt, None
        if fr.get('mode') != 'rounds' or fr.get('phase') != 'sweep' or fr.get('tip') != build or fr.get('round') not in c['rounds']:
            return prompt, None
        if not wanted <= set(fr['windows'].get(str(lane), [])):
            return prompt, None
        owned = (fr.get('run') == run and fr.get('registered') is True) or any(
            x.get('run') == run and x.get('lane') == lane and x.get('registered') is True
            and wanted <= set(x.get('ids') or []) for x in fr.get('aux_runs', []))
        if not owned or hashlib.sha256(prompt.encode()).hexdigest() != c['prompt_sha256']:
            return prompt, None
        parts = prompt.split('\n\n')
        selected = [p for p in parts if p.startswith(('Improvements. ', 'TEXT RULE. '))]
        if len(selected) != 2 or sorted(hashlib.sha256(p.encode()).hexdigest() for p in selected) != sorted(c['paragraph_sha256']):
            return prompt, None
        text_rule = next(p for p in selected if p.startswith('TEXT RULE. '))
        cutoff = ' For every existing description,'
        if cutoff not in text_rule:
            return prompt, None
        revised = '\n\n'.join(p if p not in selected else text_rule.split(cutoff, 1)[0] if p.startswith('TEXT RULE. ') else '' for p in parts)
        return revised, {'schema': 1, 'source': build, 'round': fr['round'], 'run': run, 'lane': lane,
                         'case_ids': list(ids), 'control': str(root / control_path),
                         'omitted': ['general-improvements', 'global-description-annotation'],
                         'scenario_contracts_unchanged': True}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return prompt, None
