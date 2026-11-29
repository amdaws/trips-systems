"""The Original / New switch in the header (Aaron, 29 Nov 2026: "a much more modern, sleek and stylish website appearance
... a slider at the top of the page between original and new"). css/look-new.css applies with <html data-look="new">,
which js/look.js sets from the switch and an inline script sets before the page draws. In the Hub, the kit keeps the
choice with the person's account (data-keys="planner:look"). How it looks and switches is checked in a browser; these
check that every page has the pieces."""

import re
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse

from journeys.models import Trip

from .test_hub import KEY, hub


def top_level(rule):
    """The selectors in a rule's selector list: split at its commas, not those inside :is(...) or :not(...)."""
    parts, depth, start = [], 0, 0
    for i, c in enumerate(rule):
        depth += {"(": 1, ")": -1}.get(c, 0)
        if c == "," and depth == 0:
            parts.append(rule[start:i])
            start = i + 1
    return parts + [rule[start:]]


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY)
class LookSwitchTests(TestCase):
    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        ann = get_user_model().objects.create(username="hub-1", email="ann@example.test")
        self.trip = Trip.objects.create(title="China 2027", slug="china-2027", start_date=date(2027, 5, 1), end_date=date(2027, 5, 9),
                                        owner=ann, visibility=Trip.Visibility.PUBLIC)

    def pages(self):
        yield "the planner", self.client.get(reverse("manage:dashboard"), headers=hub(1)).content.decode()
        yield "a trip's planner page", self.client.get(reverse("manage:trip", args=[self.trip.pk]), headers=hub(1)).content.decode()
        yield "a public trip page, signed in", self.client.get(reverse("journeys:trip", args=[self.trip.slug]), headers=hub(1)).content.decode()
        yield "a public trip page, for a visitor", self.client.get(reverse("journeys:trip", args=[self.trip.slug])).content.decode()
        yield "the journey planner", self.client.get(reverse("core:journey")).content.decode()

    def test_every_page_has_the_switch_and_both_looks(self):
        for name, page in self.pages():
            with self.subTest(name):
                self.assertIn('class="look-switch" role="group" aria-label="Website look"', page)
                self.assertIn('data-look-choice="original" aria-pressed="true">Original</button>', page)
                self.assertIn('data-look-choice="new" aria-pressed="false">New</button>', page)
                self.assertRegex(page, r'href="[^"]*css/site\.css"[^>]*>\s*<link rel="stylesheet" href="[^"]*css/look-new\.css"', "the New look comes after the Original, so it can change it")
                self.assertRegex(page, r'src="[^"]*js/look\.js"')

    def test_the_look_is_put_on_the_page_before_it_draws(self):
        for name, page in self.pages():
            with self.subTest(name):
                early = re.search(r'<script nonce="([^"]+)">try\{if\(localStorage\.getItem\("planner:look"\)==="new"\)document\.documentElement\.setAttribute\("data-look","new"\)\}catch\(e\)\{\}</script>', page)
                self.assertIsNotNone(early, "an inline script in the head, allowed by the page's nonce")
                self.assertLess(early.start(), page.index("css/site.css"), "before the styles load")

    def test_in_the_hub_the_choice_follows_the_person(self):
        page = self.client.get(reverse("manage:dashboard"), headers=hub(1)).content.decode()
        kit = page.index('src="/kit/hub-kit.js"')
        self.assertIn('data-keys="planner:look|', page[kit:page.index("</script>", kit)], "the kit keeps it with their account")
        self.assertLess(kit, page.index('localStorage.getItem("planner:look")'), "the kit is there first, so the early script reads this person's choice")

    def test_the_new_looks_files_are_there(self):
        css = open(finders.find("css/look-new.css"), encoding="utf-8").read()
        for font in re.findall(r'url\("\.\./(fonts/[^"]+)"\)', css):
            self.assertIsNotNone(finders.find(font), font)
        self.assertIsNotNone(finders.find("fonts/PlusJakartaSans-OFL.txt"), "the typeface's licence goes with it")
        self.assertIsNotNone(finders.find("js/look.js"))
        rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        rules = re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", rules)   # keyframes' steps are not selectors
        selectors = [m.group(1).strip() for m in re.finditer(r"([^{};]+)\{", rules) if not m.group(1).strip().startswith("@")]
        self.assertGreater(len(selectors), 50)
        for rule in selectors:
            for selector in top_level(rule):
                self.assertIn('[data-look="new"]', selector, f"every rule is for the New look only: {selector.strip()!r}")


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
        for name, url, headers in (("a public trip page", reverse("journeys:trip", args=[self.trip.slug]), {}),
                                   ("a trip in the planner", reverse("manage:trip", args=[self.trip.pk]), hub(1)),
                                   ("the journey planner", reverse("core:journey"), {})):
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

    def test_in_the_hub_the_map_style_follows_the_person_too(self):
        page = self.client.get(reverse("manage:dashboard"), headers=hub(1)).content.decode()
        self.assertIn('data-keys="planner:look|planner:map"', page)

    def test_the_legals_page_names_openfreemap(self):
        page = self.client.get(reverse("core:legals")).content.decode()
        self.assertIn("OpenFreeMap", page)
        self.assertIn("MapLibre", page)



