#!/bin/bash
# Render systemd/PREFIX-*.{service,timer} into ~/.config/systemd/user and enable the timers.
# Usage: install-units.sh ROOT PREFIX REPAIR_CMD LANE_CMD BOOT_CMD MODEL_ENV_FILE
# Needs: systemd as WSL init ([boot] systemd=true in /etc/wsl.conf) and `loginctl enable-linger $USER`.
set -euo pipefail
ROOT=$1 PREFIX=$2 REPAIR_CMD=$3 LANE_CMD=$4 BOOT_CMD=$5 MODEL_ENV_FILE=$6
SRC=$(dirname "$(readlink -f "$0")")/systemd; DST=$HOME/.config/systemd/user
mkdir -p "$DST"
for f in "$SRC"/PREFIX-*; do
  out=$DST/$(basename "$f" | sed "s/^PREFIX/$PREFIX/")
  sed -e "s#@ROOT@#$ROOT#g" -e "s#@PREFIX@#$PREFIX#g" -e "s#@REPAIR_CMD@#$REPAIR_CMD#g" -e "s#@LANE_CMD@#$LANE_CMD#g" \
      -e "s#@BOOT_CMD@#$BOOT_CMD#g" -e "s#@MODEL_ENV_FILE@#$MODEL_ENV_FILE#g" "$f" > "$out"
done
systemctl --user daemon-reload
for t in watchdog guard repair recheck overseer; do systemctl --user enable --now "$PREFIX-$t.timer"; done
systemctl --user enable "$PREFIX-boot.service"
loginctl show-user "$USER" -p Linger | grep -q yes || echo "WARNING: run 'loginctl enable-linger $USER' or the units stop with the last session"
