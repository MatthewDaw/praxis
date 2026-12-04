# Codex and Claude runners

The same `SKILL.md`, browser workflow, Praxis records and acceptance conditions apply
to both engines. Install the skill directory in `~/.agents/skills/af-audit-fix` for
Codex and `~/.claude/skills/af-audit-fix` for Claude (symlink the canonical source
where supported). Codex invocation: `$af-audit-fix`. Claude personal-skill invocation:
`/af-audit-fix`. When installed as part of the `agent-factory` Claude plugin,
the namespaced invocation is `/agent-factory:af-audit-fix` instead.

For unattended Linux/WSL jobs, use the existing
[`scripts/af-runtime-setup.py`](../../../scripts/af-runtime-setup.py) and
[`docs/managed-runtime.md`](../../../docs/managed-runtime.md). The runtime owns
service lifetime, recovery and worker dispatch. Select its backend explicitly and
preserve the operator's model choice. Do not create a second audit supervisor.
Praxis must be reachable using the execution host's own configured identity; a
successful model response alone does not prove Praxis authentication works.

## Bounded compatibility runs

`scripts/run-agent.mjs` is a one-shot process adapter for either CLI, including native
Windows. It does not schedule, retry, resume or decide audit phases. It leaves model
selection and existing CLI configuration intact and never falls back to another
provider. Example (substitute paths using your shell's normal quoting):

```sh
node scripts/run-agent.mjs --engine codex --cwd /trusted/checkout \
  --prompt-file /private/audit-prompt.txt --output-dir /private/attempt-1
node scripts/run-agent.mjs --engine claude --cwd /trusted/checkout \
  --prompt-file /private/audit-prompt.txt --output-dir /private/attempt-2
```

Use an existing trusted Git checkout with Codex; the adapter does not disable its
repository trust check. Authentication and configured MCP servers remain CLI-owned.
Explicitly name the installed binary with `--cli-path` if it is absent from PATH.
Windows npm `.cmd` shims are bypassed through their installed JavaScript entry point
using Node; arbitrary batch files are refused rather than passed through `cmd.exe`.
Native Claude `.exe` and Codex executables work directly.

Prompts go through stdin, never process arguments. The output directory contains
private `events.jsonl`, `stderr.log`, `final.txt` and `process.json`; use a new directory
for each attempt. Logs may contain private application data. On Windows secure the
parent directory's ACL: POSIX file modes do not enforce Windows ACLs. `process.json`
is process diagnostics only, never authoritative audit state or evidence of a pass.
Nonzero exit, provider error events, malformed output, missing completion events,
interruption or timeout make the adapter fail. The optional `--timeout-ms` bounds a
smoke test; omit it for healthy long-running audit work under the managed runtime.

Default permissions preserve configured capabilities and deny interactive permission
prompts. `--permissions workspace-write` explicitly maps to Codex `workspace-write`
and Claude `acceptEdits`; Claude still needs configured permission for shell commands.
`--permissions full-access` maps to Codex `danger-full-access` and Claude
`bypassPermissions`. Use that only within already authorized execution scope; the
adapter never chooses it automatically. Do not copy another machine's entire config
or real browser profile merely to satisfy authentication.

Compatibility checked against local Codex 0.169.0 and Claude Code 2.1.326 CLI help.
Claude's official [programmatic execution documentation](https://code.claude.com/docs/en/headless)
describes print mode, structured output and permission handling; its
[skills documentation](https://code.claude.com/docs/en/skills) describes personal
and plugin command discovery. Recheck installed CLI help when upgrading either CLI.

## Per-role engine switch for durable runners (Claude or Codex, one file)

A long unattended runner launches many kinds of model turn (campaign area/cleanup/gate
turns, audit repair writers and hands-on turns, the gate reviewer, the browser checker,
the doctor). When one engine's credits run low, move only the turns that make sense.
[`durable-runner-template/engine.py`](durable-runner-template/engine.py) is the one seam,
and `shared/engine.json` ([example](durable-runner-template/engine.example.json)) names
the engine per role. Missing or unreadable file means Claude everywhere.

- **Model policy.** Writers, reviewers, checkers and cleanup chunks default to Sonnet (Codex at medium effort); the top tier
  (Opus, Codex at high effort) only for hard cases: the same failure signature twice, a regression, hands-on and convergence
  turns. The doctor ALWAYS runs at the top tier (`doctor` role; doctor-required.md).
- **Claude path is unchanged.** A launcher keeps building its `claude -p ...` command; for a
  Codex role it only puts `engine.py run --role R --engine codex --` in front of it (`engine.wrap`).
  The wrapper reads the prompt on stdin and prints Claude-compatible `stream-json` (a `system`
  event first, a final `result` event with `is_error`, `result`, `num_turns`, `total_cost_usd`)
  or `json` (one object), so every existing parser, `done.json` writer and usage-limit detector
  keeps working. The turn still writes its own `result.json`.
- **Equivalent permissions.** `codex exec --ignore-user-config -s workspace-write -c
  sandbox_workspace_write.network_access=true -c approval_policy="never" --ephemeral --json -C <cwd>`,
  plus `--add-dir` for the turn's own directories, tool caches and EVERY `.git` directory
  (workspace-write otherwise makes `.git` read-only and nothing can commit; a worktree's `.git`
  *file* must not be passed, it breaks the sandbox). Explicit extra worktrees in `ENGINE_ADD_DIRS` (colon-separated paths)
  receive their actual `git rev-parse --git-common-dir` and `--git-dir` roots too, at any nesting depth, even when the runtime
  cwd is not a repository and `AUDIT_WT` is unset. Only existing candidate directories with their own `.git` file/directory are
  probed; plain extra directories do not discover unrelated parent Git metadata. A `--tools ""` turn (reviewer) runs
  `-s read-only`. The launcher's systemd unit keeps its `MemoryMax`/`RuntimeMaxSec`; the wrapper
  forwards SIGTERM to Codex.
- **File-claim hooks.** A Claude `--settings` PreToolUse hook becomes a Codex PreToolUse hook on
  `apply_patch` (`-c hooks.PreToolUse=[...]`, `--enable hooks --dangerously-bypass-hook-trust`,
  exit 2 + stderr blocks). The hook script reads `tool_input.command` (the patch text) and claims
  every `*** Add/Update/Delete File:` and `*** Move to:` path. Shell-written edits bypass it on
  both engines.
- **Sandboxed launchers** (`ProtectHome=tmpfs`) call `engine.sandbox_binds(roles)` and add the
  result: the wrapper directory and the Codex npm package read-only, the Codex login directory and
  the engine log directory read-write (a snapshot of `engine.json` is left there because `shared/`
  is not mounted). Auth is read and refreshed in place by Codex; never copy or print it.
- **Escalation.** Claude tier -> Codex model + effort in `engine.json` (`sonnet` medium, `opus`
  the same model at `high`, `haiku` low). Probe which models the login can use before naming one:
  a model listed in Codex's cache can still be refused for the account.
- **Fallback, logged.** A Codex turn that fails for an engine reason (auth, quota, model refused,
  crash before any work, or a quota/auth error mid-turn) is retried ONCE on Claude Sonnet with the
  same prompt (plus a note to read `git status` first if work had started) and logged to
  `shared/engine/events.jsonl`. An ordinary failure after real work is NOT retried. Three quota
  fallbacks for a role inside the window switch that role back to `claude` in `engine.json` (atomic)
  and leave `shared/doctor-trigger.json`; `engine.py reconcile` (wrapper, campaign tick, doctor start)
  does it from the host. This is the only place a runner falls back across providers, and it says so
  in the transcript (`engine_fallback` event); the one-shot `scripts/run-agent.mjs` adapter above
  still never falls back.
- **A Claude usage cap holds only Claude roles.** The shared backoff file must not stall roles that
  run on Codex (`limit_wait(role)`, the campaign start hold).
- **What to keep on Claude.** The independent reviewer (a second model checks the writer; its volume
  is small), the browser checker until its evidence contract is proven on Codex, and the doctor
  (small, cheap, proven) unless the Claude cap makes it impractical.
- **Prove it** with [`test_engine.py`](durable-runner-template/test_engine.py) (fake Codex and Claude:
  success, quota/auth/crash fallback, late failure not retried, repeated-quota switch-back,
  Claude passthrough, hook payload) and one real Codex turn collected by the runner.
