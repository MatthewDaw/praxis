#!/usr/bin/env python3
"""Exact source and Git administration read-only sandbox admission for rechecks."""
import os
from pathlib import Path
import re
import subprocess


def _git(tree, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'
    result = subprocess.run(['git', '-C', str(tree), *args], env=env,
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise ValueError('recheck source Git identity unavailable')
    return result.stdout.strip()


def admission(root, tree, build, *, recheck):
    """Original audit launch policy is unchanged. Rechecks require a clean exact worktree."""
    if not recheck:
        return None
    root = Path(root).resolve(strict=True)
    tree = Path(tree).resolve(strict=True)
    if not re.fullmatch('[a-f0-9]{40}', build or '') or not tree.is_dir() or not tree.is_relative_to(root):
        raise ValueError('recheck source is not an owned exact build')
    if Path(_git(tree, 'rev-parse', '--show-toplevel')).resolve() != tree:
        raise ValueError('recheck source must be the complete worktree root')
    if _git(tree, 'rev-parse', 'HEAD') != build:
        raise ValueError('recheck source HEAD differs from configured build')
    if _git(tree, 'status', '--porcelain', '--untracked-files=normal'):
        raise ValueError('recheck source contains uncommitted or untracked changes')
    paths = [tree]
    for flag in ['--git-dir', '--git-common-dir']:
        raw = Path(_git(tree, 'rev-parse', flag))
        admin = (tree / raw).resolve(strict=True) if not raw.is_absolute() else raw.resolve(strict=True)
        if not admin.is_dir() or not admin.is_relative_to(root):
            raise ValueError('recheck Git administration is outside the owned root')
        paths.append(admin)
    unique = list(dict.fromkeys(str(p) for p in paths))
    if any(re.search(r'[\s:\\]', p) or p.startswith('-') for p in unique):
        raise ValueError('recheck source path is ambiguous in a sandbox bind list')
    return {'schema': 1, 'build': build, 'source': str(tree), 'bind_ro': unique,
            'env': {'AUDIT_WT': str(tree), 'AUDIT_SOURCE_TREE': str(tree), 'AUDIT_SOURCE_READ_ONLY_PATHS': os.pathsep.join(unique), 'GIT_OPTIONAL_LOCKS': '0'},
            'source_read_only': True, 'git_administration_read_only': True}


def prompt_note(receipt):
    if not receipt:
        return ''
    return ('\n\nSource inspection is read only. The exact source for this turn is '
            + receipt['source'] + ' at build ' + receipt['build']
            + '. Use AUDIT_SOURCE_TREE or AUDIT_WT for source analysis and keep it unchanged. '
              'Do not use another pin/current tree to infer this build\'s behavior. '
              'Scenario steps, expected results, roles and real browser evidence remain mandatory. '
              'Kit viewport accepts desktop, mobile, or an object with width and height; '
              'use selectOption for a native HTML select control.')
