#!/usr/bin/env bash
# install.sh FILE... -- install owner edits from /mnt/c/tmp into debt-campaign/wave WITHOUT clobbering concurrent doctor edits:
# 3-way merge (base = the last owner-installed copy in .owner-base/, ours = the live file, theirs = the new owner copy).
set -euo pipefail
W=/home/mattd/audits/mvpvu-20261128/debt-campaign/wave
mkdir -p $W/.owner-base $W/logs/install-backups
for f in "$@"; do
  new=/mnt/c/tmp/$f; live=$W/$f; base=$W/.owner-base/$f
  [ -f "$live" ] && cp "$live" "$W/logs/install-backups/$f.$(date +%s)"
  if [ ! -f "$live" ] || [ ! -f "$base" ] || cmp -s "$live" "$base"; then cp "$new" "$live"; echo "$f: installed"
  else
    tmp=$(mktemp); cp "$live" "$tmp"
    if git merge-file "$tmp" "$base" "$new"; then cp "$tmp" "$live"; echo "$f: merged with live edits"
    else echo "$f: CONFLICT merging live edits; live file kept, see $tmp"; continue; fi
  fi
  cp "$new" "$base"
done
