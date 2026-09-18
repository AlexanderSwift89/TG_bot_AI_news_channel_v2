#!/usr/bin/env sh
set -eu

APP_DIR=${APP_DIR:-/opt/signal-desk}
COMPOSE_FILE="$APP_DIR/compose.production.yml"
RELEASE_ENV="$APP_DIR/.release.env"
CURRENT_IMAGE_FILE="$APP_DIR/.current-image"
PREVIOUS_IMAGE_FILE="$APP_DIR/.previous-image"
OLDER_IMAGE_FILE="$APP_DIR/.previous-image.2"
FAILED_IMAGE_FILE="$APP_DIR/.failed-image"

cd "$APP_DIR"
test -s "$PREVIOUS_IMAGE_FILE"
if ! mountpoint -q "$APP_DIR/data"; then
  echo "Persistent data disk is not mounted at $APP_DIR/data; rollback aborted." >&2
  exit 1
fi

PREVIOUS_IMAGE=$(cat "$PREVIOUS_IMAGE_FILE")
if [ -f "$CURRENT_IMAGE_FILE" ]; then
  cp "$CURRENT_IMAGE_FILE" "$FAILED_IMAGE_FILE"
fi

printf 'IMAGE_REF=%s\n' "$PREVIOUS_IMAGE" > "$RELEASE_ENV"
chmod 600 "$RELEASE_ENV"
docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" pull api
# `--no-deps api` for the same reason as in deploy-backend.sh: caddy declares
# `depends_on: api: service_healthy`, so a bare `up -d` waits on the healthcheck
# itself and, on failure, exits the script under `set -eu` before the loop below
# ever runs. This is the recovery path -- it must not be able to fail silently.
docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" up -d --no-deps api

attempt=0
until docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" exec -T api \
  python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).read()"
do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 18 ]; then
    echo "Rollback image failed its health check." >&2
    echo "--- api container log (last 200 lines) ---" >&2
    docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" \
      logs --no-color --tail 200 api >&2 || true
    echo "--- end of api container log ---" >&2
    exit 1
  fi
  sleep 5
done

printf '%s\n' "$PREVIOUS_IMAGE" > "$CURRENT_IMAGE_FILE"
# Shift the history so a second rollback goes one release further back
# instead of re-deploying the image that is already running.
if [ -s "$OLDER_IMAGE_FILE" ]; then
  mv "$OLDER_IMAGE_FILE" "$PREVIOUS_IMAGE_FILE"
fi
echo "Rolled back to $PREVIOUS_IMAGE"
