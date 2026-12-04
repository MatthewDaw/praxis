"""Sealed browser test-only composition; never a replay or new live baseline."""
import json
from pathlib import Path
import subprocess
from unittest.mock import patch


def sc_browser_content_test_helper_dependency_and_provenance(e):
    u=e.mod('unit_content'); b=e.mod('base_cache'); f=e.mod('final_browser')
    c=e.mod('browser_content')
    root=e.tmp/'browser-content-repo'; root.mkdir()
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.PIPE).decode().strip()
    def write(name,text):
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text)
    def commit(title):
        git('add','.');git('commit','-qm',title);return git('rev-parse','HEAD')
    git('init','-q');git('config','user.email','replay@localhost');git('config','user.name','replay')
    write('app.ts','export const unchanged=1;')
    write('e2e/specs/helper.ts','export const value=1;')
    write('e2e/specs/a.spec.ts','import {value} from "./helper";export {value};')
    write('e2e/specs/b.spec.ts','export const stable=1;')
    write('e2e/specs/c.spec.ts','const name="./helper";export const dynamic=import(name);')
    old=commit('baseline');write('e2e/specs/helper.ts','export const value=2;');new=commit('fixture only')
    evidence=e.tmp/'browser-content-evidence';evidence.mkdir();(evidence/'jobs').mkdir()
    ts=evidence/'parser';(ts/'lib').mkdir(parents=True);(ts/'lib/typescript.js').write_text('sealed parser identity')
    keys={s:f'{s}.spec.ts::{s} > case::' for s in 'abc'}
    listing=evidence/'list.json';u.atomic(listing,dict(suites=[dict(title=s,file=s+'.spec.ts',
        specs=[dict(title='case',file=s+'.spec.ts',tests=[dict(expectedStatus='passed',projectName='')])]) for s in 'abc']))
    prior=evidence/'prior.json';fresh=evidence/'fresh.json';plan_path=evidence/'plan.json'
    def report(path,source_sha,results,**changes):
        u.atomic(path,results);u.atomic(str(path)+'.meta.json',dict(sha=source_sha,kind='playwright',source='live',complete=True,fingerprint='kit')|changes)
    report(prior,old,{keys[s]:'failed' if s=='b' else 'passed' for s in 'abc'})
    report(fresh,new,{keys[s]:'passed' for s in 'ac'})
    log=evidence/'prior.log';log.write_text('complete exact-source census\nEXIT=1\n')
    job=evidence/'jobs/prior.json';u.atomic(job,dict(unit='owned-browser-prior.service',log=str(log)))
    authority=evidence/'authority.json';u.atomic(authority,dict(schema=1,old_sha=old,new_sha=new,
        changed_files=['e2e/specs/helper.ts'],reviewed_dependency_boundary=True,
        no_out_of_graph_test_loads=True,runtime_inputs_unchanged=True,prior_job=u.artifact(job),prior_log=u.artifact(log),
        prior_report=u.artifact(prior),prior_metadata=u.artifact(str(prior)+'.meta.json')))
    graph={'e2e/specs/a.spec.ts':dict(imports=['e2e/specs/helper.ts'],uncertain=False),
           'e2e/specs/b.spec.ts':dict(imports=[],uncertain=False),
           'e2e/specs/c.spec.ts':dict(imports=[],uncertain=True)}
    real_run=subprocess.run
    def dependency_runner(cmd,*args,**kwargs):
        if cmd[:2]==['node','-e']:
            return subprocess.CompletedProcess(cmd,0,stdout=json.dumps(graph),stderr='')
        return real_run(cmd,*args,**kwargs)
    def plan(**kwargs):
        return c.make_plan(root,old,new,prior,listing,['e2e/specs/'+s+'.spec.ts' for s in 'abc'],
            ['e2e/specs/helper.ts'],'','e2e/specs',ts,authority,**kwargs)
    def refused(call):
        try:call()
        except (ValueError,KeyError):return
        raise AssertionError('unknown/changed/incomplete browser proof was accepted')
    with patch.object(subprocess,'run',dependency_runner),patch.object(b,'fingerprint',return_value='kit'),patch.object(f,'unit_state',return_value='inactive'):
        p=plan();u.atomic(plan_path,p)
        assert p['source']['fresh_files']==['e2e/specs/a.spec.ts','e2e/specs/c.spec.ts']
        out=evidence/'combined.json';combined=c.compose(plan_path,fresh,out)
        assert combined[keys['b']]=='failed','retained old failure became green'
        meta=u.read(str(out)+'.meta.json')
        assert meta['sha']==new and meta['original_execution_sha']==old and meta['fresh_execution'] is False
        assert meta['source']=='content-reused' and len(combined)==3
        # Caller can require additional actual current-source positives, never fewer.
        forced=plan(force_fresh=['e2e/specs/b.spec.ts'])
        assert not forced['source']['reused_files'] and len(forced['source']['fresh_files'])==3
        with patch.object(f,'unit_state',return_value='active'):refused(plan)
        with patch.object(b,'fingerprint',return_value='changed-kit'):refused(plan)
        for rows,changes in [({keys['a']:'passed'},{}),({keys[s]:'skipped' for s in 'ac'},{}),
                             ({keys[s]:'passed' for s in 'ac'},dict(complete=False)),
                             ({keys[s]:'passed' for s in 'ac'},dict(sha=old))]:
            report(fresh,new,rows,**changes);refused(lambda:c.compose(plan_path,fresh,out))
        report(fresh,new,{keys[s]:'passed' for s in 'ac'})
        auth=u.read(authority);auth['no_out_of_graph_test_loads']=False;u.atomic(authority,auth);refused(plan)
        auth['no_out_of_graph_test_loads']=True;u.atomic(authority,auth)
        p=plan();u.atomic(plan_path,p)
        report(prior,old,{keys[s]:'passed' for s in 'abc'});refused(lambda:c.compose(plan_path,fresh,out))


