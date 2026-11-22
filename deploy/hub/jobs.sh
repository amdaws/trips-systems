#!/bin/sh
# Background jobs inside the Hub (as trips-jobs.timer does on its own server): every 2 minutes.
while true; do
  python manage.py run_jobs --max-seconds 100 || echo "run_jobs failed; trying again in 2 minutes" >&2
  sleep 120
done
