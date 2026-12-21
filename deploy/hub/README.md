# The planner inside the Hub

Written 22 Nov 2026. The Hub (Aaron's family site: sign-in, the app sphere, Travelog and other apps) runs the planner as
one of its apps, **Trip Planner**, at `/apps/planner/`. Every Hub person given the app plans their own trips, alone or with others. On its own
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

## Owners and co-organisers

Every `Trip` and `BookingImport` has an `owner` (migration 0031): for a trip, whoever started it. Since 28 Nov 2026 a trip
can also have **co-organisers** (`CoOrganiser`, migration 0033), people who plan it with them, e.g. Jack and Aaron planning one
trip together. `Trip.objects.owned_by(user)` and `trip.is_planned_by(user)` are the one rule everything uses, and both count
co-organisers:

| | Plans (private pages) | Sees private details on public pages |
|---|---|---|
| Hub mode | the trips they started or co-organise (admins too: no one else's) | the people planning the trip, or the secret link |
| Own server | staff: those, and trips with no owner (everything made before owners existed) | the same, or the secret link |

### Planning a trip together

Picked the way Travelog picks "Travelled with" (the Hub's `docs/TRAVEL-PROFILE.md`): the trip form's **Planning with**
lists everyone else the Hub lets open the planner, by name only, never their email address.

- The planner asks the Hub's service directly on the Hub's own network (`HUB_API`, `GET /api/internal/planner/people`, with
  `HUB_PROXY_KEY`; `core/hub.people`). Caddy never passes `/api/internal/` on from outside. Every pick is checked against
  that list on the server; someone not on it cannot be added.
- Someone picked who has never opened the planner gets a planner account `hub-<id>` with their name only. Their email
  address and role arrive the first time they open it.
- **Everyone planning a trip** sees and changes all of it: days, transport, stays, budget, checklist, documents, sharing,
  and the bookings attached to it. The trip is on each person's dashboard ("With Ben").
- **Anyone planning it can add people.** **Only whoever started it can take someone off** (`Trip.set_co_organisers`), and
  **only they can delete it**.
- **Anyone can stop planning it** ("Stop planning this trip", `Trip.leave`); the others keep it. If whoever started it
  leaves, the person who joined next takes their place. The last person planning a trip cannot leave it to nobody; they
  delete it instead.
- If the Hub cannot be asked (`core.hub.people` returns None), the form says so: nobody new can be added just then, and
  nobody already planning the trip is lost.
- At most 21 people per trip (the starter and 20 others), as in Travelog.

The bookings inbox is per person; a forwarded email (Hub mode) goes to the Hub person with the sender's address, and can be
matched to any trip they plan.

## Settings (Hub mode), in the Hub's `deploy/planner.env`

| Setting | Value |
|---|---|
| `HUB_MODE` | `1` |
| `HUB_BASE`, `SCRIPT_NAME` | `/apps/planner` (gunicorn strips `SCRIPT_NAME` from paths; Django adds it to links) |
| `HUB_PROXY_KEY` | 32+ random characters, the same as `HUB_PLANNER_PROXY_KEY` in the Hub's `deploy/.env` |
| `HUB_API` | the Hub's service on its own network, for "Planning with" (default `http://api:8080`, the Hub's compose service) |
| `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_ADMIN_PATH`, `DJANGO_CSP_ENFORCE` | as on its own server, for the Hub's address |
| `DJANGO_SECURE_COOKIES` | `1` once the Hub has HTTPS (leave out on plain HTTP) |
| Others (`ANTHROPIC_API_KEY`, `TFNSW_API_KEY`, `TRANSPORT_VIC_API_KEY`, ...) | as `deploy/trips.env.example` |
| `DJANGO_DB_ENGINE=mysql`, `DJANGO_DB_HOST`, `DJANGO_DB_PORT`, `DJANGO_DB_NAME`, `DJANGO_DB_USER`, `DJANGO_DB_PASSWORD` | the planner's own database on the Hub's MySQL server (below); left out, the database is the SQLite file `DJANGO_DB_PATH` |
| `TRIP_EMAIL_DOMAIN`, `INBOUND_EMAIL_TOKEN` | each trip's own address for booking emails (below); the Hub's `./hub.sh mail DOMAIN` writes both |

The container (`deploy/hub/Dockerfile`) keeps uploads and route data in `/var/lib/trips` (a volume) and runs `start.sh`
(migrate, collectstatic, gunicorn) or `jobs.sh` (run_jobs in two loops: the live flights every 2 minutes, the rest with up
to 1500 seconds a run, as its long jobs need; until 5 Dec 2026 a single 100-second run every 2 minutes never left room for
tracing routes, metro stations or networks).

## Booking emails: an address for each trip

Since 29 Nov 2026 a trip can have its own address for booking confirmations, `<name>@TRIP_EMAIL_DOMAIN` (say
`china@trip-planner.127.technology`), chosen in its Settings ("Booking email address", `Trip.email_name`: 1 to 40 letters,
numbers and hyphens, one trip each, never a name like postmaster). What the people planning the trip forward there waits in
the bookings inbox under that trip, for review as any import; `name+anything@` reaches the same trip.

- The Hub's mail service (the Hub's `mail/receiver.py`, `deploy/docker-compose.mail.yml`) takes email on the server's port
  25 for that domain only, and hands each one to `inbound.py` on the Hub's own network, with the address it was sent to
  (`X-Envelope-To`) and whether SPF or a DKIM signature confirms its sender (`X-Hub-Mail-Verified`). Before an email is
  sent it asks `GET inbound/email/<token>/?to=<address>` whether a trip has the address, so a mistyped one bounces.
- Only someone planning the trip (`Trip.planners()`), from the email address the Hub has for them, can send to its address.
  Anything else is turned away with a reason the sender's mail service puts in its bounce (`Accept: application/json`):
  no such trip, not someone planning it, or the sender could not be confirmed.
- The planner's one receiving address (`inbound/email/<token>/`, for Mailgun or a Cloudflare Worker) still works as before.
  In Hub mode the bookings inbox no longer shows it: the mail service is set up on the server.

## Booking emails read from someone's mailbox (n8n)

Instead of forwarding, a workflow can read a person's own mailbox and pass booking emails on. The Hub's n8n has one,
*Trip Planner: booking emails from travel sites* (5 Dec 2026): every 10 minutes it takes new Outlook emails from travel
sites (Trip.com, Booking.com, Klook, Agoda, Airbnb, Expedia, airlines, 12Go and others) whose subject looks like a
booking, a change or a cancellation and not an advert, downloads each whole email from Microsoft Graph (attachments
included) and posts it to `inbound/email/` (no token in the address) on the Hub's own network:

- the raw email as the body, whatever its Content-Type;
- `Authorization: Bearer <INBOUND_EMAIL_TOKEN>`, kept in n8n as a credential ("Trip Planner inbox"), not in the workflow;
- `X-Inbound-Owner`: the Hub email address of the person whose mailbox it is; it goes into their Bookings inbox,
  matched to one of their trips, with its real sender (booking.com) kept;
- `Host: cosmox.com.au` (the planner accepts only its own site name; it was app.127.technology until 21 Dec 2026).

The answer is JSON: `ok`, `duplicate` (that inbox already has this email: re-runs add nothing), `empty`, or `ignored`
(nobody here signs in with that address). A wrong or missing token is a 404. Nothing is added to a trip until its owner
confirms it in the Bookings inbox, which is also the safeguard against a forged "booking" email that passes the filter.

## The database: MySQL on the Hub's server

Since 28 Nov 2026 the planner's database inside the Hub is MySQL: its own database, `planner`, on the Hub's MySQL
HeatWave server, with its own user (`planner_app`) that may only touch it, over an encrypted connection. The Hub's own
user cannot reach it either. The Hub's `ops/setup-planner-db.sh` made both (it asks for the MySQL admin password) and
wrote the settings to `~/hub-secrets/planner-db.env`, which go in `planner.env`. The Hub's nightly backup dumps it
(`planner.sql.gz`) beside the Hub's own database.

Moving from SQLite (done once; the same steps move it again if ever needed):

1. Stop the planner (web and jobs) so nothing changes, and keep a copy of `db.sqlite3`.
2. Bring the SQLite file up to the same migrations as the code (`migrate` with the SQLite settings).
3. With the MySQL settings: `python manage.py migrate`, then `python manage.py copy_from_sqlite /var/lib/trips/db.sqlite3`.
   It copies every table with its ids, then reads every row back through Django from both sides and compares them
   field by field; any difference stops it.
4. Add the MySQL settings to `planner.env` and start the planner. To go back: remove them; the SQLite file is unchanged.

Differences from SQLite to keep in mind: text compares without regard to capitals or accents (the database's collation,
`utf8mb4_0900_ai_ci`), as `iexact` and `icontains` expect; and MySQL has no conditional unique constraints, so
`unique_place_per_source` is an index on `NULLIF(source_id, '')` (`journeys/tests/test_database.py`).

## Bringing a database from its own server

1. Copy `db.sqlite3` (and `media/` for uploaded documents) into the `planner_data` volume as `/var/lib/trips/`.
2. Start the planner: migration 0031 adds the owner columns, empty.
3. `python manage.py claim_trips --hub-user <id>` gives every trip and import without an owner to that Hub person.

## Tests

`DJANGO_DEBUG=1 python manage.py test`: 457 (427 before Hub mode, unchanged; `journeys/tests/test_hub.py` covers Hub
mode, `journeys/tests/test_co_organisers.py` planning a trip together). They pass on SQLite and on MySQL 8.4: for MySQL, add the `DJANGO_DB_*` settings of a scratch server where the user
may create the test database. In the container, run them as root (`--user 0`): during tests the jobs lock is written to the current folder.
