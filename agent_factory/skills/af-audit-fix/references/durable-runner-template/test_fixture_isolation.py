import json
import os
import tempfile
import unittest
from pathlib import Path

from fixture_isolation import FixtureIsolationError, FixtureSandbox, ProtectedArtifacts, digest


class FixtureIsolationControls(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()
        self.original = self.directory / 'native-metadata.json'
        self.original.write_text('{"complete": true}')
        self.original_ref = dict(path=str(self.original), sha256=digest(self.original))
        self.protected = ProtectedArtifacts([self.original])
        self.sandbox = FixtureSandbox(self.directory / 'controls')

    def tearDown(self):
        self.protected.verify()

    def test_copy_and_mutate_private_descriptor_preserves_native(self):
        copied = self.sandbox.copy_artifact(self.original_ref, 'metadata.json')
        changed = self.sandbox.rewrite_json(copied, lambda data: data.update(complete=False))
        self.assertFalse(json.loads(Path(changed['path']).read_text())['complete'])
        self.assertTrue(json.loads(self.original.read_text())['complete'])

    def test_original_descriptor_is_rejected_before_write(self):
        with self.assertRaisesRegex(FixtureIsolationError, 'outside fixture'):
            self.sandbox.rewrite_json(self.original_ref, lambda data: data.update(complete=False))

    def test_nested_sealed_references_are_copied_before_mutation(self):
        descriptor = self.directory / 'proof.json'
        descriptor.write_text(json.dumps(dict(candidate=self.original_ref, nested=[dict(meta=self.original_ref)])))
        copied = self.sandbox.copy_artifact_tree(dict(path=str(descriptor), sha256=digest(descriptor)), 'proof.json')
        value = json.loads(Path(copied['path']).read_bytes())
        self.assertEqual(value['candidate'], value['nested'][0]['meta'])
        self.assertTrue(Path(value['candidate']['path']).is_relative_to(self.sandbox.root))
        changed = self.sandbox.rewrite_json(value['candidate'], lambda data: data.update(complete=False))
        self.assertFalse(json.loads(Path(changed['path']).read_bytes())['complete'])
        self.assertTrue(json.loads(self.original.read_bytes())['complete'])

    def test_absolute_escape_is_rejected(self):
        with self.assertRaisesRegex(FixtureIsolationError, 'outside fixture'):
            self.sandbox.write(self.original, b'changed', replace=True)

    def test_parent_traversal_is_rejected(self):
        with self.assertRaisesRegex(FixtureIsolationError, 'outside fixture'):
            self.sandbox.write('../native-metadata.json', b'changed', replace=True)

    def test_symlink_file_is_rejected(self):
        link = self.sandbox.root / 'link.json'
        link.symlink_to(self.original)
        with self.assertRaisesRegex(FixtureIsolationError, 'symlink'):
            self.sandbox.rewrite_json(dict(path=str(link), sha256=digest(link)), lambda data: data.clear())

    def test_symlink_parent_is_rejected(self):
        link = self.sandbox.root / 'outside'
        link.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaisesRegex(FixtureIsolationError, 'symlink'):
            self.sandbox.write(link / self.original.name, b'changed', replace=True)

    def test_hardlinked_native_inode_is_rejected(self):
        link = self.sandbox.root / 'linked-native.json'
        os.link(self.original, link)
        with self.assertRaisesRegex(FixtureIsolationError, 'private regular file'):
            self.sandbox.rewrite_json(dict(path=str(link), sha256=digest(link)), lambda data: data.clear())

    def test_unsealed_source_and_existing_copy_are_rejected(self):
        wrong = dict(self.original_ref, sha256='0' * 64)
        with self.assertRaisesRegex(FixtureIsolationError, 'hash mismatch'):
            self.sandbox.copy_artifact(wrong, 'copy.json')
        self.sandbox.copy_artifact(self.original_ref, 'copy.json')
        with self.assertRaisesRegex(FixtureIsolationError, 'already exists'):
            self.sandbox.copy_artifact(self.original_ref, 'copy.json')

    def test_fixture_tampering_is_rejected(self):
        copied = self.sandbox.copy_artifact(self.original_ref, 'metadata.json')
        Path(copied['path']).write_text('{}')
        with self.assertRaisesRegex(FixtureIsolationError, 'hash mismatch'):
            self.sandbox.rewrite_json(copied, lambda data: data.clear())

    def test_protected_artifact_change_is_detected(self):
        local = self.sandbox.copy_artifact(self.original_ref, 'local.json')
        guard = ProtectedArtifacts([local['path']])
        self.sandbox.rewrite_json(local, lambda data: data.update(complete=False))
        with self.assertRaisesRegex(FixtureIsolationError, 'protected original'):
            guard.verify()


if __name__ == '__main__':
    unittest.main(verbosity=2)
