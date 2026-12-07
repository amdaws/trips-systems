"""The background jobs' two parts (5 Dec 2026): in the Hub the positions of flights in the air every 2 minutes, and the
rest with the budget its long jobs need. A 100-second budget never let a route be traced. Each morning's trip emails go with
the quick part (7 Dec 2026), so they go within minutes of the hour."""

import io
import re
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import TestCase, override_settings

from journeys.management.commands.run_jobs import Command

LONG = ["expire_flight_tracks", "trace_flights", "trace_routes", "refresh_walking", "refresh_driving", "refresh_transit",
        "refresh_china_stations", "find_metro", "refresh_rates", "refresh_weather"]


class PartsTests(TestCase):
    def run_part(self, part):
        folder = tempfile.TemporaryDirectory()   # where the locks are kept
        self.addCleanup(folder.cleanup)
        with override_settings(DATA_DIR=Path(folder.name)), mock.patch.multiple(Command, record_live_flights=mock.DEFAULT, send_trip_updates=mock.DEFAULT, **{name: mock.DEFAULT for name in LONG}) as calls:
            from django.core.management import call_command
            call_command("run_jobs", "--part", part, stdout=io.StringIO())
        return {name for name, called in calls.items() if called.called}

    def test_live_is_only_the_flights_in_the_air(self):
        self.assertEqual(self.run_part("live"), {"record_live_flights", "send_trip_updates"})

    def test_rest_is_everything_else(self):
        self.assertEqual(self.run_part("rest"), set(LONG))

    def test_all_is_both(self):
        self.assertEqual(self.run_part("all"), set(LONG) | {"record_live_flights", "send_trip_updates"})

    def test_the_hub_gives_the_long_jobs_room(self):
        script = (Path(settings.BASE_DIR) / "deploy" / "hub" / "jobs.sh").read_text()
        budgets = [int(n) for n in re.findall(r"--part rest --max-seconds (\d+)", script)]
        source = (Path(settings.BASE_DIR) / "journeys" / "management" / "commands" / "run_jobs.py").read_text()
        longest = max(int(n) for n in re.findall(r"deadline - (\d+)", source))
        self.assertEqual(len(budgets), 1)
        self.assertGreater(budgets[0], longest)   # a walking network waits for 900 seconds of room
        self.assertIn("--part live", script)


class DownloadFolderTests(TestCase):
    def test_timetable_downloads_go_to_the_data_folder(self):
        from journeys import transit

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        databases = {**settings.DATABASES, "default": {**settings.DATABASES["default"], "NAME": "planner"}}   # MySQL: a name, not a file
        with override_settings(DATA_DIR=Path(folder.name), DATABASES=databases):
            self.assertEqual(transit._scratch(), Path(folder.name) / "downloads")
        self.assertTrue((Path(folder.name) / "downloads").is_dir())
