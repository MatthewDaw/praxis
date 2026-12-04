"""The worktree reaper archives and never deletes: merged refs move to refs/archive, dirty trees are snapshotted, protected trees stay."""
import io, contextlib


def sc_worktree_reaper_archives_never_deletes(e):
    e.mod('worktree_reaper')
    t = e.mod('test_worktree_reaper')
    for fn in t.TESTS:
        with contextlib.redirect_stdout(io.StringIO()):
            fn()


SCENARIOS = [sc_worktree_reaper_archives_never_deletes]
