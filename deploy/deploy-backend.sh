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
FAILED_IMAGE_FILE="$APP_DIR/.failed-image"

probe() {
  docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" exec -T api \
    python -c "import sys,urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/$1', timeout=$2).read()"
}

wait_for_api() {
  # Liveness first: /healthz deliberately never touches SQLite, so it answers as
  # soon as the process is up.
  attempt=0
  until probe healthz 3
  do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 12 ]; then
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

if [ -f "$CURRENT_IMAGE_FILE" ]; then
  cp "$CURRENT_IMAGE_FILE" "$PREVIOUS_IMAGE_FILE"
fi

if [ -f "$RELEASE_ENV" ] && docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" ps --status running api | grep -q api; then
  docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" exec -T api python -c \
    "import datetime,pathlib,sqlite3; source=sqlite3.connect('/app/data/service.sqlite3'); directory=pathlib.Path('/app/data/backups'); directory.mkdir(exist_ok=True); target=sqlite3.connect(directory / ('service-' + datetime.datetime.now(datetime.UTC).strftime('%Y%m%dT%H%M%SZ') + '.sqlite3')); source.backup(target); target.close(); source.close(); backups=sorted(directory.glob('service-*.sqlite3')); [item.unlink() for item in backups[:-14]]"
fi

printf 'IMAGE_REF=%s\n' "$IMAGE_REF" > "$RELEASE_ENV"
chmod 600 "$RELEASE_ENV"

docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" pull api
docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" up -d --remove-orphans

if ! wait_for_api; then
  echo "Backend health check failed; rolling back." >&2
  printf '%s\n' "$IMAGE_REF" > "$FAILED_IMAGE_FILE"
  if [ -f "$PREVIOUS_IMAGE_FILE" ]; then
    PREVIOUS_IMAGE=$(cat "$PREVIOUS_IMAGE_FILE")
    printf 'IMAGE_REF=%s\n' "$PREVIOUS_IMAGE" > "$RELEASE_ENV"
    docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" up -d --remove-orphans
    if ! wait_for_api; then
      echo "Automatic rollback also failed its health check." >&2
      exit 1
    fi
  fi
  exit 1
fi

docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" up -d --force-recreate caddy
printf '%s\n' "$IMAGE_REF" > "$CURRENT_IMAGE_FILE"
echo "Deployed $IMAGE_REF"
