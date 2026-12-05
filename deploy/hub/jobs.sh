#!/bin/sh
# Background jobs inside the Hub (as trips-jobs.timer does on its own server), in two loops (5 Dec 2026):
# - every 2 minutes, the positions of flights in the air (quick: run_jobs --part live);
# - the rest (tracing routes, metro stations, directions, networks, timetables, rates, weather), with the 1500 seconds the
#   long jobs need to start (a route waits for 400 seconds of room, a walking network for 900), 2 minutes after each run.
# Each part has its own lock, so neither waits for the other.
while true; do
  python manage.py run_jobs --part live --max-seconds 100 || echo "run_jobs (live flights) failed; trying again in 2 minutes" >&2
  sleep 120
done &
while true; do
  python manage.py run_jobs --part rest --max-seconds 1500 || echo "run_jobs failed; trying again in 2 minutes" >&2
  sleep 120
done
