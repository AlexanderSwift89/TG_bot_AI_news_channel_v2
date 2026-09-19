#!/usr/bin/env sh
# One backup of the SQLite database, taken inside the running api container so
# it uses the same sqlite build as the service. Called before every deploy by
# deploy-backend.sh and nightly by a systemd timer (deployment-guide.ru.md §11).
#
# `VACUUM INTO` rather than `Connection.backup()`: the backup API copies free
# pages too -- after the cover migration a third of the file was freelist, and
# every one of 14 copies carried it. `VACUUM INTO` writes a compact, consistent
# image without touching the live file.
#
# Retention is by age, not by count: copies younger than BACKUP_RETENTION_DAYS
# are kept, and the newest BACKUP_KEEP_MIN are kept whatever their age, so a
# quiet fortnight without deploys never leaves the directory empty.
set -eu

APP_DIR=${APP_DIR:-/opt/signal-desk}
COMPOSE_FILE="$APP_DIR/compose.production.yml"
RELEASE_ENV="$APP_DIR/.release.env"
LABEL=${1:-nightly}
BACKUP_RETENTION_DAYS=${BACKUP_RETENTION_DAYS:-30}
BACKUP_KEEP_MIN=${BACKUP_KEEP_MIN:-3}

compose() {
  docker compose --env-file "$RELEASE_ENV" -f "$COMPOSE_FILE" "$@"
}

if [ ! -f "$RELEASE_ENV" ] || ! compose ps --status running api | grep -q api; then
  echo "api is not running; no backup taken" >&2
  exit 0
fi

compose exec -T api python - "$LABEL" "$BACKUP_RETENTION_DAYS" "$BACKUP_KEEP_MIN" <<'PY'
import datetime, pathlib, sqlite3, sys

label, retention_days, keep_min = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
directory = pathlib.Path("/app/data/backups")
directory.mkdir(exist_ok=True)
stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
target = directory / f"service-{stamp}-{label}.sqlite3"
source = sqlite3.connect("/app/data/service.sqlite3")
try:
    source.execute("VACUUM INTO ?", (str(target),))
finally:
    source.close()
check = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
try:
    verdict = check.execute("pragma quick_check").fetchone()[0]
finally:
    check.close()
if verdict != "ok":
    target.unlink(missing_ok=True)
    print(f"backup {target.name} failed quick_check: {verdict}", file=sys.stderr)
    sys.exit(1)
size_mib = target.stat().st_size / 2**20
backups = sorted(directory.glob("service-*.sqlite3"), key=lambda p: p.stat().st_mtime)
cutoff = datetime.datetime.now(datetime.UTC).timestamp() - retention_days * 86400
removed = 0
for item in backups[:-keep_min] if keep_min else backups:
    if item.stat().st_mtime < cutoff:
        item.unlink()
        removed += 1
print(f"backup {target.name} ({size_mib:.1f} MiB, quick_check ok); removed {removed} older than {retention_days} days")
PY
