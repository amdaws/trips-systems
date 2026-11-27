"""Copies everything from a SQLite database file into this site's database (MySQL inside the Hub), then checks it.

    python manage.py migrate                                   # the target's tables first, at the same migrations
    python manage.py copy_from_sqlite /var/lib/trips/db.sqlite3

Every table both sides have is emptied on the target and filled with the source's rows exactly, ids included, so links
between rows, and anything that refers to an id from outside (a shared trip's secret link, a calendar feed), keep working.
Then every row of every model is read back through Django from both sides and compared field by field, and the row
counts of every table, Django's own included, must match. Any difference stops it with the table and the first row that
differs. It refuses a target that already holds the planner's data, unless --replace is given.

The source is only read. Stop the planner (web and jobs) first, so nothing changes in the source while it runs.
"""

import sqlite3

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections, transaction

BATCH = 500


class Command(BaseCommand):
    help = "Copy every row from a SQLite database file into this site's database, then compare both sides."

    def add_arguments(self, parser):
        parser.add_argument("source", help="the SQLite file to copy from (only read)")
        parser.add_argument("--replace", action="store_true", help="the target already has rows: empty it first")

    def handle(self, source, replace=False, **opts):
        if connection.vendor == "sqlite":
            raise CommandError("This site's database is SQLite already; point DJANGO_DB_ENGINE at the target first.")
        src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        src_tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
        dst_tables = set(connection.introspection.table_names())
        missing = sorted(src_tables - dst_tables)
        if missing:
            raise CommandError("The target has no table for: " + ", ".join(missing) + ". Run migrate on the target first.")
        self.check_migrations(src)

        q = connection.ops.quote_name
        tables = sorted(src_tables)
        if not replace:
            with connection.cursor() as c:
                for t in tables:
                    if t == "django_migrations" or t.startswith(("django_content_type", "auth_permission")):
                        continue                               # migrate fills these by itself; they are replaced below
                    c.execute(f"SELECT COUNT(*) FROM {q(t)}")
                    if c.fetchone()[0]:
                        raise CommandError(f"The target already has rows in {t}. Give --replace to empty it and copy again.")

        self.stdout.write(f"Copying {len(tables)} tables from {source} ...")
        with transaction.atomic(), connection.cursor() as c:
            c.execute("SET FOREIGN_KEY_CHECKS = 0")
            try:
                for t in tables:
                    src_cols = [r[1] for r in src.execute(f'PRAGMA table_info("{t}")')]
                    dst_cols = [col.name for col in connection.introspection.get_table_description(c, t)]
                    extra = [x for x in src_cols if x not in dst_cols]
                    if extra:
                        raise CommandError(f"{t}: the target has no column {', '.join(extra)}. Are both at the same migrations?")
                    c.execute(f"DELETE FROM {q(t)}")
                    cols = ", ".join(q(x) for x in src_cols)
                    marks = ", ".join(["%s"] * len(src_cols))
                    rows = src.execute(f'SELECT {", ".join(chr(34) + x + chr(34) for x in src_cols)} FROM "{t}"')
                    n = 0
                    while True:
                        batch = rows.fetchmany(BATCH)
                        if not batch:
                            break
                        try:
                            c.executemany(f"INSERT INTO {q(t)} ({cols}) VALUES ({marks})", batch)
                        except Exception as e:
                            raise CommandError(f"{t}: a row could not be copied ({e}).") from e
                        n += len(batch)
                    self.stdout.write(f"  {t}: {n}")
            finally:
                c.execute("SET FOREIGN_KEY_CHECKS = 1")

        self.compare(src, tables)
        self.stdout.write(self.style.SUCCESS("Copied and checked: every table has the same rows on both sides."))

    def check_migrations(self, src):
        """Both sides must be at exactly the same migrations, or the columns would not line up."""
        have = set(src.execute("SELECT app, name FROM django_migrations").fetchall())
        with connection.cursor() as c:
            c.execute("SELECT app, name FROM django_migrations")
            want = set(c.fetchall())
        if have != want:
            only_src, only_dst = sorted(have - want), sorted(want - have)
            raise CommandError(f"Migrations differ. Only in the source: {only_src[:5]}; only in the target: {only_dst[:5]}.")

    def compare(self, src, tables):
        q = connection.ops.quote_name
        with connection.cursor() as c:
            for t in tables:
                a = src.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                c.execute(f"SELECT COUNT(*) FROM {q(t)}")
                b = c.fetchone()[0]
                if a != b:
                    raise CommandError(f"{t}: {a} rows in the source, {b} in the target.")
        # Field by field, through Django on both sides, so values are compared as the site sees them (dates, JSON, money).
        connections.databases["sqlite_source"] = {
            **connections.databases["default"], "ENGINE": "django.db.backends.sqlite3", "NAME": src.execute("PRAGMA database_list").fetchone()[2],
            "OPTIONS": {}, "TEST": {}, "CONN_MAX_AGE": 0,
        }
        checked = 0
        try:
            for model in apps.get_models(include_auto_created=True):
                if model._meta.db_table not in tables or not model._meta.managed and not model._meta.auto_created:
                    continue
                names = [f.attname for f in model._meta.concrete_fields]
                pk = names.index(model._meta.pk.attname)
                # Keyed by primary key, not by order: MySQL may sort text keys differently from SQLite.
                left = {row[pk]: row for row in model._base_manager.using("sqlite_source").values_list(*names).iterator(chunk_size=2000)}
                seen = 0
                for y in model._base_manager.using("default").values_list(*names).iterator(chunk_size=2000):
                    x = left.get(y[pk])
                    if x != y:
                        diff = [f"{n}: {u!r} / {v!r}" for n, u, v in zip(names, x or [None] * len(names), y) if u != v]
                        raise CommandError(f"{model._meta.label} row {y[pk]!r} differs: " + "; ".join(diff[:3]))
                    seen += 1
                if seen != len(left):
                    raise CommandError(f"{model._meta.label}: {len(left)} rows in the source, {seen} in the target.")
                checked += seen
        finally:
            connections["sqlite_source"].close()
            del connections.databases["sqlite_source"]
        self.stdout.write(f"Compared {checked} rows field by field.")
