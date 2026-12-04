# UNDO wave mode

Everything wave mode does is reversible; nothing is pushed and no branch is deleted.

1. Stop it:
       touch debt-campaign/wave/control/STOP
       systemctl --user stop mvpvu-debt-wave.service
       systemctl --user stop 'mvpvu-wave-*'          # running workers / integration (their branches keep their commits)
       systemctl --user disable mvpvu-debt-wave.service; rm ~/.config/systemd/user/mvpvu-debt-wave.service; systemctl --user daemon-reload
2. Resume the per-chunk campaign:  python3 debt-campaign/campaign.py resume
   and drop the wave-mode line from debt-campaign/doctor-prompt.md (a copy without it: doctor-prompt.md.pre-wave-*).
3. Move debt/main back (every wave landing is a fast-forward recorded in shared/landed.jsonl as {"kind":"wave","from","to"}):
       git --git-dir=$A/repo.git update-ref refs/heads/debt/main <from-sha-of-the-first-wave-to-undo> <current-tip>
   The landed commits stay reachable from refs/heads/debt/wave-N (and debt/wave-mech for the mechanical phase).
   A single bad wave can instead be reverted on top: git revert -m 1 <merge commits of that wave>.
4. Worktrees: $A/wave-wt/* are regenerable; `git worktree remove --force` them when wave mode is retired.
