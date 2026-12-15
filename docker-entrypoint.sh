#!/bin/sh
# gunicorn (default): run the web app. RUN_MIGRATIONS=true migrates first.
# migrate: apply migrations and exit (for an init container or job).
# Anything else runs as given, e.g. `manage.py createsuperuser`.
set -e

case "$1" in
  gunicorn)
    shift
    if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
      python manage.py migrate --noinput
    fi
    exec gunicorn circus.wsgi:application \
      --bind "0.0.0.0:${PORT:-8000}" \
      --workers "${GUNICORN_WORKERS:-3}" \
      --timeout "${GUNICORN_TIMEOUT:-60}" \
      --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-*}" \
      --access-logfile - \
      --no-control-socket \
      "$@"
    ;;
  migrate)
    exec python manage.py migrate --noinput
    ;;
  manage.py)
    shift
    exec python manage.py "$@"
    ;;
  *)
    exec "$@"
    ;;
esac
