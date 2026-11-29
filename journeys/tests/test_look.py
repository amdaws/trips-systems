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
        self.assertIn('data-keys="planner:look"', page[kit:page.index("</script>", kit)], "the kit keeps it with their account")
        self.assertLess(kit, page.index('localStorage.getItem("planner:look")'), "the kit is there first, so the early script reads this person's choice")

    def test_the_new_looks_files_are_there(self):
        css = open(finders.find("css/look-new.css"), encoding="utf-8").read()
        for font in re.findall(r'url\("\.\./(fonts/[^"]+)"\)', css):
            self.assertIsNotNone(finders.find(font), font)
        self.assertIsNotNone(finders.find("fonts/PlusJakartaSans-OFL.txt"), "the typeface's licence goes with it")
        self.assertIsNotNone(finders.find("js/look.js"))
        rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        selectors = [m.group(1).strip() for m in re.finditer(r"([^{};]+)\{", rules) if not m.group(1).strip().startswith("@")]
        self.assertGreater(len(selectors), 50)
        for rule in selectors:
            for selector in rule.split(","):
                self.assertIn('[data-look="new"]', selector, f"every rule is for the New look only: {selector.strip()!r}")
