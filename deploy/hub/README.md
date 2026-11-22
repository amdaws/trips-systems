# The planner inside the Hub

Written 22 Nov 2026. The Hub (Aaron's family site: sign-in, the app sphere, Travelog and other apps) runs the planner as
one of its apps, **Trip Planner**, at `/apps/planner/`. Every Hub person given the app plans their own trips. On its own
server (trips.aarondaws.com.au) nothing changes: Hub mode is off unless `HUB_MODE=1`.

## How it fits

```
browser -> Hub's Caddy -> /apps/planner/*:
             1. removes any X-Hub-* headers the browser sent
             2. asks the Hub's gatekeeper (/api/gate): may this visitor have this page? who are they?
                - its own pages (/manage/, the admin): signed in to the Hub and given the planner
                - public pages (published trips, /s/ secret links, calendar feeds, /journey/, inbound email, static files):
                  anyone; a signed-in person who has the planner is still named, so the owner sees their extras
             3. copies the answer into X-Hub-User / X-Hub-Role / X-Hub-Email / X-Hub-Name, adds X-Hub-Proxy-Key
             4. static files from the planner_static volume; everything else to gunicorn (:8001)
```

`core/hub.py` turns those headers into a planner account `hub-<id>` (Hub admins are planner admins) and ignores them
without the right `HUB_PROXY_KEY`. The planner's own login page and session are not used in Hub mode.

## Owners

Every `Trip` and `BookingImport` has an `owner` (migration 0031). `Trip.objects.owned_by(user)` and
`trip.is_planned_by(user)` are the one rule everything uses:

| | Plans (private pages) | Sees private details on public pages |
|---|---|---|
| Hub mode | only their own trips (admins too) | the trip's owner, or the secret link |
| Own server | staff: their own trips and trips with no owner (everything made before owners existed) | the same, or the secret link |

The bookings inbox is per person; a forwarded email (Hub mode) goes to the Hub person with the sender's address.

## Settings (Hub mode), in the Hub's `deploy/planner.env`

| Setting | Value |
|---|---|
| `HUB_MODE` | `1` |
| `HUB_BASE`, `SCRIPT_NAME` | `/apps/planner` (gunicorn strips `SCRIPT_NAME` from paths; Django adds it to links) |
| `HUB_PROXY_KEY` | 32+ random characters, the same as `HUB_PLANNER_PROXY_KEY` in the Hub's `deploy/.env` |
| `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_ADMIN_PATH`, `DJANGO_CSP_ENFORCE` | as on its own server, for the Hub's address |
| `DJANGO_SECURE_COOKIES` | `1` once the Hub has HTTPS (leave out on plain HTTP) |
| Others (`ANTHROPIC_API_KEY`, `TFNSW_API_KEY`, `TRANSPORT_VIC_API_KEY`, ...) | as `deploy/trips.env.example` |

The container (`deploy/hub/Dockerfile`) keeps the database, uploads and route data in `/var/lib/trips` (a volume) and
runs `start.sh` (migrate, collectstatic, gunicorn) or `jobs.sh` (run_jobs every 2 minutes).

## Bringing a database from its own server

1. Copy `db.sqlite3` (and `media/` for uploaded documents) into the `planner_data` volume as `/var/lib/trips/`.
2. Start the planner: migration 0031 adds the owner columns, empty.
3. `python manage.py claim_trips --hub-user <id>` gives every trip and import without an owner to that Hub person.

## Tests

`DJANGO_DEBUG=1 python manage.py test`: 441 (427 before Hub mode, unchanged; `journeys/tests/test_hub.py` covers Hub
mode). In the container, run them as root (`--user 0`): during tests the jobs lock is written to the current folder.
