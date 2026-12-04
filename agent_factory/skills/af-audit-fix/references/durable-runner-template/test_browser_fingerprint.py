import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).parent))
import browser_fingerprint as M


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.repo=self.root/'repo';self.repo.mkdir()
        self.git('init','-q');self.git('config','user.email','test@localhost');self.git('config','user.name','test')
        self.write('runtime.ts','export const unchanged=1;');self.ref_old=self.commit('old global without kit')
        self.write('fixture/seed.js','source-kit');self.write('support/guard.ts','shared guard');self.write('specs/helper.ts','old test')
        self.old=self.commit('executed source with own kit');self.write('specs/helper.ts','new test');self.new=self.commit('test helper fix')
        self.write('fixture/seed.js','different unrelated landing kit');self.ref_new=self.commit('unrelated landing')
        self.git('branch','landing',self.ref_new);self.git('reset','--hard',self.new)
        self.prefix=self.root/'root-seed.js';self.prefix.write_text('external kit component')
        self.review=self.root/'review.json';self.review.write_text('{"actual_source_kit_prior_selection_reviewed":true}')
        self.selector=self.root/'selector.sh';self.selector.write_text('kit_dir() { echo "$1/fixture"; }\n')
        self.tree=M.B.tree_hash(self.repo,['support','fixture'])
        self.oldkit=M.short(self.prefix.read_bytes());self.newkit=M.short(self.prefix.read_bytes()+b'different unrelated landing kit')
        self.oldfp=M.short((self.oldkit+'|'+self.tree).encode());self.newfp=M.short((self.newkit+'|'+self.tree).encode())
        self.report=self.root/'native.json';M.U.atomic(self.report,{'a.spec.ts::case::':'failed'})
        M.U.atomic(str(self.report)+'.meta.json',dict(sha=self.old,kind='playwright',source='live',complete=True,fingerprint=self.oldfp))
        self.spec=self.root/'spec.json';self.data=dict(schema=1,algorithm='sha256-concat-kit-joined-tree-v1',
            prior_source_kit_selection_reviewed=True,repo=str(self.repo),old_sha=self.old,new_sha=self.new,
            prior_report=M.U.artifact(self.report),prior_metadata=M.U.artifact(str(self.report)+'.meta.json'),
            selection_review=M.U.artifact(self.review),selector_script=M.U.artifact(self.selector),selector_function='kit_dir',
            project_dir='',shared_roots=['support','fixture'],source_kit_files=['fixture/seed.js'],
            reference_name='refs/heads/landing',old_reference_sha=self.ref_old,new_reference_sha=self.ref_new,
            root_inputs=[M.U.artifact(self.prefix)],presence_markers=[],reference_files=['fixture/seed.js'])
        self.save()
        self.patches=[patch.object(M.B,'kit_fingerprint',return_value=self.newkit),patch.object(M.B,'fingerprint',return_value=self.newfp)]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in self.patches:p.stop()
        self.tmp.cleanup()
    def git(self,*args):return subprocess.check_output(['git','-C',str(self.repo),*args],stderr=subprocess.PIPE).decode().strip()
    def write(self,name,text):
        p=self.repo/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text)
    def commit(self,title):
        self.git('add','.');self.git('commit','-qm',title);return self.git('rev-parse','HEAD')
    def save(self):M.U.atomic(self.spec,self.data)
    def test_actual_unrelated_reference_transition_keeps_native_failure_and_seals(self):
        old_report=self.report.read_bytes();old_meta=Path(str(self.report)+'.meta.json').read_bytes()
        out=self.root/'proxy.json';proof=M.migrate(self.spec,out)
        self.assertEqual(proof['original_fingerprint'],self.oldfp)
        self.assertEqual(proof['compatible_fingerprint'],self.newfp)
        self.assertEqual(M.U.read(out),M.U.read(self.report))
        self.assertEqual(M.U.read(out)['a.spec.ts::case::'],'failed')
        meta=M.U.read(str(out)+'.meta.json');self.assertEqual(meta['source'],'content-reused');self.assertFalse(meta['fresh_execution'])
        self.assertEqual(meta['sha'],self.old);self.assertEqual(meta['fingerprint'],self.newfp)
        self.assertEqual(self.report.read_bytes(),old_report);self.assertEqual(Path(str(self.report)+'.meta.json').read_bytes(),old_meta)
    def test_actual_source_kit_change_refuses(self):
        self.write('fixture/seed.js','changed actual source kit');self.data['new_sha']=self.commit('real kit change');self.save()
        with self.assertRaisesRegex(ValueError,'selected source-kit'):M.prove(self.spec)
    def test_shared_harness_change_refuses(self):
        self.write('support/guard.ts','changed');self.data['new_sha']=self.commit('guard changed');self.save()
        with self.assertRaisesRegex(ValueError,'shared browser'):M.prove(self.spec)
    def test_wrong_native_old_key_refuses(self):
        meta=M.U.read(str(self.report)+'.meta.json');meta['fingerprint']='wrong';M.U.atomic(str(self.report)+'.meta.json',meta)
        self.data['prior_metadata']=M.U.artifact(str(self.report)+'.meta.json');self.save()
        with self.assertRaisesRegex(ValueError,'reconstruction failed'):M.prove(self.spec)
    def test_selector_using_external_kit_refuses(self):
        self.selector.write_text('kit_dir() { echo "/external/fixture"; }\n');self.data['selector_script']=M.U.artifact(self.selector);self.save()
        with self.assertRaisesRegex(ValueError,'runtime selector'):M.prove(self.spec)
    def test_global_reference_drift_refuses(self):
        self.git('update-ref','refs/heads/landing',self.ref_old)
        with self.assertRaisesRegex(ValueError,'current global reference'):M.prove(self.spec)
    def test_input_hash_marker_unknown_and_native_tampering_refuse(self):
        self.prefix.write_text('changed rootkit')
        with self.assertRaisesRegex(ValueError,'artifact changed'):M.prove(self.spec)
    def test_presence_marker_mismatch_refuses(self):
        self.data['presence_markers']=[dict(path=str(self.root/'absent'),present=True,token='present\n')];self.save()
        with self.assertRaisesRegex(ValueError,'presence marker'):M.prove(self.spec)
    def test_unknown_prior_selection_refuses(self):
        self.data['prior_source_kit_selection_reviewed']=False;self.save()
        with self.assertRaisesRegex(ValueError,'review required'):M.prove(self.spec)


if __name__=='__main__':unittest.main()
