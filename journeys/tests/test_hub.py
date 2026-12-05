"""The planner inside the Hub (settings.HUB_MODE; core/hub.py; deploy/hub/README.md): the Hub names the person, every trip
has an owner, and nobody sees or changes anyone else's trips."""

from datetime import date
from io import StringIO
from unittest import mock
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from journeys.models import BookingImport, Day, Item, Trip

from .factories import sample_trip
from .test_public import SECRETS

KEY = "k" * 40


def hub(user_id, role="member", email=None, name="", key=KEY):
    """The headers the Hub's web server adds for a signed-in person."""
    headers = {"X-Hub-User": str(user_id), "X-Hub-Role": role, "X-Hub-Email": email or f"p{user_id}@example.test", "X-Hub-Name": quote(name)}
    if key is not None:
        headers["X-Hub-Proxy-Key"] = key
    return headers


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY, INBOUND_EMAIL_TOKEN="inbound-token-123", INBOUND_ALLOWED_SENDERS=[])
class HubTests(TestCase):
    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=[])   # nobody else in the Hub (test_co_organisers.py covers it)
        patcher.start()
        self.addCleanup(patcher.stop)
        User = get_user_model()
        self.ann = User.objects.create(username="hub-1", email="ann@example.test")
        self.ben = User.objects.create(username="hub-2", email="ben@example.test")
        # Ann's trip carries the shared test secrets (booking references, hotel, notes); Ben has a trip of his own.
        self.ann_trip, _ = sample_trip(owner=self.ann)
        self.ben_trip = Trip.objects.create(title="Ben's trip", slug="bens-trip", start_date=date(2027, 3, 1), end_date=date(2027, 3, 4), owner=self.ben)

    # ---------- who the person is ----------

    def test_the_hub_names_the_person_only_with_the_proxy_key(self):
        response = self.client.get(reverse("manage:dashboard"), headers=hub(3, role="admin", email="cy@example.test", name="Zoë Ł"))
        self.assertEqual(response.status_code, 200)
        cy = get_user_model().objects.get(username="hub-3")
        self.assertEqual((cy.email, cy.first_name, cy.is_staff, cy.is_superuser), ("cy@example.test", "Zoë Ł", True, True), "name decoded; Hub admins are planner admins")
        self.assertFalse(cy.has_usable_password(), "Hub accounts never sign in with a planner password")
        for headers in (hub(1, key="wrong" * 8), hub(1, key=None), {"X-Hub-User": "1"}):
            response = self.client.get(reverse("manage:dashboard"), headers=headers)
            self.assertEqual(response.status_code, 302, "without the right key nobody is signed in")
        response = self.client.get(reverse("manage:dashboard"), headers=hub("1; DROP"))
        self.assertEqual(response.status_code, 302)

    def test_a_planner_session_does_not_count_in_the_hub(self):
        self.client.force_login(self.ann)   # as if someone had the planner's own login cookie
        self.assertEqual(self.client.get(reverse("manage:dashboard")).status_code, 302)

    def test_the_planners_own_login_and_logout_hand_over_to_the_hub(self):
        response = self.client.get(reverse("manage:login") + "?next=/apps/planner/manage/trips/7/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/auth/?next=/apps/planner/manage/trips/7/")
        self.assertEqual(self.client.get(reverse("manage:logout")).headers["Location"], "/")

    def test_a_role_change_in_the_hub_follows_through(self):
        self.client.get(reverse("manage:dashboard"), headers=hub(1, role="admin"))
        self.ann.refresh_from_db(); self.assertTrue(self.ann.is_staff)
        self.client.get(reverse("manage:dashboard"), headers=hub(1, role="member"))
        self.ann.refresh_from_db(); self.assertFalse(self.ann.is_staff)

    # ---------- everyone their own trips ----------

    def test_people_plan_only_their_own_trips(self):
        mine = self.client.get(reverse("manage:dashboard"), headers=hub(1))
        self.assertContains(mine, "Test Trip"); self.assertNotContains(mine, "Ben&#x27;s trip"); self.assertNotContains(mine, "Ben's trip")
        for name in ("trip", "trip_settings", "legs", "stays"):
            self.assertEqual(self.client.get(reverse("manage:" + name, args=[self.ben_trip.pk]), headers=hub(1)).status_code, 404, name)
            self.assertEqual(self.client.get(reverse("manage:" + name, args=[self.ann_trip.pk]), headers=hub(1)).status_code, 200, name)

    def test_admins_do_not_see_other_peoples_trips_either(self):
        self.assertEqual(self.client.get(reverse("manage:trip", args=[self.ben_trip.pk]), headers=hub(1, role="admin")).status_code, 404)

    def test_an_import_doesnt_open_a_trip_its_owner_no_longer_plans(self):
        # Ann's own forwarded email, matched to Ben's trip (she planned it with him once): the review shows none of it.
        stay = self.ben_trip.stays.create(label="Shanghai", name="Ben's Secret Hotel", check_in_date=date(2027, 3, 1), check_out_date=date(2027, 3, 2))
        record = BookingImport.objects.create(owner=self.ann, trip=self.ben_trip, text=f"{stay.name}\nCheck-in: 1 March 2027\nBooking number 1")
        page = self.client.get(reverse("manage:import_review", args=[record.pk]), headers=hub(1))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Ben&#x27;s trip")
        self.assertNotIn(f'value="{stay.pk}"', page.content.decode())
        self.client.post(reverse("manage:import_review", args=[record.pk]), {"action": "apply", "stay": str(stay.pk), "fields": ["name"]}, headers=hub(1))
        record.refresh_from_db()
        self.assertEqual(record.status, BookingImport.Status.NEW, "nothing was added to Ben's trip")

    def test_an_activity_cannot_be_changed_through_another_trip(self):
        day = Day.objects.create(trip=self.ben_trip, date=date(2027, 3, 1))
        item = Item.objects.create(day=day, title="Ben's passport")
        url = reverse("manage:item_toggle", args=[self.ben_trip.pk, item.pk])
        self.assertEqual(self.client.post(url, headers=hub(1)).status_code, 404)
        item.refresh_from_db(); self.assertTrue(item.visible)
        self.client.post(url, headers=hub(2)); item.refresh_from_db(); self.assertFalse(item.visible, "Ben can")

    def test_a_new_trip_belongs_to_whoever_made_it(self):
        response = self.client.post(reverse("manage:trip_create"), headers=hub(2), data={
            "title": "Ben's second", "slug": "", "start_date": "2027-05-01", "end_date": "2027-05-03", "visibility": "private",
            "train_ticket_window": 15, "travellers-TOTAL_FORMS": 0, "travellers-INITIAL_FORMS": 0})
        self.assertEqual(response.status_code, 302, response.content[:500])
        self.assertEqual(Trip.objects.get(title="Ben's second").owner, self.ben)

    def test_the_bookings_inbox_is_per_person(self):
        record = BookingImport.objects.create(source=BookingImport.Source.PASTE, subject="Ben's hotel", text="x", owner=self.ben)
        self.assertNotContains(self.client.get(reverse("manage:imports"), headers=hub(1)), "Ben&#x27;s hotel")
        self.assertEqual(self.client.get(reverse("manage:import_review", args=[record.pk]), headers=hub(1)).status_code, 404)
        self.assertEqual(self.client.get(reverse("manage:import_review", args=[record.pk]), headers=hub(2)).status_code, 200)

    def test_forwarded_emails_reach_the_senders_inbox_only(self):
        url = reverse("inbound_email", args=["inbound-token-123"])
        self.assertEqual(self.client.post(url, {"from": "Ben <BEN@example.test>", "subject": "Hotel booked", "body-plain": "Booking at Grand Hotel"}).content, b"ok")
        self.assertEqual(BookingImport.objects.get(subject="Hotel booked").owner, self.ben)
        self.assertEqual(self.client.post(url, {"from": "stranger@example.test", "subject": "Spam", "body-plain": "x"}).content, b"ignored")
        self.assertFalse(BookingImport.objects.filter(subject="Spam").exists())

    # ---------- public pages ----------

    def test_public_pages_show_private_details_to_the_owner_only(self):
        url = reverse("journeys:trip", args=[self.ann_trip.slug])
        for who in ({}, hub(2), hub(2, role="admin")):
            page = self.client.get(url, headers=who).content.decode()
            self.assertIn("Test Trip", page)
            for secret in SECRETS:
                self.assertNotIn(secret, page, f"{secret!r} shown to {who.get('X-Hub-User', 'a visitor')}")
        self.assertTrue(self.client.get(url, headers=hub(1)).context["full"], "the owner sees their own details")

    def test_the_hubs_corner_menu_is_there_for_signed_in_people_only(self):
        url = reverse("journeys:trip", args=[self.ann_trip.slug])
        self.assertContains(self.client.get(url, headers=hub(2)), 'src="/kit/hub-kit.js" data-app="planner"')
        self.assertNotContains(self.client.get(url), "hub-kit.js")
        self.assertContains(self.client.get(reverse("manage:dashboard"), headers=hub(1)), "hub-kit.js")

    def test_in_the_hub_light_dark_and_who_is_signed_in_are_the_hub_menus(self):
        # Aaron, 22 Nov 2026: one menu for every app. The Hub's kit sets <html data-theme>; the planner's own switch,
        # its remembered choice and its "signed in as" badge make way. The Planner link is there for every Hub person.
        for who in (hub(1, role="admin"), hub(2)):
            page = self.client.get(reverse("manage:dashboard"), headers=who).content.decode()
            self.assertIn('data-theme-attr="data-theme"', page)
            self.assertNotIn('localStorage.getItem("theme")', page)   # the kit keeps the choice
            self.assertNotIn('class="n-who"', page)   # who is signed in is the Hub's menu
            self.assertIn(f'href="{reverse("manage:dashboard")}"', page)
        # A visitor who is not signed in to the Hub keeps the planner's own switch.
        public = self.client.get(reverse("journeys:trip", args=[self.ann_trip.slug])).content.decode()
        self.assertIn('data-scheme-choice="dark"', public)
        self.assertIn('localStorage.getItem("theme")', public)

    # ---------- bringing a planner database into the Hub ----------

    def test_claim_trips_gives_trips_without_an_owner_to_one_person(self):
        old = Trip.objects.create(title="From before", slug="from-before", start_date=date(2026, 1, 1), end_date=date(2026, 1, 2))
        out = StringIO()
        call_command("claim_trips", "--hub-user", "7", stdout=out)
        old.refresh_from_db()
        self.assertEqual(old.owner.username, "hub-7")
        self.assertEqual(self.ben_trip.owner, self.ben, "trips that have an owner keep it")
        self.assertIn("1 more trip", out.getvalue())


class StandaloneTests(TestCase):
    """On its own server (HUB_MODE off) the planner works as before: staff, and trips from before owners existed."""

    def test_staff_still_see_trips_without_an_owner_and_hub_headers_mean_nothing(self):
        staff = get_user_model().objects.create_superuser("aaron", "aaron@example.test", None)
        trip, _ = sample_trip()
        self.assertEqual(self.client.get(reverse("manage:trip", args=[trip.pk]), headers=hub(1)).status_code, 302)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse("manage:trip", args=[trip.pk])).status_code, 200)
        self.assertNotContains(self.client.get(reverse("journeys:trip", args=[trip.slug])), "hub-kit.js")
        page = self.client.get(reverse("manage:dashboard")).content.decode()
        self.assertIn('data-scheme-choice="dark"', page, "on its own server the planner keeps its light/dark switch")
        self.assertIn('class="n-who"', page)
