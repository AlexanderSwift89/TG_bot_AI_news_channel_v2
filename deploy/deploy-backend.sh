#!/usr/bin/env sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "usage: deploy-backend.sh <immutable-image-reference>" >&2
  exit 2
fi

IMAGE_REF=$1
APP_DIR=${APP_DIR:-/opt/signal-desk}
COMPOSE_FILE="$APP_DIR/compose.production.yml"
RELEASE_ENV="$APP_DIR/.release.env"
CURRENT_IMAGE_FILE="$APP_DIR/.current-image"
PREVIOUS_IMAGE_FILE="$APP_DIR/.previous-image"
# The image before the previous one. With a single .previous-image a release
# whose rollback also failed left nothing to fall back to.
OLDER_IMAGE_FILE="$APP_DIR/.previous-image.2"
FAILED_IMAGE_FILE="$APP_DIR/.failed-image"

compose() {
  docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" "$@"
}

probe() {
  compose exec -T api \
    python -c "import sys,urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/$1', timeout=$2).read()"
}

dump_api_log() {
  # The one thing this script never did. A container that starts and then fails
  # its healthcheck reports exactly `container signal-desk-api-1 is unhealthy`
  # and nothing else, while the traceback that explains it sits in the container
  # log where no one is looking. Everything below is a failure path, so there is
  # no such thing as too much detail here.
  echo "--- api container log (last 200 lines) ---" >&2
  compose logs --no-color --tail 200 api >&2 || true
  echo "--- end of api container log ---" >&2
}

preflight() {
  # Ask the *new* image whether it accepts the *deployed* configuration, while
  # the current release is still serving. A release that would die on import --
  # a setting it now requires, a value it no longer accepts -- is refused here,
  # with the reason printed, and production is left untouched.
  #
  # `run --rm --no-deps` uses the api service definition, so it reads the same
  # `.env` through the same compose parsing the real container gets; a check
  # against anything else would be checking the wrong thing.
  compose run --rm --no-deps -T api python -m app.preflight
}

wait_for_api() {
  # Liveness first: /healthz deliberately never touches SQLite, so it answers as
  # soon as the process is up.
  # 18 x 5s = 90s. The first start after a release that carries a data migration
  # rewrites rows before uvicorn binds, and that work scales with the content
  # tables rather than with anything this script can see.
  attempt=0
  until probe healthz 3
  do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 18 ]; then
      echo "Backend never answered /healthz." >&2
      return 1
    fi
    sleep 5
  done

  # Then readiness, because /healthz alone can no longer fail a bad release. A
  # broken schema, a lost migration or a read-only data disk all leave the
  # process answering /healthz perfectly while the service cannot serve a single
  # row -- and this is the only check whose result triggers the rollback below.
  # The container was just recreated, so no publication can be holding db.lock;
  # a short budget is enough and keeps a genuinely stuck database from stalling
  # the deploy.
  attempt=0
  until probe readyz 10
  do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 3 ]; then
      echo "Backend is live but not ready: the database probe failed." >&2
      return 1
    fi
    sleep 10
  done
}

case "$IMAGE_REF" in
  *:latest|*:main|"")
    echo "Refusing a mutable or empty image reference: $IMAGE_REF" >&2
    exit 2
    ;;
esac

cd "$APP_DIR"
test -f "$COMPOSE_FILE"
test -f .env
test -f .deploy.env
if ! mountpoint -q "$APP_DIR/data"; then
  echo "Persistent data disk is not mounted at $APP_DIR/data; deployment aborted." >&2
  exit 1
fi

if [ -s "$PREVIOUS_IMAGE_FILE" ]; then
  cp "$PREVIOUS_IMAGE_FILE" "$OLDER_IMAGE_FILE"
fi
if [ -f "$CURRENT_IMAGE_FILE" ]; then
  cp "$CURRENT_IMAGE_FILE" "$PREVIOUS_IMAGE_FILE"
fi

if [ -f "$RELEASE_ENV" ] && compose ps --status running api | grep -q api; then
  compose exec -T api python -c \
    "import datetime,pathlib,sqlite3; source=sqlite3.connect('/app/data/service.sqlite3'); directory=pathlib.Path('/app/data/backups'); directory.mkdir(exist_ok=True); target=sqlite3.connect(directory / ('service-' + datetime.datetime.now(datetime.UTC).strftime('%Y%m%dT%H%M%SZ') + '.sqlite3')); source.backup(target); target.close(); source.close(); backups=sorted(directory.glob('service-*.sqlite3')); [item.unlink() for item in backups[:-14]]"
fi

printf 'IMAGE_REF=%s\n' "$IMAGE_REF" > "$RELEASE_ENV"
chmod 600 "$RELEASE_ENV"

compose pull api

if ! preflight; then
  echo "The deployed configuration is not accepted by $IMAGE_REF; deployment aborted." >&2
  echo "Nothing was replaced: the previous release is still serving." >&2
  printf '%s\n' "$IMAGE_REF" > "$FAILED_IMAGE_FILE"
  printf 'IMAGE_REF=%s\n' "$(cat "$CURRENT_IMAGE_FILE" 2>/dev/null || echo "$IMAGE_REF")" > "$RELEASE_ENV"
  exit 1
fi

# `--no-deps api`, not a bare `up -d`. Caddy declares `depends_on: api:
# service_healthy`, which turns a plain `up -d` into a blocking health gate that
# fails the command before any line below runs -- so under `set -eu` the wait,
# the log dump and the rollback were all unreachable for the one failure they
# exist to handle. That is exactly how a release once failed with nothing but
# `container signal-desk-api-1 is unhealthy` to show for it. The health gate
# belongs to `wait_for_api`, which can report and recover; caddy is brought up
# afterwards, by which point api is known to be healthy.
compose up -d --no-deps api

if ! wait_for_api; then
  echo "Backend health check failed; rolling back." >&2
  dump_api_log
  printf '%s\n' "$IMAGE_REF" > "$FAILED_IMAGE_FILE"
  if [ -f "$PREVIOUS_IMAGE_FILE" ]; then
    PREVIOUS_IMAGE=$(cat "$PREVIOUS_IMAGE_FILE")
    printf 'IMAGE_REF=%s\n' "$PREVIOUS_IMAGE" > "$RELEASE_ENV"
    compose up -d --no-deps api
    if ! wait_for_api; then
      echo "Automatic rollback to $PREVIOUS_IMAGE also failed its health check." >&2
      dump_api_log
      exit 1
    fi
    echo "Rolled back to $PREVIOUS_IMAGE." >&2
  fi
  exit 1
fi

compose up -d --remove-orphans --force-recreate caddy
printf '%s\n' "$IMAGE_REF" > "$CURRENT_IMAGE_FILE"
echo "Deployed $IMAGE_REF"
