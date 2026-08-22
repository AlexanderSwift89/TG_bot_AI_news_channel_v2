#!/usr/bin/env sh
set -eu

APP_DIR=${APP_DIR:-/opt/signal-desk}
COMPOSE_FILE="$APP_DIR/compose.production.yml"
RELEASE_ENV="$APP_DIR/.release.env"
CURRENT_IMAGE_FILE="$APP_DIR/.current-image"
PREVIOUS_IMAGE_FILE="$APP_DIR/.previous-image"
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
docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" up -d --remove-orphans

attempt=0
until docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" exec -T api \
  python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).read()"
do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 12 ]; then
    echo "Rollback image failed its health check." >&2
    exit 1
  fi
  sleep 5
done

printf '%s\n' "$PREVIOUS_IMAGE" > "$CURRENT_IMAGE_FILE"
echo "Rolled back to $PREVIOUS_IMAGE"
