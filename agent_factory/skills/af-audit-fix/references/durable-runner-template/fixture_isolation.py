"""Copies and writes for adversarial controls; production references stay read-only.

Mutators accept only fixture copies. Every write validates the fixture boundary,
rejects links and replaces an inode atomically, so a negative control cannot
follow a descriptor into original audit evidence.
"""
import hashlib
import json
import os
import tempfile
from pathlib import Path


class FixtureIsolationError(ValueError):
    pass


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FixtureSandbox:
    def __init__(self, root):
        root = Path(root).absolute()
        if root.exists():
            raise FixtureIsolationError('fixture root must be new')
        if root.parent.resolve() != root.parent:
            raise FixtureIsolationError('fixture root parent contains a symlink')
        root.mkdir()
        self.root = root.resolve()

    def _target(self, path, *, existing):
        path = Path(path)
        if not path.is_absolute():
            path = self.root / path
        if '..' in path.parts or path == self.root or not path.is_relative_to(self.root):
            raise FixtureIsolationError('write outside fixture root')
        for ancestor in [path, *path.parents]:
            if ancestor == self.root:
                break
            if ancestor.is_symlink():
                raise FixtureIsolationError('fixture write follows a symlink')
        if not path.parent.is_dir() or path.parent.resolve() != path.parent:
            raise FixtureIsolationError('fixture parent is missing or linked')
        if path.exists():
            if not path.is_file() or path.stat().st_nlink != 1:
                raise FixtureIsolationError('fixture target must be a private regular file')
        elif existing:
            raise FixtureIsolationError('mutate a fixture copy, never an original reference')
        return path

    def write(self, path, data, *, replace=False):
        path = self._target(path, existing=replace)
        if path.exists() and not replace:
            raise FixtureIsolationError('fixture already exists')
        descriptor, temporary = tempfile.mkstemp(prefix='.fixture-', dir=path.parent)
        try:
            with os.fdopen(descriptor, 'wb') as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            # Recheck after producing bytes. No original file is opened for write.
            self._target(path, existing=replace)
            if not replace and path.exists():
                raise FixtureIsolationError('fixture target appeared during write')
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return {'path': str(path), 'sha256': digest(path)}

    def copy(self, source, name):
        source = Path(source)
        if not source.is_file():
            raise FixtureIsolationError('copy source must be a readable file')
        return self.write(name, source.read_bytes())

    def copy_artifact(self, reference, name):
        source = Path(reference['path'])
        if digest(source) != reference['sha256']:
            raise FixtureIsolationError('source artifact hash mismatch')
        return self.copy(source, name)

    def copy_artifact_tree(self, reference, name):
        """Copy a sealed JSON descriptor and every nested sealed artifact.

        Plain path strings are data, not authority to mutate a file. Writers
        still reject those paths unless they name a private fixture copy.
        """
        copied = {}
        active = set()

        def clone(ref, target):
            source = Path(ref['path']).resolve()
            key = (str(source), ref['sha256'])
            if key in copied:
                return copied[key]
            if key in active:
                raise FixtureIsolationError('cyclic sealed artifact descriptor')
            active.add(key)
            raw = source.read_bytes()
            if hashlib.sha256(raw).hexdigest() != ref['sha256']:
                raise FixtureIsolationError('source artifact hash mismatch')
            changed = False

            def walk(value):
                nonlocal changed
                if isinstance(value, dict) and set(value) == {'path', 'sha256'}:
                    changed = True
                    return clone(value, 'artifact-' + str(len(copied)) + '-' + str(len(active)) + '.json')
                if isinstance(value, dict):
                    return {key: walk(child) for key, child in value.items()}
                if isinstance(value, list):
                    return [walk(child) for child in value]
                return value

            try:
                value = walk(json.loads(raw))
            except (UnicodeDecodeError, json.JSONDecodeError):
                value = None
            data = (json.dumps(value, indent=2) + '\n').encode() if changed else raw
            result = self.write(target, data)
            active.remove(key)
            copied[key] = result
            return result

        return clone(reference, name)

    def rewrite_json(self, reference, change):
        path = self._target(reference['path'], existing=True)
        if digest(path) != reference['sha256']:
            raise FixtureIsolationError('fixture artifact hash mismatch')
        data = json.loads(path.read_bytes())
        change(data)
        return self.write(path, (json.dumps(data, indent=2) + '\n').encode(), replace=True)


class ProtectedArtifacts:
    """Independent before/after check, in addition to prevention at every write."""
    def __init__(self, paths):
        self.before = {str(Path(path).resolve()): digest(path) for path in paths}

    def verify(self):
        after = {path: digest(path) for path in self.before}
        if after != self.before:
            raise FixtureIsolationError('protected original artifact changed')
        return after