def sc_browser_content_unit_exclusion_cannot_change_runtime(e):
    u=e.mod('unit_content');b=e.mod('base_cache');f=e.mod('final_browser');c=e.mod('browser_content')
    real_run=subprocess.run
    def parser(cmd,*args,**kwargs):
        if cmd[:2]==['node','-e']:
            return subprocess.CompletedProcess(cmd,0,stdout=json.dumps({'e2e/specs/a.spec.ts':dict(imports=[],uncertain=False)}),stderr='')
        return real_run(cmd,*args,**kwargs)
    for runtime_import in (False,True):
        root=e.tmp/('unit-scope-'+str(runtime_import));root.mkdir()
        def git(*args):return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.PIPE).decode().strip()
        git('init','-q');git('config','user.email','replay@localhost');git('config','user.name','replay')
        (root/'e2e/specs').mkdir(parents=True);(root/'e2e/specs/a.spec.ts').write_text('export const caseValue=1;')
        (root/'view.test.tsx').write_text('export const value=1;')
        (root/'runtime.ts').write_text('import {value} from "./view.test";export {value};' if runtime_import else 'export const value=1;')
        git('add','.');git('commit','-qm','baseline');old=git('rev-parse','HEAD')
        (root/'view.test.tsx').write_text('export const value=2;');git('add','.');git('commit','-qm','unit only');new=git('rev-parse','HEAD')
        evidence=e.tmp/('unit-evidence-'+str(runtime_import));evidence.mkdir();(evidence/'jobs').mkdir()
        ts=evidence/'parser';(ts/'lib').mkdir(parents=True);(ts/'lib/typescript.js').write_text('sealed parser')
        prior=evidence/'prior.json';u.atomic(prior,{'a.spec.ts::case::':'passed'})
        u.atomic(str(prior)+'.meta.json',dict(sha=old,kind='playwright',source='live',complete=True,fingerprint='kit'))
        listing=evidence/'list.json';u.atomic(listing,dict(suites=[dict(specs=[dict(title='case',file='a.spec.ts',tests=[dict(expectedStatus='passed',projectName='')])])]))
        log=evidence/'prior.log';log.write_text('EXIT=0\n');job=evidence/'jobs/prior.json';u.atomic(job,dict(unit='owned-browser-prior.service',log=str(log)))
        auth=evidence/'authority.json';u.atomic(auth,dict(schema=1,old_sha=old,new_sha=new,changed_files=['view.test.tsx'],
            reviewed_dependency_boundary=True,no_out_of_graph_test_loads=True,runtime_inputs_unchanged=True,
            unit_tests_not_runtime_inputs=True,excluded_unit_files=['view.test.tsx'],prior_job=u.artifact(job),prior_log=u.artifact(log),
            prior_report=u.artifact(prior),prior_metadata=u.artifact(str(prior)+'.meta.json')))
        with patch.object(subprocess,'run',parser),patch.object(b,'fingerprint',return_value='kit'),patch.object(f,'unit_state',return_value='inactive'):
            try:
                result=c.make_plan(root,old,new,prior,listing,['e2e/specs/a.spec.ts'],['view.test.tsx'],'','e2e/specs',ts,auth,excluded_unit_files=['view.test.tsx'])
            except ValueError as exc:
                assert runtime_import and 'imports excluded unit' in str(exc),str(exc)
            else:
                assert not runtime_import,'runtime imported changed unit was unsafely excluded'
                assert result['source']['reused_files']==['e2e/specs/a.spec.ts']




def sc_browser_fingerprint_exact_legacy_key_proof(e):
    import io,unittest
    e.mod('browser_fingerprint')
    tests=e.mod('test_browser_fingerprint')
    output=io.StringIO()
    result=unittest.TextTestRunner(stream=output,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(tests.FingerprintTests))
    assert result.testsRun==9 and result.wasSuccessful(),output.getvalue()

SCENARIOS=[sc_browser_fingerprint_exact_legacy_key_proof,sc_browser_content_test_helper_dependency_and_provenance,
           sc_browser_content_unit_exclusion_cannot_change_runtime]
