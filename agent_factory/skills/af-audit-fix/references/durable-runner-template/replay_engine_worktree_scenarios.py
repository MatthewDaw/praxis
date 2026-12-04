"""Explicit worktree Git administrative grants (incident 171); local Git, no model or network."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def sc_engine_explicit_nested_worktree_git_admin(e):
    """A runtime cwd with no AUDIT_WT still grants exact admin roots for an explicit nested worktree."""
    engine = e.mod("engine")
    fp = e.fake()
    cwd = fp.root / "runtime"
    cwd.mkdir()
    worktree = fp.root / "shared" / "staging" / "deep" / "families" / "helper"
    worktree.parent.mkdir(parents=True)
    fp.git("worktree", "add", "-qb", "nested-helper", str(worktree), "HEAD")
    admin = subprocess.check_output(["git", "-C", str(worktree), "rev-parse", "--absolute-git-dir"], text=True).strip()
    common_value = subprocess.check_output(["git", "-C", str(worktree), "rev-parse", "--git-common-dir"], text=True).strip()
    common = str((worktree / common_value).resolve())
    with patch.dict(os.environ, {"ENGINE_ADD_DIRS": str(worktree), "AUDIT_WT": "", "AUDIT_TURN_DIR": ""}), patch.object(engine, "A", cwd):
        dirs = engine.add_dirs(cwd)
    check(str(worktree) in dirs, "explicit helper source is not writable")
    check(admin in dirs and common in dirs, "explicit nested worktree lacks exact Git common/admin grants")
    check(str(worktree / ".git") not in dirs, "gitlink file was passed as a writable directory")
    check(len(dirs) == len(set(dirs)), "duplicate writable roots")
    args = engine.codex_argv({"model": "test-model", "effort": "medium"}, cwd, False, None, dirs)
    granted = [args[n + 1] for n, arg in enumerate(args) if arg == "--add-dir"]
    check(admin in granted and common in granted, "computed Git grants did not reach Codex argv")
    readonly = engine.codex_argv({"model": "test-model", "effort": "medium"}, cwd, True, None, dirs)
    check("--add-dir" not in readonly and "read-only" in readonly, "reviewer inherited writer grants")
    # A normal explicit repository has a .git directory rather than a worktree gitlink.
    with patch.dict(os.environ, {"ENGINE_ADD_DIRS": str(fp.repo), "AUDIT_WT": "", "AUDIT_TURN_DIR": ""}), patch.object(engine, "A", cwd):
        direct = engine.add_dirs(cwd)
    check(str(fp.repo / ".git") in direct, "explicit normal repository lacks its Git directory grant")


def sc_engine_plain_extra_dir_does_not_probe_git(e):
    """Plain directories stay writable without discovering unrelated parent-repository metadata."""
    engine = e.mod("engine")
    cwd, plain = e.tmp / "runtime", e.tmp / "plain"
    cwd.mkdir()
    plain.mkdir()
    with patch.dict(os.environ, {"ENGINE_ADD_DIRS": str(plain), "AUDIT_WT": "", "AUDIT_TURN_DIR": ""}), patch.object(engine, "A", cwd), \
            patch.object(engine.subprocess, "run", return_value=subprocess.CompletedProcess([], 128, "", "not git")) as run:
        dirs = engine.add_dirs(cwd)
    check(str(plain) in dirs, "plain explicitly authorized directory was lost")
    check(not any(call.args[0][2] == str(plain) for call in run.call_args_list), "plain extra directory probed for unrelated Git metadata")


SCENARIOS = [sc_engine_explicit_nested_worktree_git_admin, sc_engine_plain_extra_dir_does_not_probe_git]
