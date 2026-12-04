#!/usr/bin/env python3
"""Explicit, sealed browser evidence composition after test-only changes.

Application, configuration, lockfiles, shared harness and fixture-kit inputs must
be byte-identical. Changed specs and every spec that imports a changed helper
execute freshly; unresolved or dynamic local dependencies also execute freshly.
Reused failures stay failures. Composition is never a second execution or replay.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unit_content as U


GRAPH = r'''
const fs=require('fs'),path=require('path');
const ts=require(process.argv[1]);
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const root=path.resolve(input.repo), tracked=new Set(input.tracked);
const visited=new Map();
function relative(file){return path.relative(root,file).split(path.sep).join('/');}
function inspect(name){
 if(visited.has(name))return;
 const row={imports:[],uncertain:false};visited.set(name,row);
 const file=path.join(root,name);
 if(!tracked.has(name)||!fs.existsSync(file)){row.uncertain=true;return;}
 const text=fs.readFileSync(file,'utf8');
 const src=ts.createSourceFile(file,text,ts.ScriptTarget.Latest,true);
 if(src.parseDiagnostics.length){row.uncertain=true;return;}
 let options={allowJs:true,resolveJsonModule:true,moduleResolution:ts.ModuleResolutionKind.NodeNext};
 const config=ts.findConfigFile(path.dirname(file),ts.sys.fileExists,'tsconfig.json');
 if(config){
  const read=ts.readConfigFile(config,ts.sys.readFile);
  if(read.error){row.uncertain=true;return;}
  const parsed=ts.parseJsonConfigFileContent(read.config,ts.sys,path.dirname(config));
  if(parsed.errors.length){row.uncertain=true;return;}
  options=parsed.options;
 }
 function add(expr){
  if(!expr||!ts.isStringLiteralLike(expr)){row.uncertain=true;return;}
  const spec=expr.text;
  if(spec.startsWith('node:'))return;
  const resolved=ts.resolveModuleName(spec,file,options,ts.sys).resolvedModule;
  if(!resolved){row.uncertain=true;return;}
  if(resolved.isExternalLibraryImport||resolved.resolvedFileName.includes('/node_modules/'))return;
  const target=relative(path.resolve(resolved.resolvedFileName));
  if(target.startsWith('../')||!tracked.has(target)){row.uncertain=true;return;}
  row.imports.push(target);
  if(/\.[cm]?[jt]sx?$/.test(target))inspect(target);
 }
 function visit(node){
  if(ts.isImportDeclaration(node)||ts.isExportDeclaration(node)){
   if(node.moduleSpecifier)add(node.moduleSpecifier);
  }else if(ts.isImportEqualsDeclaration(node)&&ts.isExternalModuleReference(node.moduleReference)){
   add(node.moduleReference.expression);
  }else if(ts.isCallExpression(node)&&(node.expression.kind===ts.SyntaxKind.ImportKeyword||
      (ts.isIdentifier(node.expression)&&node.expression.text==='require'))){
   if(node.arguments.length===1)add(node.arguments[0]);else row.uncertain=true;
  }
  ts.forEachChild(node,visit);
 }
 visit(src);
 row.imports=[...new Set(row.imports)].sort();
}
for(const spec of input.specs)inspect(spec);
process.stdout.write(JSON.stringify(Object.fromEntries(visited)));
'''


def strict_report(path, sha):
    import gate_compare
    report = U.read(path)
    meta_path = str(path) + '.meta.json'
    meta = U.read(meta_path)
    U.require(meta.get('sha') == sha and meta.get('complete') is True,
              'complete exact-source browser metadata required')
    U.require(meta.get('kind') in (None, 'playwright')
              and meta.get('source') in ('live', 'cache', 'mixed', 'content-reused'),
              'unknown browser provenance')
    U.require(isinstance(report, dict) and report and
              all(isinstance(k, str) and '::' in k and v in
                  (gate_compare.PASS | gate_compare.BAD | gate_compare.SKIP)
                  for k, v in report.items()), 'malformed browser verdict map or runner errors')
    return report, meta, {'report': U.artifact(path), 'metadata': U.artifact(meta_path)}


def file_identity(key, spec_root):
    part = U.relative(key.split('::', 1)[0])
    return part if part.startswith(spec_root + '/') else spec_root + '/' + part


def selection(list_path, files, project_dir, spec_root):
    import final_browser
    expected = final_browser.census(U.read(list_path))
    U.require(files and len(files) == len(set(files)), 'empty or duplicate selected files')
    selected = {project_dir + '/' + U.relative(f) if project_dir else U.relative(f) for f in files}
    listed = {file_identity(k, spec_root) for k in expected}
    U.require(listed == selected, 'listed browser files differ from complete requested selection')
    return expected, selected


def source_proof(repo, old_sha, new_sha, changed_files, spec_root, selected, typescript,
                 excluded_unit_files=None):
    import base_cache
    base_cache.candidate_identity(repo, new_sha)
    before, after = U.tracked(repo, old_sha), U.tracked(repo, new_sha)
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    U.require(changed and changed == set(changed_files), 'explicit changed-file allowlist differs')
    units = set(excluded_unit_files or [])
    U.require(units <= changed and all(not p.startswith(spec_root + '/')
              and re.search(r'\.test\.[cm]?[jt]sx?$', p) for p in units),
              'excluded browser inputs must be explicitly reviewed outside-suite unit test files')
    U.require(all((p.startswith(spec_root + '/') and re.search(r'\.[cm]?[jt]sx?$', p) or p in units)
                  and before.get(p, after.get(p))['mode'] in ('100644', '100755')
                  and after.get(p, before.get(p))['mode'] == before.get(p, after.get(p))['mode'] for p in changed),
              'only ordinary test/spec helper source changes inside declared spec root allowed')
    # Unit tests are excluded only after the repository-wide unchanged-source
    # import census proves no runtime/harness module literally imports them.
    # Ambiguous matches refuse rather than guessing a basename or import alias.
    if units:
        stems = {Path(p).stem for p in units}
        matches = subprocess.run(['git', '-C', str(repo), 'grep', '-l', '-z', '-E',
                                 '|'.join(re.escape(x) for x in stems), new_sha,
                                 '--', '*.ts', '*.tsx', '*.js', '*.jsx', '*.mjs', '*.cjs', '*.mts', '*.cts'],
                                 capture_output=True)
        U.require(matches.returncode in (0, 1), 'excluded-unit global import census unavailable')
        import_re = re.compile(r'''(?:from\s*|import\s*\(\s*|require\s*\(\s*|import\s*)["']([^"']+)["']''')
        for raw in matches.stdout.split(b'\0'):
            if not raw: continue
            name = raw.decode().split(':', 1)[1]
            if name in units: continue
            text = subprocess.check_output(['git', '-C', str(repo), 'show', new_sha + ':' + name]).decode()
            U.require(not any(stem in spec for spec in import_re.findall(text) for stem in stems),
                      'runtime/harness source imports excluded unit test: ' + name)
    U.require(all(after.get(p, {}).get('mode') in ('100644', '100755')
                  and before.get(p, after.get(p))['mode'] == after[p]['mode'] for p in selected),
              'requested spec must be tracked ordinary file')
    result = subprocess.run(['node', '-e', GRAPH, str(Path(typescript).resolve())],
                            input=json.dumps(dict(repo=str(Path(repo).resolve()), tracked=sorted(after),
                                                  specs=sorted(selected))),
                            text=True, capture_output=True, timeout=180)
    U.require(result.returncode == 0, 'browser dependency census failed: ' + result.stderr[-300:])
    graph = json.loads(result.stdout)
    U.require(isinstance(graph, dict), 'invalid dependency census')
    def depends(name, seen):
        if name in changed: return True
        if name in seen: return False
        row = graph.get(name)
        if not isinstance(row, dict) or row.get('uncertain') is not False: return True
        return any(depends(child, seen | {name}) for child in row['imports'])
    fresh = {name for name in selected if depends(name, set())}
    stable = {p: v for p, v in after.items() if p not in changed}
    return dict(old_sha=old_sha, new_sha=new_sha, changed_files=sorted(changed),
                excluded_unit_files=sorted(units),
                unchanged_objects_digest=U.digest(json.dumps(stable, sort_keys=True).encode()),
                dependency_graph=graph, fresh_files=sorted(fresh), reused_files=sorted(selected - fresh),
                dependency_parser=U.artifact(Path(typescript) / 'lib/typescript.js'))


def make_plan(repo, old_sha, new_sha, prior_report, list_path, files, changed_files,
              project_dir, spec_root, typescript, authority_path, force_fresh=None,
              excluded_unit_files=None):
    import base_cache
    import final_browser
    authority = U.read(authority_path)
    U.require(authority.get('schema') == 1 and authority.get('old_sha') == old_sha
              and authority.get('new_sha') == new_sha
              and set(authority.get('changed_files', [])) == set(changed_files)
              and authority.get('reviewed_dependency_boundary') is True
              and authority.get('no_out_of_graph_test_loads') is True
              and authority.get('runtime_inputs_unchanged') is True,
              'explicit exact-source dependency/input review authority required')
    U.require(set(authority.get('excluded_unit_files', [])) == set(excluded_unit_files or [])
              and (not excluded_unit_files or authority.get('unit_tests_not_runtime_inputs') is True),
              'explicit unit-only browser exclusion review authority required')
    U.require(U.artifact(prior_report) == authority.get('prior_report')
              and U.artifact(str(prior_report) + '.meta.json') == authority.get('prior_metadata'),
              'reviewed prior report/metadata seal differs')
    job_path = U.checked_artifact(authority['prior_job'])
    job = U.read(job_path)
    U.require(job_path.parent.name == 'jobs' and job.get('unit')
              and final_browser.unit_state(job['unit']) == 'inactive',
              'prior registered native job must definitively exit before source transition')
    log_path = U.checked_artifact(authority['prior_log'])
    U.require(Path(job.get('log', '')).resolve() == log_path.resolve()
              and re.search(r'(?:^|\n)EXIT=[01]\s*$', log_path.read_text()),
              'prior native job exact completed log required')
    project_dir = U.relative(project_dir) if project_dir else ''
    spec_root = U.relative((project_dir + '/' if project_dir else '') + spec_root)
    expected, selected = selection(list_path, files, project_dir, spec_root)
    old, meta, prior = strict_report(prior_report, old_sha)
    fingerprint = base_cache.fingerprint('playwright', repo)
    U.require(meta.get('fingerprint') == fingerprint, 'shared harness or current fixture-kit fingerprint differs')
    source = source_proof(repo, old_sha, new_sha, changed_files, spec_root, selected, typescript,
                          excluded_unit_files)
    forced = {(project_dir + '/' if project_dir else '') + U.relative(f) for f in (force_fresh or [])}
    U.require(forced <= selected, 'forced fresh file outside complete selection')
    source['fresh_files'] = sorted(set(source['fresh_files']) | forced)
    source['reused_files'] = sorted(set(source['reused_files']) - forced)
    reusable = set(source['reused_files'])
    prior_selected = {k: v for k, v in old.items() if file_identity(k, spec_root) in reusable}
    expected_selected = {k for k in expected if file_identity(k, spec_root) in reusable}
    U.require(set(prior_selected) == expected_selected, 'unchanged prior identity census differs')
    U.require(all(expected[k] != 'passed' or prior_selected[k] != 'skipped' for k in prior_selected),
              'prior positive identity was skipped')
    return dict(schema=1, kind='playwright', formal=False, fresh_execution=False,
                repo=str(Path(repo).resolve()), project_dir=project_dir, spec_root=spec_root,
                typescript=str(Path(typescript).resolve()), requested_files=files,
                source=source, prior=prior, census=U.artifact(list_path),
                fingerprint=fingerprint,
                authority=U.artifact(authority_path),
                force_fresh=sorted(force_fresh or []),
                reused_results=prior_selected, expected=expected,
                note='Plan only, no gate pass. Original failures retained; fresh imports execute on new source.')


def validate_plan(plan_path):
    p = U.read(plan_path)
    U.require(p.get('schema') == 1 and p.get('kind') == 'playwright', 'unknown composition plan')
    U.checked_artifact(p['prior']['report']); U.checked_artifact(p['prior']['metadata'])
    U.checked_artifact(p['census']); U.checked_artifact(p['source']['dependency_parser'])
    U.checked_artifact(p['authority'])
    source = p['source']
    again = make_plan(p['repo'], source['old_sha'], source['new_sha'], p['prior']['report']['path'],
                      p['census']['path'], p['requested_files'], source['changed_files'],
                      p['project_dir'], p['spec_root'][len(p['project_dir']) + 1:]
                      if p['project_dir'] else p['spec_root'], p['typescript'], p['authority']['path'], p['force_fresh'],
                      source['excluded_unit_files'])
    U.require(again == p, 'composition plan/source/evidence changed')
    return p


def compose(plan_path, fresh_path, out):
    p = validate_plan(plan_path)
    source = p['source']; fresh_files = set(source['fresh_files'])
    expected_fresh = {k for k in p['expected'] if file_identity(k, p['spec_root']) in fresh_files}
    if fresh_files:
        U.require(fresh_path, 'actual new-source affected browser census required')
        fresh, meta, proof = strict_report(fresh_path, source['new_sha'])
        U.require(meta.get('fingerprint') == p['fingerprint'], 'fresh fixture/harness fingerprint differs')
        U.require(set(fresh) == expected_fresh, 'fresh report must contain every affected identity and only those')
    else:
        U.require(not fresh_path, 'unexpected fresh report for unchanged selection')
        fresh, proof = {}, None
    merged = {**p['reused_results'], **fresh}
    U.require(set(merged) == set(p['expected']), 'composed browser census incomplete')
    U.require(all(p['expected'][k] != 'passed' or merged[k] != 'skipped' for k in merged),
              'positive identity newly skipped')
    # Recheck source and every sealed input after reading fresh evidence.
    validate_plan(plan_path)
    U.atomic(out, merged)
    U.atomic(str(out) + '.meta.json', dict(sha=source['new_sha'], kind='playwright',
             source='content-reused', complete=True, fresh_execution=False,
             fingerprint=p['fingerprint'],
             plan=U.artifact(plan_path), prior=p['prior'], fresh=proof,
             fresh_files=sorted(fresh_files), reused_files=source['reused_files'],
             original_execution_sha=source['old_sha'],
             note='Mixed actual executions with explicit source-input provenance; no verdict changed or replay executed.'))
    return merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    q = sub.add_parser('plan')
    for key in ('repo', 'old-sha', 'new-sha', 'prior-report', 'list', 'specs-file',
                'changed-files', 'typescript', 'authority', 'out'): q.add_argument('--' + key, required=True)
    q.add_argument('--project-dir', default=''); q.add_argument('--spec-root', default='e2e/specs')
    q.add_argument('--force-fresh-file', action='append', default=[])
    q.add_argument('--excluded-unit-file', action='append', default=[])
    q = sub.add_parser('compose'); q.add_argument('--plan', required=True)
    q.add_argument('--fresh'); q.add_argument('--out', required=True)
    a = parser.parse_args()
    try:
        if a.action == 'plan':
            p = make_plan(a.repo, a.old_sha, a.new_sha, a.prior_report, a.list,
                          Path(a.specs_file).read_text().splitlines(), U.read(a.changed_files),
                          a.project_dir, a.spec_root, a.typescript, a.authority, a.force_fresh_file,
                          a.excluded_unit_file)
            U.atomic(a.out, p)
            fresh = [f[len(a.project_dir) + 1:] if a.project_dir else f for f in p['source']['fresh_files']]
            Path(a.out + '.fresh-files.txt').write_text(''.join(f + '\n' for f in fresh))
            print(json.dumps(dict(fresh_files=len(fresh), reused_files=len(p['source']['reused_files']),
                                  executed=False, formal=False)))
        else:
            result = compose(a.plan, a.fresh, a.out)
            print(json.dumps(dict(cases=len(result), content_reused=True, second_execution=False)))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print('browser-content: REFUSED ' + str(exc)); return 2
    return 0


if __name__ == '__main__': raise SystemExit(main())
