#!/bin/bash
# Render systemd/PREFIX-*.{service,timer} into ~/.config/systemd/user and enable the timers.
# Installs the doctor too (see doctor_kit.py) unless NO_DOCTOR=1.
# Usage: install-units.sh ROOT PREFIX REPAIR_CMD LANE_CMD BOOT_CMD MODEL_ENV_FILE
# Needs: systemd as WSL init ([boot] systemd=true in /etc/wsl.conf) and `loginctl enable-linger $USER`.
set -euo pipefail
ROOT=$1 PREFIX=$2 REPAIR_CMD=$3 LANE_CMD=$4 BOOT_CMD=$5 MODEL_ENV_FILE=$6
PRAXIS_WORKTREE=${PRAXIS_WORKTREE:-$HOME/praxis-doctor} PRAXIS_SERVER=${PRAXIS_SERVER:-}   # the doctor's Praxis worktree and the optional live checkout to fast-forward
SRC=$(dirname "$(readlink -f "$0")")/systemd; DST=$HOME/.config/systemd/user
mkdir -p "$DST"
for f in "$SRC"/PREFIX-*; do
  out=$DST/$(basename "$f" | sed "s/^PREFIX/$PREFIX/")
  sed -e "s#@ROOT@#$ROOT#g" -e "s#@PREFIX@#$PREFIX#g" -e "s#@REPAIR_CMD@#$REPAIR_CMD#g" -e "s#@LANE_CMD@#$LANE_CMD#g" \
      -e "s#@BOOT_CMD@#$BOOT_CMD#g" -e "s#@MODEL_ENV_FILE@#$MODEL_ENV_FILE#g" -e "s#@PRAXIS_WORKTREE@#$PRAXIS_WORKTREE#g" -e "s#@PRAXIS_SERVER@#$PRAXIS_SERVER#g" "$f" > "$out"
done
# The doctor is part of every unattended run: its script, rendered prompt and doctor.json land in ROOT/doctor, its timer is
# enabled below. NO_DOCTOR=1 skips it (a deliberate, visible opt-out; the run then has no AI fixer).
if [ "${NO_DOCTOR:-0}" != 1 ]; then python3 "$(dirname "$SRC")/doctor_kit.py" install --root "$ROOT" --prefix "$PREFIX"
else rm -f "$DST/$PREFIX-doctor.service" "$DST/$PREFIX-doctor.timer" "$DST/$PREFIX-praxis-sync.service" "$DST/$PREFIX-praxis-sync.timer"; echo "WARNING: NO_DOCTOR=1, this run has no doctor"; fi
# Make it permanent (row 140): the doctor commits its generic ports to a Praxis worktree; <prefix>-praxis-sync.timer (outside the doctor's sandbox, which hides ~/.ssh) pushes them.
# NO_PRAXIS_SYNC=1 opts out. Create the worktree once: git -C <praxis checkout> worktree add -b doctor/ports $PRAXIS_WORKTREE origin/main (the script skips cleanly until it exists).
[ "${NO_PRAXIS_SYNC:-0}" != 1 ] || rm -f "$DST/$PREFIX-praxis-sync.service" "$DST/$PREFIX-praxis-sync.timer"
systemctl --user daemon-reload
for t in watchdog guard repair recheck overseer $([ "${NO_DOCTOR:-0}" = 1 ] || echo doctor) $([ "${NO_DOCTOR:-0}" = 1 ] || [ "${NO_PRAXIS_SYNC:-0}" = 1 ] || echo praxis-sync); do systemctl --user enable --now "$PREFIX-$t.timer"; done
systemctl --user enable "$PREFIX-boot.service"
loginctl show-user "$USER" -p Linger | grep -q yes || echo "WARNING: run 'loginctl enable-linger $USER' or the units stop with the last session"
