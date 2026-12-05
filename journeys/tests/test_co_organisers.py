"""Planning a trip together (CoOrganiser; deploy/hub/README.md, "Planning a trip together"): whoever starts a trip picks
who plans it with them from everyone the Hub lets open the planner, as Travelog's "Travelled with" does. They all plan it;
only whoever started it takes someone off or deletes it; anyone can stop planning it."""

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse

from core import hub as hub_module
from journeys.models import ChecklistItem, CoOrganiser, Trip

from .factories import sample_trip
from .test_hub import KEY, hub
from .test_public import SECRETS

NAMES = {1: "Ann", 2: "Ben", 3: "Cy", 4: "Dee"}
PEOPLE = [{"id": i, "name": n} for i, n in NAMES.items()]   # what the Hub says: everyone who can open the planner


def who(n, **kw):
    """The Hub's headers for person n, with their name."""
    return hub(n, name=NAMES[n], **kw)


def trip_data(title, people=(), **extra):
    return {"title": title, "slug": "", "start_date": "2027-05-01", "end_date": "2027-05-03", "visibility": "private",
            "train_ticket_window": 15, "travellers-TOTAL_FORMS": 0, "travellers-INITIAL_FORMS": 0,
            "planning-people": [str(p) for p in people], **extra}


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY)
class PlanningTogetherTests(TestCase):
    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=PEOPLE)
        self.people = patcher.start()
        self.addCleanup(patcher.stop)
        User = get_user_model()
        self.ann = User.objects.create(username="hub-1", first_name="Ann", email="ann@example.test")
        self.ben = User.objects.create(username="hub-2", first_name="Ben", email="ben@example.test")
        self.cy = User.objects.create(username="hub-3", first_name="Cy", email="cy@example.test")

    def new_trip(self, by, people=(), title="Japan 2027"):
        response = self.client.post(reverse("manage:trip_create"), trip_data(title, people), headers=who(by))
        self.assertEqual(response.status_code, 302, response.content[:800])
        return Trip.objects.get(title=title)

    def settings(self, trip, by, people):
        data = trip_data(trip.title, people, slug=trip.slug)
        return self.client.post(reverse("manage:trip_settings", args=[trip.pk]), data, headers=who(by))

    def opens(self, trip, n):
        return self.client.get(reverse("manage:trip", args=[trip.pk]), headers=who(n)).status_code == 200

    # ---------- starting a trip with someone ----------

    def test_a_new_trip_can_be_planned_with_someone_and_they_both_manage_it(self):
        trip = self.new_trip(1, [2])
        self.assertEqual(trip.owner, self.ann, "Ann started it")
        self.assertEqual([c.user for c in trip.co_organisers.all()], [self.ben])
        for name in ("trip", "trip_settings", "legs", "stays", "budget", "checklist", "documents"):
            self.assertEqual(self.client.get(reverse("manage:" + name, args=[trip.pk]), headers=who(2)).status_code, 200, name)
            self.assertEqual(self.client.get(reverse("manage:" + name, args=[trip.pk]), headers=who(3)).status_code, 404, name)
        item = ChecklistItem.objects.create(trip=trip, text="Passports")
        self.client.post(reverse("manage:checklist_toggle", args=[trip.pk, item.pk]), headers=who(2))
        item.refresh_from_db(); self.assertTrue(item.done, "Ben changes the trip as Ann does")
        self.assertContains(self.client.get(reverse("manage:dashboard"), headers=who(2)), "with Ann")
        self.assertContains(self.client.get(reverse("manage:dashboard"), headers=who(1)), "with Ben")
        self.assertNotContains(self.client.get(reverse("manage:dashboard"), headers=who(3)), "Japan 2027")

    def test_the_form_offers_everyone_else_with_the_planner_by_name_only(self):
        page = self.client.get(reverse("manage:trip_create"), headers=who(1)).content.decode()
        self.assertIn("Planning with", page)
        for n in (2, 3, 4):
            self.assertIn(f'name="planning-people" value="{n}"', page)
            self.assertIn(NAMES[n], page)
        self.assertNotIn('name="planning-people" value="1"', page, "not yourself")
        self.assertNotIn("@example.test", page.replace("ann@example.test", ""), "never anyone's email address")
        response = self.client.post(reverse("manage:trip_create"), trip_data("Sneaky", [99]), headers=who(1))
        self.assertEqual(response.status_code, 200, "someone the Hub did not list cannot be picked")
        self.assertFalse(Trip.objects.filter(title="Sneaky").exists())

    def test_someone_who_never_opened_the_planner_gets_an_account_with_their_name(self):
        trip = self.new_trip(1, [4])
        dee = get_user_model().objects.get(username="hub-4")
        self.assertEqual((dee.first_name, dee.email, dee.has_usable_password()), ("Dee", "", False))
        self.assertTrue(self.opens(trip, 4), "and finds the trip the first time she opens the planner")
        dee.refresh_from_db(); self.assertEqual(dee.email, "p4@example.test", "her email arrives with her")

    def test_a_trip_planned_by_several_people_is_listed_once(self):
        trip = self.new_trip(1, [2, 3])
        self.assertEqual(Trip.objects.owned_by(self.ann).count(), 1)
        self.assertEqual(Trip.objects.owned_by(self.ben).count(), 1)
        page = self.client.get(reverse("manage:dashboard"), headers=who(1)).content.decode()
        self.assertEqual(page.count('<span class="n-pass__title">Japan 2027</span>'), 1)
        self.assertIn("with Ben, Cy", page)
        self.assertEqual(trip.planners(), [self.ann, self.ben, self.cy])

    # ---------- who can change who plans it ----------

    def test_anyone_planning_it_can_add_people_but_only_whoever_started_it_takes_them_off(self):
        trip = self.new_trip(1, [2])
        page = self.client.get(reverse("manage:trip_settings", args=[trip.pk]), headers=who(2)).content.decode()
        self.assertIn("Started by <strong>Ann</strong>", page)
        self.assertNotIn('name="planning-people" value="1"', page); self.assertNotIn('name="planning-people" value="2"', page)
        self.assertNotIn("Delete this trip", page, "only Ann can delete it")
        self.assertEqual(self.settings(trip, 2, [3]).status_code, 302)
        self.assertEqual({c.user for c in trip.co_organisers.all()}, {self.ben, self.cy}, "Ben added Cy")
        self.assertEqual(self.settings(trip, 2, []).status_code, 302)
        self.assertEqual({c.user for c in trip.co_organisers.all()}, {self.ben, self.cy}, "Ben cannot take Cy off")
        with self.assertRaises(PermissionDenied):
            trip.set_co_organisers(self.ben, [self.ben])
        page = self.client.get(reverse("manage:trip_settings", args=[trip.pk]), headers=who(1)).content.decode()
        self.assertIn('name="planning-people" value="2" id="id_planning-people_0" checked', page.replace('checked=""', "checked"))
        self.assertEqual(self.settings(trip, 1, [3]).status_code, 302)
        self.assertEqual([c.user for c in trip.co_organisers.all()], [self.cy], "Ann took Ben off")
        self.assertFalse(self.opens(trip, 2))

    def test_stopping_planning_a_trip(self):
        trip = self.new_trip(1, [2, 3])
        self.client.post(reverse("manage:trip_leave", args=[trip.pk]), headers=who(2))
        self.assertFalse(self.opens(trip, 2)); self.assertTrue(self.opens(trip, 1)); self.assertTrue(self.opens(trip, 3))
        self.client.post(reverse("manage:trip_leave", args=[trip.pk]), headers=who(1))
        trip.refresh_from_db()
        self.assertEqual(trip.owner, self.cy, "whoever started it hands it to whoever joined next")
        self.assertFalse(self.opens(trip, 1)); self.assertFalse(trip.co_organisers.exists())
        response = self.client.post(reverse("manage:trip_leave", args=[trip.pk]), headers=who(3), follow=True)
        self.assertContains(response, "only one planning this trip")
        trip.refresh_from_db(); self.assertEqual(trip.owner, self.cy, "the last one cannot leave it to nobody")
        self.assertEqual(self.client.post(reverse("manage:trip_leave", args=[trip.pk]), headers=who(2)).status_code, 404)

    def test_only_whoever_started_it_can_delete_it(self):
        trip = self.new_trip(1, [2])
        self.client.post(reverse("manage:trip_delete", args=[trip.pk]), headers=who(2))
        self.assertTrue(Trip.objects.filter(pk=trip.pk).exists())
        self.client.post(reverse("manage:trip_delete", args=[trip.pk]), headers=who(1))
        self.assertFalse(Trip.objects.filter(pk=trip.pk).exists())

    def test_when_the_hub_cannot_be_asked_nobody_is_added_and_nobody_is_lost(self):
        trip = self.new_trip(1, [2])
        self.people.return_value = None
        self.assertContains(self.client.get(reverse("manage:trip_create"), headers=who(1)), "can't be reached just now")
        self.assertEqual(self.settings(trip, 1, [2]).status_code, 302)
        self.assertEqual([c.user for c in trip.co_organisers.all()], [self.ben])
        self.assertEqual(self.client.post(reverse("manage:trip_create"), trip_data("Later", [3]), headers=who(1)).status_code, 200)

    # ---------- what they see ----------

    def test_co_organisers_see_the_private_details_on_public_pages(self):
        trip, _ = sample_trip(owner=self.ann)
        CoOrganiser.objects.create(trip=trip, user=self.ben)
        url = reverse("journeys:trip", args=[trip.slug])
        self.assertTrue(self.client.get(url, headers=who(2)).context["full"])
        page = self.client.get(url, headers=who(3)).content.decode()
        for secret in SECRETS:
            self.assertNotIn(secret, page)

    def test_on_its_own_server_there_is_no_planning_with(self):
        with override_settings(HUB_MODE=False):
            staff = get_user_model().objects.create(username="aaron", is_staff=True)
            self.client.force_login(staff)
            self.assertNotContains(self.client.get(reverse("manage:trip_create")), "Planning with")
        self.people.assert_not_called()


