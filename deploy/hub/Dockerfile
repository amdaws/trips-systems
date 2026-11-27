# The trip planner as a container inside the Hub (deploy/hub/README.md). Builds for the Oracle Arm VM (linux/arm64) and PCs alike.
#   web:  gunicorn on :8001 (deploy/hub/start.sh), reached only through the Hub's Caddy at /apps/planner/
#   jobs: the same image running deploy/hub/jobs.sh (route tracing, exchange rates, weather; every 2 minutes)
# The MySQL driver (mysqlclient) is compiled here, so the compiler stays out of the running image.
FROM python:3.12-slim-bookworm AS wheels
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends gcc pkg-config default-libmysqlclient-dev && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip wheel --wheel-dir /wheels -r requirements.txt

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# The database, uploads and the jobs lock live on the data volume, as /var/lib/trips did on its own server.
ENV DJANGO_DB_PATH=/var/lib/trips/db.sqlite3 DJANGO_MEDIA_ROOT=/var/lib/trips/media DJANGO_STATIC_ROOT=/srv/static
# libexpat1: the OpenStreetMap library (osmium) needs it; the slim image leaves it out. libmariadb3: the MySQL driver's
# client library (the database is the planner's own on the Hub's MySQL server when DJANGO_DB_ENGINE=mysql).
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 libmariadb3 && rm -rf /var/lib/apt/lists/*
RUN groupadd -g 10001 trips && useradd -u 10001 -g trips -d /app -s /usr/sbin/nologin trips
WORKDIR /app
COPY requirements.txt .
COPY --from=wheels /wheels /wheels
RUN pip install --no-index --find-links /wheels -r requirements.txt && rm -rf /wheels
COPY . .
RUN mkdir -p /var/lib/trips /srv/static && chown trips:trips /var/lib/trips /srv/static
USER trips
EXPOSE 8001
CMD ["sh", "deploy/hub/start.sh"]
