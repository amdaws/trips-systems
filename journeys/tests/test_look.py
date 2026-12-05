"""The planner's one look (the New look of 29 Nov 2026; the Original look was removed on 5 Dec 2026, Aaron): dark and red,
or light, after the Hub (css/n.css). Every page comes in it, keeping what it does: the same forms, links, buttons and
script hooks. How it looks and that every feature works is checked in a browser; these check every page and its pieces."""

import re
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse

from journeys.models import ChecklistItem, Trip

from .factories import sample_trip
from .test_hub import KEY, hub


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY)
class LooksTests(TestCase):
    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.trip, _ = sample_trip()
        self.trip.owner = get_user_model().objects.create(username="hub-1", email="ann@example.test")
        self.trip.save()
        ChecklistItem.objects.create(trip=self.trip, text="Book the train")
        t = self.trip.pk
        self.day = self.trip.days.order_by("date").first().date.isoformat()
        leg, stay, item = self.trip.legs.first(), self.trip.stays.first(), self.trip.days.order_by("date").first().items.first()
        self.planner_pages = [reverse("manage:dashboard"), reverse("manage:trip_create"), reverse("manage:imports"), reverse("manage:capture")] + [
            reverse(f"manage:{name}", args=[t]) for name in ("trip", "calendar", "trip_settings", "activities", "item_create", "legs", "leg_create", "stays", "stay_create",
                                                              "budget", "budget_create", "checklist", "taxi_cards", "check", "guides", "documents")
        ] + [reverse("manage:day", args=[t, self.day]), reverse("manage:leg_edit", args=[t, leg.pk]), reverse("manage:stay_edit", args=[t, stay.pk]),
             reverse("manage:item_edit", args=[t, item.pk])]
        self.public_pages = [reverse("core:home"), reverse("core:journey"), reverse("core:legals"), reverse("core:changelog"),
                             reverse("journeys:trip", args=[self.trip.slug]), reverse("journeys:stays", args=[self.trip.slug]),
                             reverse("journeys:activities", args=[self.trip.slug]), reverse("journeys:dates", args=[self.trip.slug])]

    def get(self, url, signed_in=True):
        return self.client.get(url, headers=hub(1) if signed_in else {})

    def test_every_page_comes_in_the_one_look(self):
        for url in self.planner_pages + self.public_pages:
            with self.subTest(url=url):
                response = self.get(url)
                self.assertEqual(response.status_code, 200)
                page = response.content.decode()
                self.assertIn('data-look="new"', page)
                self.assertRegex(page, r'href="[^"]*css/n\.css"')
                for gone in ("css/site.css", "look-switch", "data-look-choice", "planner_look", "planner:look", "data-look-path"):
                    self.assertNotIn(gone, page, "the Original look and its switch are gone (5 Dec 2026)")
                self.assertRegex(page, r'src="[^"]*js/look\.js"')

    def test_a_visitor_gets_it_too(self):
        for url in self.public_pages:
            with self.subTest(url):
                response = self.get(url, signed_in=False)
                self.assertEqual(response.status_code, 200)
                self.assertIn('data-look="new"', response.content.decode())

    def test_a_look_cookie_left_from_before_changes_nothing(self):
        self.client.cookies["planner_look"] = "original"
        self.assertIn('data-look="new"', self.get(reverse("manage:dashboard")).content.decode())

    def test_every_section_of_a_trip_is_along_the_top(self):
        names = ["Itinerary", "Calendar", "Activities", "Transport", "Stays", "Guides", "Budget", "Checklist", "Check", "Documents", "Settings"]
        for url in [u for u in self.planner_pages if f"/trips/{self.trip.pk}/" in u]:
            with self.subTest(url):
                page = self.get(url).content.decode()
                bar = re.search(r'<nav class="n-tripbar".*?</nav>', page, re.S).group(0)
                self.assertEqual(re.findall(r'</i>(\w+)</a>', bar), names)
                self.assertLessEqual(len(re.findall(r'aria-current="page"', bar)), 1)

    def test_the_pages_keep_what_they_do(self):
        """The hooks the page scripts and forms use are all there."""
        t = self.trip.pk
        leg = self.trip.legs.first()
        expect = {
            reverse("journeys:trip", args=[self.trip.slug]): ["data-trip-page", 'id="trip-map"', 'data-filter="flight"', 'data-scope="day"', 'id="journey-panel"',
                                                             "data-journey=", "data-journey-detail=", "data-toggle-day", "data-day-count", "data-share", "data-animate-leg="],
            reverse("journeys:stays", args=[self.trip.slug]): ['id="trip-map"', "data-map-focus=", "stay-card"],
            reverse("journeys:activities", args=[self.trip.slug]): ['id="trip-map"', "activity-day"],
            reverse("manage:trip", args=[t]): ['id="trip-map"', "data-show-day=", 'class="day ', "data-day=", "data-open-day=", 'id="day-panel"', "data-add-toggle", "data-panel-form",
                                                "data-panel-iframe", reverse("manage:item_create", args=[t]) + "?panel=1", reverse("manage:leg_create", args=[t]) + "?panel=1",
                                                reverse("manage:stay_create", args=[t]) + "?panel=1", reverse("manage:panel_done", args=[t])[1:].replace("/", "%2F")],
            reverse("manage:legs", args=[t]): ["?show=to-book", reverse("manage:leg_edit", args=[t, leg.pk]), reverse("manage:leg_toggle", args=[t, leg.pk]), "/retrace/"],
            reverse("manage:stays", args=[t]): ["data-bulk-bar", "data-bulk-all", "data-bulk-item", 'value="visible"', 'value="delete"', "data-bulk-clear", "/toggle/",
                                                reverse("manage:taxi_cards", args=[t]), reverse("manage:stays_bulk", args=[t])],
            reverse("manage:budget", args=[t]): ["data-bulk-bar", 'name="paid_by"', 'value="paid_by"', reverse("manage:refresh_rates", args=[t]), reverse("manage:budget_create", args=[t]),
                                                 reverse("manage:budget_bulk", args=[t])],
            reverse("manage:checklist", args=[t]): ["/toggle/", reverse("manage:checklist_ticket_reminders", args=[t]), 'name="text"', "Book the train", "csrfmiddlewaretoken"],
            reverse("manage:activities", args=[t]): ["data-bulk-group", 'value="move"', 'value="people"', 'name="items"', reverse("manage:activities_bulk", args=[t]),
                                                     reverse("manage:day", args=[t, self.day])],
            reverse("core:journey"): ["data-journey", 'id="journey-map"', "data-china-form", "data-tab-panel=\"city\""],   # its city form waits for the timetables
            reverse("manage:imports"): ["data-drop-import", "data-dropzone", "data-drop-status", "data-drop-overlay", 'type="file"', 'name="file"', 'enctype="multipart/form-data"'],   # drag files in
        }
        for url, hooks in expect.items():
            page = self.get(url).content.decode()
            for hook in hooks:
                with self.subTest(url=url, hook=hook):
                    self.assertIn(hook, page)

    def test_light_and_dark(self):
        """Aaron, 29 Nov 2026: light or dark after the Hub's one choice (System, Light or Dark, kept with the person's
        account), which the top bar can set too. It is settled before the page draws."""
        page = self.get(reverse("manage:dashboard")).content.decode()
        switch = re.search(r'<div class="n-theme" role="group" aria-label="Light or dark" hidden>.*?</div>', page, re.S)
        self.assertIsNotNone(switch, "System, Light and Dark in the top bar")
        self.assertEqual(re.findall(r'data-scheme-choice="(\w+)"', switch.group(0)), ["auto", "light", "dark"])
        head = page[:page.index("</head>")]
        self.assertIn('setAttribute("data-scheme"', head, "light or dark is settled before the page draws")
        self.assertLess(head.index('src="/kit/hub-kit.js"'), head.index('setAttribute("data-scheme"'), "after the kit has put the Hub's choice on the page")
        self.assertIn('data-keys="planner:map"', head, "the kit keeps the map style with the account")
        self.assertNotIn('localStorage.getItem("theme")', head, "in the Hub, its kit keeps the choice")
        css = open(finders.find("css/n.css"), encoding="utf-8").read()
        self.assertIn(':root[data-scheme="light"]', css)
        theme = open(finders.find("js/theme.js"), encoding="utf-8").read()
        self.assertIn("kit.setTheme(theme)", theme, "in the Hub the switch sets the Hub's own choice")
        self.assertIn("THEMES.paper", open(finders.find("js/map-style.js"), encoding="utf-8").read(), "the Minimal map has a light style")

    @override_settings(HUB_MODE=False)
    def test_outside_the_hub_light_or_dark_is_kept_in_the_browser(self):
        page = self.get(reverse("core:home"), signed_in=False).content.decode()
        head = page[:page.index("</head>")]
        self.assertNotIn("/kit/hub-kit.js", head)
        self.assertLess(head.index('localStorage.getItem("theme")'), head.index('setAttribute("data-scheme"'), "the browser's choice first, then what it comes to")
        self.assertIn('data-scheme-choice="light"', page)

    def test_its_files_are_there_and_the_originals_gone(self):
        css = open(finders.find("css/n.css"), encoding="utf-8").read()
        self.assertIsNotNone(finders.find("js/look.js"))
        self.assertIsNone(finders.find("css/site.css"), "the Original look's styles are gone")
        self.assertNotIn("look-switch", css)
        self.assertIn("Lexend Giga", css, "the Hub's typefaces")
        self.assertIn("B612 Mono", css)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn('[data-motion="off"]', css, "the Hub's Animations Off stops it")
        page = self.get(reverse("manage:dashboard")).content.decode()
        self.assertIn('href="/kit/fonts/lexend.css"', page, "in the Hub, its own font files")


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY)
class MapStyleTests(TestCase):
    """Every map can be Standard (OpenStreetMap's tiles) or Minimal (the same data from OpenFreeMap, drawn by MapLibre):
    Aaron, 29 Nov 2026. js/map-style.js draws the switch; how it looks and switches is checked in a browser."""

    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        ann = get_user_model().objects.create(username="hub-1", email="ann@example.test")
        self.trip = Trip.objects.create(title="China 2027", slug="china-2027", start_date=date(2027, 5, 1), end_date=date(2027, 5, 9),
                                        owner=ann, visibility=Trip.Visibility.PUBLIC)

    def test_every_map_page_has_the_map_style_switch(self):
        pages = (("a public trip page", reverse("journeys:trip", args=[self.trip.slug]), {}),
                 ("a trip in the planner", reverse("manage:trip", args=[self.trip.pk]), hub(1)),
                 ("the journey planner", reverse("core:journey"), {}))
        for name, url, headers in pages:
            with self.subTest(name):
                page = self.client.get(url, headers=headers).content.decode()
                script = re.search(r'<script src="[^"]*js/map-style\.js" data-maplibre="([^"]+)" data-plugin="([^"]+)" data-css="([^"]+)"></script>', page)
                self.assertIsNotNone(script, "loaded with where MapLibre is, for when Minimal is picked")
                self.assertLess(page.index("leaflet.js"), script.start())
                self.assertLess(script.start(), max(page.find("js/trip-map.js"), page.find("js/journey.js")), "before the map that uses it")
        for path in ("vendor/maplibre/maplibre-gl.js", "vendor/maplibre/leaflet-maplibre-gl.js", "vendor/maplibre/maplibre-gl.css",
                     "vendor/maplibre/LICENSE-maplibre-gl.txt", "vendor/maplibre/LICENSE-leaflet-maplibre-gl.txt", "js/map-style.js"):
            self.assertIsNotNone(finders.find(path), path)

    def test_the_page_may_fetch_openfreemap_and_run_maplibre(self):
        response = self.client.get(reverse("journeys:trip", args=[self.trip.slug]))
        policy = response.headers.get("Content-Security-Policy") or response.headers.get("Content-Security-Policy-Report-Only")
        rules = {part.split()[0]: part.split()[1:] for part in policy.split(";") if part.strip()}
        self.assertIn("https://tiles.openfreemap.org", rules["connect-src"])
        self.assertIn("https://tiles.openfreemap.org", rules["img-src"])
        self.assertIn("blob:", rules["worker-src"], "MapLibre draws in a worker it starts from a blob")
        self.assertEqual(rules["script-src"][0], "'self'", "scripts still come only from the site itself")

    def test_the_legals_page_names_openfreemap_and_the_typefaces(self):
        page = self.client.get(reverse("core:legals")).content.decode()
        self.assertIn("OpenFreeMap", page)
        self.assertIn("MapLibre", page)
        self.assertIn("Lexend", page)
        self.assertIn("B612", page)
