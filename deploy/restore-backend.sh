#!/usr/bin/env sh
# Restore the SQLite database from a pre-deploy backup -- the documented `cp`
# used to leave three things out, and each of them alone makes the restored
# service start on the wrong data or not at all:
#   * a stale `-wal`/`-shm` pair next to the file, which SQLite replays over
#     the restored image on first open;
#   * the file owner: the container runs as uid 10001, and a root-owned file
#     restored by the operator is read-only for it;
#   * an integrity check before the swap, so a corrupt backup is refused
#     while the current file is still in place.
# The backup is a plain SQLite file, but the credentials of the publication
# surfaces inside it are sealed with SURFACE_SECRET_KEY from /opt/signal-desk/.env
# -- a database restored without that .env has surfaces nobody can read.
#
# Usage: restore-backend.sh <backup-file> [--yes]
set -eu

APP_DIR=${APP_DIR:-/opt/signal-desk}
COMPOSE_FILE="$APP_DIR/compose.production.yml"
RELEASE_ENV="$APP_DIR/.release.env"
DATA_DIR="$APP_DIR/data"
DB_FILE="$DATA_DIR/service.sqlite3"
APP_UID=${APP_UID:-10001}

backup=${1:-}
confirm=${2:-}
if [ -z "$backup" ] || [ ! -s "$backup" ]; then
  echo "usage: $0 <backup-file> [--yes]" >&2
  echo "backups: $(ls -1 "$DATA_DIR/backups"/service-*.sqlite3 2>/dev/null | tail -5 | tr '\n' ' ')" >&2
  exit 2
fi
if ! mountpoint -q "$DATA_DIR"; then
  echo "Persistent data disk is not mounted at $DATA_DIR; restore aborted." >&2
  exit 1
fi
if [ ! -s "$APP_DIR/.env" ] || ! grep -q '^SURFACE_SECRET_KEY=.' "$APP_DIR/.env"; then
  echo "WARNING: $APP_DIR/.env has no SURFACE_SECRET_KEY -- surface credentials in the backup will be unreadable." >&2
fi

compose() {
  docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" "$@"
}

# 1. Check the backup with the same sqlite the service uses, before touching anything.
echo "integrity check of $backup ..."
compose run --rm --no-deps -T -v "$(readlink -f "$backup"):/tmp/restore.sqlite3:ro" api \
  python -c "import sqlite3,sys; c=sqlite3.connect('file:/tmp/restore.sqlite3?mode=ro', uri=True); r=c.execute('pragma integrity_check').fetchone()[0]; v=c.execute('pragma user_version').fetchone()[0]; print('integrity:', r, '| user_version:', v); sys.exit(0 if r=='ok' else 1)"

if [ "$confirm" != "--yes" ]; then
  echo "About to stop api and replace $DB_FILE with $backup. Re-run with --yes to proceed." >&2
  exit 0
fi

# 2. Stop the writer, keep a copy of what is being replaced.
compose stop api
stamp=$(date -u +%Y%m%dT%H%M%SZ)
cp "$DB_FILE" "$DATA_DIR/service.sqlite3.before-restore-$stamp"
# 3. Replace the file and remove any journal left by the stopped process:
#    a stale -wal is replayed over the restored image on first open.
rm -f "$DB_FILE-wal" "$DB_FILE-shm"
cp "$backup" "$DB_FILE"
chown "$APP_UID:$APP_UID" "$DB_FILE"
chmod 640 "$DB_FILE"
# 4. Start and verify.
compose start api
attempt=0
while [ $attempt -lt 30 ]; do
  attempt=$((attempt + 1))
  if compose exec -T api python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=3).read()" >/dev/null 2>&1; then
    echo "restored from $backup; previous file kept as service.sqlite3.before-restore-$stamp"
    compose exec -T api python -c "import sqlite3; c=sqlite3.connect('file:/app/data/service.sqlite3?mode=ro', uri=True); print('published_posts:', c.execute('select count(*) from published_posts').fetchone()[0], '| surface_accounts:', c.execute('select count(*) from surface_accounts').fetchone()[0])"
    exit 0
  fi
  sleep 2
done
echo "api did not become ready after the restore; see: docker compose logs api" >&2
exit 1
