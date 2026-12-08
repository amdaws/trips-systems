"""
Django settings for the Trip Planner (one of the Hub's apps; on its own without HUB_MODE).

Production values come from environment variables, loaded by systemd from
/etc/trips/trips.env (see deploy/trips.env.example). Run locally with
DJANGO_DEBUG=1 and the defaults below are enough.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is off.")
    SECRET_KEY = "dev-only-insecure-key"

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# Cloudflare Access (Zero Trust) in front of /manage/ and the admin; see core/cfaccess.py.
CF_ACCESS_TEAM_DOMAIN = os.environ.get("CF_ACCESS_TEAM_DOMAIN", "")  # e.g. yourteam.cloudflareaccess.com
CF_ACCESS_AUD = os.environ.get("CF_ACCESS_AUD", "")  # the application's "Application Audience (AUD) Tag"

# The admin lives at a non-default path to keep it out of reach of bots scanning /admin/.
ADMIN_URL = os.environ.get("DJANGO_ADMIN_PATH", "admin/")

# Inside the Hub (deploy/hub/README.md): the planner is one of the Hub's apps, at HUB_BASE (/apps/planner). The Hub signs
# people in; its gatekeeper tells the planner who each person is (core/hub.py). Every trip has the person who started it,
# and anyone they plan it with (co-organisers).
# Off (the default), the planner runs on its own server exactly as before.
HUB_MODE = env_bool("HUB_MODE")
HUB_BASE = os.environ.get("HUB_BASE", "/apps/planner").rstrip("/")
# Shared with the Hub's web server (Caddy), which adds it to every request it passes on. Without it, who-is-this headers
# are ignored, so nothing else on the network can claim to be someone.
HUB_PROXY_KEY = os.environ.get("HUB_PROXY_KEY", "")
if HUB_MODE and len(HUB_PROXY_KEY) < 32:
    raise ImproperlyConfigured("HUB_PROXY_KEY (32+ characters, the same as the Hub's HUB_PLANNER_PROXY_KEY) must be set in HUB_MODE.")
# The Hub's own service, on the Hub's network (never through its web server): the planner asks it who may plan a trip with
# whom (core/hub.people), sending HUB_PROXY_KEY.
HUB_API = os.environ.get("HUB_API", "http://api:8080").rstrip("/")

# Where people open the site, for the links in the planner's emails (journeys/updates.py): in the Hub, the Hub's own address
# (HUB_ORIGIN, as the Hub has it; deploy/docker-compose.planner.yml passes it on), e.g. https://example.com. Empty: the
# first trusted origin below.
SITE_ORIGIN = (os.environ.get("PLANNER_ORIGIN") or os.environ.get("HUB_ORIGIN") or "").strip().rstrip("/")
if not SITE_ORIGIN and CSRF_TRUSTED_ORIGINS:
    SITE_ORIGIN = CSRF_TRUSTED_ORIGINS[0].rstrip("/")
# The hour (site time) the daily summary of a trip's changes goes out to the people planning it.
TRIP_UPDATES_HOUR = int(os.environ.get("TRIP_UPDATES_HOUR", "7"))


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.forms",
    "axes",
    "core",
    "journeys",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # In the Hub: who the person is comes from the Hub, not from the planner's own login (does nothing otherwise).
    "core.hub.HubIdentityMiddleware",
    # Changes to a trip's plans are noted as made by whoever is signed in (journeys/changes.py).
    "journeys.changes.ActingAs",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "core.cfaccess.CloudflareAccessMiddleware",
    # Must stay last: blocks logins after repeated failures.
    "axes.middleware.AxesMiddleware",
]

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,   # cached when not DEBUG, as Django does by default
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.csp",
                "core.context_processors.site",
                "core.hub.context",
            ],
        },
    },
]

# Let form widgets use project templates (the place picker lives in templates/manage/widgets/).
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

WSGI_APPLICATION = "config.wsgi.application"


# Database
# SQLite by default: one file, DJANGO_DB_PATH. With DJANGO_DB_ENGINE=mysql it is a MySQL database instead; inside the Hub
# that is the planner's own database ("planner", its own user) on the Hub's MySQL server (deploy/hub/README.md).
# The folder beside the SQLite file holds the planner's other files either way (route data, the jobs lock): DATA_DIR.

DB_PATH = Path(os.environ.get("DJANGO_DB_PATH") or BASE_DIR / "db.sqlite3")
DATA_DIR = Path(os.environ.get("DJANGO_DATA_DIR") or DB_PATH.parent)

if os.environ.get("DJANGO_DB_ENGINE", "sqlite") == "mysql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": os.environ.get("DJANGO_DB_NAME", "planner"),
            "USER": os.environ.get("DJANGO_DB_USER", "planner_app"),
            "PASSWORD": os.environ.get("DJANGO_DB_PASSWORD", ""),
            "HOST": os.environ.get("DJANGO_DB_HOST", "127.0.0.1"),
            "PORT": os.environ.get("DJANGO_DB_PORT", "3306"),
            # Keep a connection open for a minute between requests (the database is across the network), checked first.
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": {
                "charset": "utf8mb4",
                # The connection is encrypted; DJANGO_DB_SSL=0 only for a test database on this machine.
                "ssl_mode": "REQUIRED" if env_bool("DJANGO_DB_SSL", True) else "DISABLED",
            },
            "TEST": {"CHARSET": "utf8mb4", "COLLATION": "utf8mb4_0900_ai_ci"},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DB_PATH,
            "OPTIONS": {
                # IMMEDIATE avoids "database is locked" errors when two requests write at once;
                # WAL lets pages keep reading while a write is in progress.
                "transaction_mode": "IMMEDIATE",
                "timeout": 5,
                "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
            },
        }
    }


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "manage:login"
LOGIN_REDIRECT_URL = "manage:dashboard"
LOGOUT_REDIRECT_URL = "core:home"

# Login protection (django-axes): lock a username + IP pair out for an hour after 5 failures.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
AXES_CLIENT_IP_CALLABLE = "core.net.client_ip"


# Internationalization

LANGUAGE_CODE = "en-au"
TIME_ZONE = "Australia/Brisbane"
USE_I18N = True
USE_TZ = True
FORMAT_MODULE_PATH = ["config.formats"]  # en-AU with a 24-hour clock (config/formats/en_AU)


# Static files (served directly by Caddy in production)

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = os.environ.get("DJANGO_STATIC_ROOT", BASE_DIR / "staticfiles")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # Hashed filenames in production so browsers and Cloudflare can cache them forever.
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Uploaded trip documents are private: stored outside the web root and only
# served through a login-protected view, never directly by Caddy.
MEDIA_ROOT = os.environ.get("DJANGO_MEDIA_ROOT", BASE_DIR / "media")
MEDIA_URL = "/media-not-served/"
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 25 * 1024 * 1024  # for inbound email; Caddy caps every other public path at 1 MB


# Security (production sits behind Cloudflare -> Caddy, which terminates TLS)

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# Caddy already redirects HTTP to HTTPS and sends the HSTS header.
SILENCED_SYSTEM_CHECKS = ["security.W004", "security.W008"]

# Content-Security-Policy: only this site's own scripts (plus the head's theme script, by nonce),
# map tiles from OpenStreetMap, OpenRailwayMap and OpenFreeMap, and nothing framing the site. Enforced when
# DJANGO_CSP_ENFORCE is set (live since 15 Nov 2026); otherwise report-only. Either way browsers
# report what it blocks (or would block) to /csp-report/, logged as warnings.
# Google Tag Manager and Analytics (the Hub's /kit/analytics.js, on every page in the Hub; Aaron, 5 Dec 2026).
ANALYTICS = {
    "script": ["https://*.googletagmanager.com"],
    "img": ["https://*.google-analytics.com", "https://*.googletagmanager.com"],
    "connect": ["https://*.google-analytics.com", "https://*.analytics.google.com", "https://*.googletagmanager.com"],
}
CONTENT_SECURITY_POLICY = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE, *ANALYTICS["script"]],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    "img-src": [CSP.SELF, "data:", "blob:", "https://tile.openstreetmap.org", "https://*.tiles.openrailwaymap.org", "https://tiles.openfreemap.org", *ANALYTICS["img"]],
    # The Minimal map style (js/map-style.js): OpenStreetMap data as vector tiles from OpenFreeMap, drawn by MapLibre
    # in a worker it starts from a blob, as the Hub's own map apps do.
    "connect-src": [CSP.SELF, "https://tiles.openfreemap.org", *ANALYTICS["connect"]],
    "worker-src": [CSP.SELF, "blob:"],
    "child-src": [CSP.SELF, "blob:"],
    # Saved videos (Inspiration, journeys/videos.py) play in their platform's own player, in a frame, once someone presses
    # play. Facebook sends a phone on to m.facebook.com.
    "frame-src": [CSP.SELF, "https://www.tiktok.com", "https://www.instagram.com", "https://www.facebook.com",
                  "https://m.facebook.com", "https://www.youtube-nocookie.com"],
    "font-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.SELF],
    "report-uri": ["/csp-report/"],
}
# Pages may be framed by this site only: the Hub shows apps in a frame on its own front page, and the itinerary
# opens its add and edit forms inside its day panel (as the CSP's frame-ancestors says too).
X_FRAME_OPTIONS = "SAMEORIGIN"
if HUB_MODE:
    # One of the Hub's apps, at HUB_BASE. Gunicorn is given SCRIPT_NAME (deploy/hub), so requests arrive with the base
    # removed from their path; FORCE_SCRIPT_NAME makes addresses built without a request (calendars, emails) include it.
    FORCE_SCRIPT_NAME = HUB_BASE
    STATIC_URL = HUB_BASE + "/static/"
    # Its own cookie names and paths, so they never mix with the Hub's.
    SESSION_COOKIE_NAME, SESSION_COOKIE_PATH = "planner_sid", HUB_BASE + "/"
    CSRF_COOKIE_NAME, CSRF_COOKIE_PATH = "planner_csrf", HUB_BASE + "/"
    # The Hub's sign-in page (it sends people back via ?next=); the planner's own login form is not used.
    LOGIN_URL = "/auth/"
    CONTENT_SECURITY_POLICY["report-uri"] = [HUB_BASE + "/csp-report/"]
    # Secure cookies need HTTPS. Set DJANGO_SECURE_COOKIES=1 once the Hub has its domain and certificate.
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = env_bool("DJANGO_SECURE_COOKIES")

SECURE_CSP = CONTENT_SECURITY_POLICY if env_bool("DJANGO_CSP_ENFORCE") else {}
SECURE_CSP_REPORT_ONLY = {} if env_bool("DJANGO_CSP_ENFORCE") else CONTENT_SECURITY_POLICY


# Logging: everything WARNING and above goes to stdout, which systemd keeps in the journal.

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}

# Live flight schedules for transport auto-fill (AeroDataBox via RapidAPI, free Basic plan); off when empty.
AERODATABOX_RAPIDAPI_KEY = os.environ.get("AERODATABOX_RAPIDAPI_KEY", "")

# Sydney's train, metro, light rail and ferry timetables (Transport for NSW Open Data, free key);
# Sydney's routes are left out while it's empty. Brisbane's and Melbourne's need no key.
TFNSW_API_KEY = os.environ.get("TFNSW_API_KEY", "")

# Melbourne's live train and tram times (Transport Victoria open data, free key); timetabled times while empty.
TRANSPORT_VIC_API_KEY = os.environ.get("TRANSPORT_VIC_API_KEY", "")

# Each city's full timetable for the public journey planner (journeys/timetable.py), beside the database.
TRANSIT_DIR = Path(os.environ.get("DJANGO_TRANSIT_DIR") or DATA_DIR / "transit")

# Real flight routes from adsb.lol's free open archive (journeys/adsb_archive.py); set to 0 to draw arcs.
ADSBLOL_TRACKS = env_bool("ADSBLOL_TRACKS", True)

# Real flight routes (Flightradar24 API, Explorer plan) instead of adsb.lol; off when empty.
FLIGHTRADAR24_API_TOKEN = os.environ.get("FLIGHTRADAR24_API_TOKEN", "")

# Forwarded booking emails (see journeys/inbound.py). The token is the secret part of the receiving
# address; the Mailgun key (if used) verifies each delivery; allowed senders limit who can forward.
INBOUND_EMAIL_TOKEN = os.environ.get("INBOUND_EMAIL_TOKEN", "")
MAILGUN_WEBHOOK_SIGNING_KEY = os.environ.get("MAILGUN_WEBHOOK_SIGNING_KEY", "")
INBOUND_ALLOWED_SENDERS = [s.lower() for s in env_list("INBOUND_ALLOWED_SENDERS")]
# Each trip's own address for booking emails: <its email name>@TRIP_EMAIL_DOMAIN (Trip.email_name). Whatever receives
# mail for the domain (on the Hub: its mail service, deploy/mail/) hands each email to inbound.py with the address it
# was sent to. Empty: trips have no addresses of their own.
TRIP_EMAIL_DOMAIN = os.environ.get("TRIP_EMAIL_DOMAIN", "").strip().lower()

# Claude reads booking pages, pasted page text and confirmations for the planner (journeys/claude_read.py).
# Off without a key: the planner's own pattern-matching readers are used instead.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.environ.get("TRIPS_CLAUDE_MODEL", "") or "claude-haiku-5-5"

SITE_NAME = "Trip Planner"
SITE_TAGLINE = "Plan the trips ahead: transport, stays, days and budget."
# Where the Legals page tells people to write about privacy, the terms or a trip page. Empty: it says to ask the person
# who shared the page, or the site's administrator.
CONTACT_EMAIL = os.environ.get("TRIPS_CONTACT_EMAIL", "").strip()

# Written by deploy.sh with the deploy time (UTC); the change log shows it in AEST.
DEPLOYED_AT_FILE = os.environ.get("DJANGO_DEPLOYED_AT_FILE", BASE_DIR / "DEPLOYED_AT")
