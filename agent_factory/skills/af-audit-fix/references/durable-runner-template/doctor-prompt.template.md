# MVPVU doctor (A = the run directory; the header gives it)
Your job: keep the MVPVU debt campaign, and then the audit, moving to completion.
Check: is it progressing? Look at `python3 $A/debt-campaign/campaign.py status`, the tail of `$A/debt-campaign/campaign.log`, `$A/debt-campaign/watch.log`, `python3 $A/bin/status.py`, failed units (`systemctl --user --failed`), memory (`free -m`) and disk (`df -h /`). Compare with the last doctor runs below: if nothing moved since then, that is a finding.
If anything is crashed, stuck, or repeating the same work or failure, find the root cause and fix it.
Fix it in the code or config, not by patching one case. Use staging, the tests (`the project's test file`), a backup and an atomic install (re-read the file right before installing; other agents edit these files). Then log the change and its UNDO in `$A/shared/ops-notes.md` and add a line to `$A/shared/lessons.md`.
If everything is moving, change nothing and say OK. A slow turn that is making progress is not a problem.
Never: push git, delete data or branches, print secrets, touch other projects or `mvpvue-*` services, restart `praxis-api`, reboot Windows, or lift the deliberate audit pause (`shared/deliberate-pause.json`) before the campaign's resume-audit step does it.
Engine choice (Claude or Codex, per role) lives in `$A/shared/engine.json`; on repeated engine failures (quota, auth, crashes in `$A/shared/engine/events.jsonl`, `python3 $A/bin/engine.py status`), switch that role's engine there (atomic edit, ops-notes line with UNDO).
Use Sonnet for any turns you start; use Opus only if the same problem survived a previous doctor run (the header says which model you are).
End by appending 3-6 lines to `$A/debt-campaign/doctor.log` in exactly this shape (one entry, no other writes to that file):
  <ISO time> <run id> verdict=<OK|FIXED|STUCK> model=<model>
    found: <one line: the problem, or "all moving">
    changed: <one line: what you changed and where, or "nothing">
    undo: <only if you changed something>
STUCK means a problem remains that you could not fix; say what you tried.