@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY)
class MapPageTests(TestCase):
    """Pages with a map: in the New look the map lies under the whole page with everything else floating over it
    (Aaron, 29 Nov 2026). The trip's Stays and Activities pages get the trip's map too, in the New look only."""

    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        from journeys.models import Place, Stay
        ann = get_user_model().objects.create(username="hub-1", email="ann@example.test")
        self.trip = Trip.objects.create(title="China 2027", slug="china-2027", start_date=date(2027, 5, 1), end_date=date(2027, 5, 9),
                                        owner=ann, visibility=Trip.Visibility.PUBLIC)
        self.guilin = Place.objects.create(name="Guilin", lat=25.27361, lon=110.29, kind=Place.Kind.CITY) if hasattr(Place, "Kind") and hasattr(Place.Kind, "CITY") else Place.objects.create(name="Guilin", lat=25.27361, lon=110.29)
        Stay.objects.create(trip=self.trip, label="Hotel", city=self.guilin, check_in_date=date(2027, 5, 2), check_out_date=date(2027, 5, 4), is_public=True)

    def get(self, name, *args, headers=None):
        return self.client.get(reverse(name, args=args), headers=headers or {}).content.decode()

    def test_the_map_pages_say_so_and_mark_the_map_and_its_panels(self):
        for name, page in (("itinerary", self.get("journeys:trip", self.trip.slug)),
                           ("stays", self.get("journeys:stays", self.trip.slug)),
                           ("activities", self.get("journeys:activities", self.trip.slug)),
                           ("planner", self.get("manage:trip", self.trip.pk, headers=hub(1))),
                           ("journey planner", self.get("core:journey"))):
            with self.subTest(name):
                self.assertIn('<body class="map-page">', page)
                self.assertRegex(page, r'class="[^"]*\bmap-stage\b')
                self.assertRegex(page, r'class="[^"]*\bmap-rail\b')
                self.assertIn("data-map-overlay", page, "what floats over the map, for framing routes clear of it")
        self.assertIn('<body class="">', self.get("manage:dashboard", headers=hub(1)), "a page without a map is not one")

    def test_stays_and_activities_have_the_trips_map_in_the_new_look_only(self):
        stays = self.get("journeys:stays", self.trip.slug)
        self.assertRegex(stays, r'<section class="map-card map-stage look-new-only"[^>]*>')
        self.assertRegex(stays, r'<div id="trip-map" class="map" data-src="[^"]+" data-look-only')
        for script in ("vendor/leaflet/leaflet", "js/map-style", "js/trip-map", "js/trip-page"):
            self.assertRegex(stays, r'src="[^"]*' + script + r'[.\w]*\.js"')
        self.assertIn('data-map-focus="25.27361,110.29000"', stays, "a stay's card knows where its city is")
        self.assertIn("data-look-only", self.get("journeys:activities", self.trip.slug))
        self.assertNotIn("data-look-only", self.get("journeys:trip", self.trip.slug), "the itinerary's own map is there in both looks")
