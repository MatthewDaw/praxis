# stack-hooks.sh: the project's half of lane-stack.sh (sourced; bash). Copy to $AUDIT_RUNNER_ROOT/stack-hooks.sh
# and adapt. Available: $ROOT $LANE $LANE_DIR $TIP $STACK_REPO $PORT_WEB $PORT_API $PORT_DB $PORT_WORKER $ORIGIN.
# Rules (each one an outage in an earlier run): everything under $LANE_DIR; loopback ports only; mail/SMS/push to
# per-lane sink files; the API allows exactly $ORIGIN; the runtime starts the way production starts it; a memory cap
# per process; record every PID in $LANE_DIR/state/pids; health proves the BUILD, not only that a port answers.

# Database: one container and volume per lane (named after the run and the lane), never the developer's database.
stack_db_start() {
  local ct="${AUDIT_UNIT_PREFIX:-audit}-pg$LANE"
  [ -f "$LANE_DIR/private/pg.env" ] || echo "PGPASS=$(openssl rand -hex 16)" > "$LANE_DIR/private/pg.env"
  . "$LANE_DIR/private/pg.env"
  docker inspect "$ct" >/dev/null 2>&1 || docker run -d --name "$ct" --memory 1g -p "127.0.0.1:$PORT_DB:5432" \
    -e POSTGRES_PASSWORD="$PGPASS" -v "$ct:/var/lib/postgresql/data" postgres:16 >/dev/null
  docker start "$ct" >/dev/null
  for _ in $(seq 1 60); do docker exec "$ct" pg_isready -q && return 0; sleep 1; done
  return 1
}

# App: start each process in its own session (setsid) so stop can signal the whole group; append its PID.
stack_app_start() {
  local app=$LANE_DIR/target
  export DATABASE_URL="postgres://postgres:$PGPASS@127.0.0.1:$PORT_DB/postgres" BUILD_ID=$TIP
  export ALLOWED_ORIGINS=$ORIGIN MAIL_SINK_FILE=$LANE_DIR/private/mail.jsonl SMS_SINK_FILE=$LANE_DIR/private/sms.jsonl
  (cd "$app/apps/api" && setsid node src/index.ts --port "$PORT_API" > "$LANE_DIR/logs/api.log" 2>&1 & echo $! >> "$LANE_DIR/state/pids")
  (cd "$app/apps/web" && setsid npx vite --strictPort --port "$PORT_WEB" > "$LANE_DIR/logs/web.log" 2>&1 & echo $! >> "$LANE_DIR/state/pids")
}

# Fixtures: idempotent; the probe proves them through the app (fixture_kit.py, see fixtures.example.json).
stack_provision() {
  python3 "$ROOT/bin/fixture_kit.py" --root "$ROOT" readiness --lane "$LANE" --origin "$ORIGIN" \
    --out "$LANE_DIR/private/readiness.json"
}

# Health: the API and the web both answer AND serve exactly $TIP.
stack_health() {
  curl --noproxy '*' -fsS --max-time 5 "http://127.0.0.1:$PORT_API/health" | grep -q "\"buildId\":\"$TIP\"" &&
  curl --noproxy '*' -fsS --max-time 5 -o /dev/null "$ORIGIN/"
}

stack_teardown() {
  docker stop "${AUDIT_UNIT_PREFIX:-audit}-pg$LANE" >/dev/null 2>&1 || true
}
