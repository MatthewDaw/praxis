#!/usr/bin/env bash
# install.sh FILE... -- install edits from WAVE_INSTALL_FROM (default /mnt/c/tmp) without clobbering concurrent edits:
# 3-way merge (base = the last owner-installed copy in .owner-base/, ours = the live file, theirs = the new owner copy).
# Doctor edits use their initial source snapshot via WAVE_INSTALL_BASE and WAVE_INSTALL_KEEP_OWNER_BASE=1.
set -euo pipefail
W=/home/mattd/audits/mvpvu-20261128/debt-campaign/wave
mkdir -p $W/.owner-base $W/logs/install-backups
failed=0
for f in "$@"; do
  new=${WAVE_INSTALL_FROM:-/mnt/c/tmp}/$f; live=$W/$f; base=${WAVE_INSTALL_BASE:-$W/.owner-base}/$f
  [ -f "$live" ] && cp "$live" "$W/logs/install-backups/$f.$(date +%s)"
  [ -f "$base" ] && cp "$base" "$W/logs/install-backups/$f.merge-base.$(date +%s)"
  if [ ! -f "$live" ] || [ ! -f "$base" ] || cmp -s "$live" "$base"; then cp "$new" "$live"; echo "$f: installed"
  else
    tmp=$(mktemp); cp "$live" "$tmp"
    if git merge-file "$tmp" "$base" "$new"; then cp "$tmp" "$live"; echo "$f: merged with live edits"
    else echo "$f: CONFLICT merging live edits; live file kept, see $tmp"; failed=1; continue; fi
  fi
  if [ "${WAVE_INSTALL_KEEP_OWNER_BASE:-0}" != 1 ]; then cp "$new" "$W/.owner-base/$f"; fi
done
exit "$failed"
