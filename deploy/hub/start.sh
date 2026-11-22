#!/bin/sh
# Web process inside the Hub: bring the database up to date, publish static files for Caddy, then serve.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput --clear >/dev/null
exec gunicorn config.wsgi:application --bind 0.0.0.0:8001 --workers 2 --threads 2 --timeout 30 \
  --max-requests 1000 --max-requests-jitter 100 --forwarded-allow-ips '*' --no-control-socket
