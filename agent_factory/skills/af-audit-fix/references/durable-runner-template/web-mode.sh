#!/bin/bash
# web-mode.sh -- serve a lane's web app from a PRODUCTION BUILD instead of the Vite dev server (row 137, 2026-12-03). Sourced by the project's
# stack hooks (stack_app_start); never executed.
#
#   web_mode_resolve        sets WEBMODE=build|dev and DIST. Build only when the lane opted in ($LANE_DIR/web-build, written by the campaign's
#                           lane helper `up`; or $ROOT/shared/web-build-recheck for recheck stacks) AND $LANE_DIR/web-dev (the per-lane fallback
#                           flag) is absent; a failed build falls back to dev by itself and says why in $LANE_DIR/state/web-mode.
#   web_build_cache         builds the web app ONCE per served tree sha into $ROOT/web-build-cache/<sha12>-<VITE_* env hash> (flock; lanes serving
#                           the same tree reuse it; a dirty tree gets a private $LANE_DIR/web-dist). Cache dirs older than 2 days are pruned.
#   web_serve_cmd           the command to start: `vite preview` (build; same port, same /api proxy rules as the dev config, every extra proxy rule
#                           the lane adds to server.proxy must be mirrored in preview.proxy by the generated config) or the dev server.
# Project knobs: WEB_APP_DIR (dir holding vite.config.js), WEB_BUILD_CMDS (default: `vite build --outDir "$OUT"`; add the league/secondary build there),
# WEB_VITE_BIN. Measured in the first project: web process 2.0 GB RSS (dev, after the first pages) -> ~0.1 GB (preview); build 32 s once per sha.
# The build MUST run with NODE_ENV=production: a lane stack usually exports NODE_ENV=development for its API, and vite build then keeps
# `import.meta.env.DEV` branches (first project: a dev-only module import the build had externalized broke a page at runtime).
# Caveat: `import.meta.env.DEV` code (demo portals, dev-only routes) is absent from a build: specs that depend on it must run with web-dev set.
web_build_wanted() {
  [ -f "$LANE_DIR/web-dev" ] && return 1
  [ -f "$LANE_DIR/web-build" ] && return 0
  [ -f "$ROOT/shared/web-build-recheck" ] && [ "$(cat "$LANE_DIR/role" 2>/dev/null)" = recheck ] && return 0
  return 1
}
web_build_cache() {   # $1 = tree root holding WEB_APP_DIR; sets DIST; non-zero = unavailable
  local tree=$1 sha envh dist lock t0
  sha=$(git -C "$tree" rev-parse HEAD 2>/dev/null) || return 1
  if [ -n "$(git -C "$tree" status --porcelain --untracked-files=normal 2>/dev/null)" ]; then dist="$LANE_DIR/web-dist"; rm -rf "$dist"
  else envh=$({ env | grep '^VITE_' | sort; } | sha256sum | cut -c1-8); dist="$ROOT/web-build-cache/${sha:0:12}-$envh-prod"; fi
  mkdir -p "$ROOT/web-build-cache"
  if [ ! -f "$dist/.build-ok" ]; then
    lock="$ROOT/web-build-cache/.lock-$(basename "$dist")"; exec 8>"$lock"; flock -w 1200 8 || return 1
    if [ ! -f "$dist/.build-ok" ]; then
      t0=$(date +%s); rm -rf "$dist.tmp"; OUT="$dist.tmp"
      ( cd "$tree/${WEB_APP_DIR:-.}"; export NODE_OPTIONS=--max-old-space-size=2800 NODE_ENV=production
        eval "${WEB_BUILD_CMDS:-${WEB_VITE_BIN:-npx vite} build --outDir \"\$OUT\" --emptyOutDir}" ) >> "$LANE_DIR/stack/web-build.log" 2>&1 || { rm -rf "$dist.tmp"; exec 8>&-; return 1; }
      [ -f "$dist.tmp/index.html" ] || { rm -rf "$dist.tmp"; exec 8>&-; return 1; }
      rm -rf "$dist"; mv "$dist.tmp" "$dist"; echo "{\"sha\":\"$sha\",\"seconds\":$(( $(date +%s) - t0 ))}" > "$dist/.build-ok"
    fi
    exec 8>&-
  fi
  find "$ROOT/web-build-cache" -maxdepth 1 -mindepth 1 -type d -mtime +2 -not -name "$(basename "$dist")" -exec rm -rf {} + 2>/dev/null || true
  touch "$dist"; DIST=$dist
}
web_mode_resolve() {   # $1 = tree root
  WEBMODE=dev; DIST=""; mkdir -p "$LANE_DIR/state"
  if web_build_wanted; then
    if web_build_cache "$1"; then WEBMODE=build; echo "build $DIST" > "$LANE_DIR/state/web-mode"
    else echo "dev (build failed or unavailable $(date -Is); see $LANE_DIR/stack/web-build.log)" > "$LANE_DIR/state/web-mode"; fi
  else echo dev > "$LANE_DIR/state/web-mode"; fi
}
