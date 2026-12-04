#!/usr/bin/env python3
"""Prove a legacy global-reference key changed while the selected source kit did not.

Never edits a native receipt or changes verdicts. Produces an explicitly
content-reused proxy, sealed to the original report/metadata and exact key
reconstruction. Existing native caches and running jobs keep their original key.
All project paths, key components and source-kit selection are explicit inputs.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import unit_content as U
import base_cache as B
import browser_content as C


def short(data): return U.digest(data)[:16]


def blob(repo, sha, name):
    result = subprocess.run(['git', '-C', str(repo), 'show', sha + ':' + U.relative(name)], capture_output=True)
    if result.returncode:
        # Absence is allowed only when the exact reference tree proves it.
        U.require(name not in U.tracked(repo, sha), 'unreadable reference fixture object')
        return b''
    return result.stdout


def prove(spec_path):
    s = U.read(spec_path)
    U.require(s.get('schema') == 1 and s.get('algorithm') == 'sha256-concat-kit-joined-tree-v1'
              and s.get('prior_source_kit_selection_reviewed') is True,
              'explicit legacy-key and actual prior source-kit review required')
    repo = Path(s['repo']).resolve()
    old, new = s['old_sha'], s['new_sha']
    B.candidate_identity(repo, new)
    before, after = U.tracked(repo, old), U.tracked(repo, new)
    original = U.checked_artifact(s['prior_report'])
    metadata = U.checked_artifact(s['prior_metadata'])
    U.require(metadata == Path(str(original) + '.meta.json'), 'native report/metadata pairing differs')
    report, meta, native = C.strict_report(original, old)
    U.require(meta.get('source') in ('live', 'cache', 'mixed'), 'native prior execution required')
    review = U.checked_artifact(s['selection_review'])
    selector = U.checked_artifact(s['selector_script'])
    U.require(re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', s['selector_function']) is not None,
              'invalid source-kit selector function')
    project_dir = U.relative(s['project_dir']) if s['project_dir'] else ''
    shared_roots = [U.relative(p) for p in s['shared_roots']]
    kit_files = [U.relative(p) for p in s['source_kit_files']]
    U.require(kit_files and len(kit_files) == len(set(kit_files)), 'complete unique source-kit inputs required')
    for name in kit_files:
        U.require(before.get(name) == after.get(name) and before.get(name, {}).get('mode') == '100644',
                  'actual selected source-kit input changed/missing')
    roots = [(project_dir + '/' if project_dir else '') + p for p in shared_roots]
    def within(name): return any(name == p or name.startswith(p + '/') for p in roots)
    U.require({p: v for p, v in before.items() if within(p)} ==
              {p: v for p, v in after.items() if within(p)}, 'shared browser/harness/config/fixture inputs changed')
    parents = {str((repo / p).parent) for p in kit_files}
    U.require(len(parents) == 1, 'source-kit inputs do not share the selected directory')
    selected = subprocess.check_output(['bash', '-c', 'set -e; source "$1"; "$2" "$3"', '--',
                                        str(selector), s['selector_function'], str(repo)], text=True).strip()
    U.require(str(Path(selected).resolve()) in parents, 'runtime selector does not choose the reviewed source-tree kit')
    U.require(U.git(repo, 'rev-parse', s['reference_name']) == s['new_reference_sha'],
              'current global reference differs from reviewed transition')
    # Root inputs and presence markers are read without printing their content.
    prefix = b''; artifacts = []
    for row in s['root_inputs']:
        p = U.checked_artifact(row); prefix += p.read_bytes(); artifacts.append(row)
    for row in s.get('presence_markers', []):
        U.require(isinstance(row.get('present'), bool) and Path(row['path']).is_file() == row['present'],
                  'legacy fixture presence marker changed')
        if row['present']: prefix += row['token'].encode()
    refs = [U.relative(p) for p in s['reference_files']]
    U.require(refs and len(refs) == len(set(refs)), 'complete ordered legacy reference input list required')
    old_kit = short(prefix + b''.join(blob(repo, s['old_reference_sha'], p) for p in refs))
    new_kit = short(prefix + b''.join(blob(repo, s['new_reference_sha'], p) for p in refs))
    U.require(B.kit_fingerprint() == new_kit, 'legacy current kit reconstruction differs from native function')
    tree_digest = B.tree_hash(repo / project_dir, shared_roots)
    old_fp, new_fp = (short((kit + '|' + tree_digest).encode()) for kit in (old_kit, new_kit))
    U.require(meta.get('fingerprint') == old_fp and B.fingerprint('playwright', repo) == new_fp,
              'exact native old/new fingerprint reconstruction failed')
    U.require(old_fp != new_fp, 'no legacy global-reference transition to repair')
    result = dict(schema=1, kind='legacy-global-reference-key', old_sha=old, new_sha=new,
                  original_fingerprint=old_fp, compatible_fingerprint=new_fp,
                  original_kit_key=old_kit, current_kit_key=new_kit, shared_tree_digest=tree_digest,
                  original=native, spec=U.artifact(spec_path), source_selection_review=U.artifact(review),
                  selector_script=U.artifact(selector), root_inputs=artifacts,
                  actual_source_kit={p: before[p] for p in kit_files}, fresh_execution=False,
                  note='Only the global display-key component changed; actual selected source kit and shared inputs are identical. Native receipts remain untouched.')
    return result, report, meta


def migrate(spec_path, out):
    out = Path(out)
    U.require(not out.exists() and not Path(str(out) + '.meta.json').exists()
              and not Path(str(out) + '.fingerprint-proof.json').exists(), 'new evidence paths required')
    proof, report, original_meta = prove(spec_path)
    # Re-read every source/component/seal before publication; no live cache key changes.
    U.require(prove(spec_path) == (proof, report, original_meta), 'fingerprint proof changed during validation')
    proof_path = str(out) + '.fingerprint-proof.json'; U.atomic(proof_path, proof)
    U.atomic(out, report)
    U.atomic(str(out) + '.meta.json', dict(original_meta, source='content-reused', fresh_execution=False,
             fingerprint=proof['compatible_fingerprint'], original_fingerprint=proof['original_fingerprint'],
             original_native=proof['original'], fingerprint_compatibility=U.artifact(proof_path),
             note='Sealed content-input compatibility proxy; original SHA/verdicts retained, never a new live execution.'))
    return proof


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--spec',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    try:proof=migrate(a.spec,a.out)
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print('browser-fingerprint: REFUSED '+str(exc));return 2
    print(json.dumps(dict(proved=True,original=proof['original_fingerprint'],compatible=proof['compatible_fingerprint'],fresh_execution=False)))
    return 0


if __name__=='__main__':raise SystemExit(main())