class _Answer:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *args):
        return self.body


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY, HUB_API="http://api:8080")
class AskingTheHubTests(TestCase):
    def test_it_asks_the_hubs_service_with_the_key_and_keeps_only_well_formed_people(self):
        answer = {"people": [{"id": 1, "name": "Ann"}, {"id": "2", "name": "Ben"}, {"id": 3}, {"id": -1, "name": "x"},
                             {"id": 4, "name": "D" * 200, "email": "d@example.test"}, "junk"]}
        with mock.patch.object(hub_module._opener, "open", return_value=_Answer(json.dumps(answer).encode())) as asked:
            people = hub_module.people()
        request = asked.call_args.args[0]
        self.assertEqual(request.full_url, "http://api:8080/api/internal/planner/people")
        self.assertEqual(request.get_header("X-hub-proxy-key"), KEY)
        self.assertEqual(people, [{"id": 1, "name": "Ann"}, {"id": 4, "name": "D" * 150}], "ids and names only")

    def test_no_answer_means_none(self):
        for trouble in (OSError("refused"), ValueError("not json")):
            with mock.patch.object(hub_module._opener, "open", side_effect=trouble):
                self.assertIsNone(hub_module.people())
        with mock.patch.object(hub_module._opener, "open", return_value=_Answer(b'{"oops": 1}')):
            self.assertIsNone(hub_module.people())
