"""The planner's itinerary, New look (Aaron, 5 Dec 2026): each day short (its date, its title, its journeys with a plane or
train, where you sleep and its first three activities), opening into a day panel with everything visible that day in
order; Add and Edit open their forms inside the panel. A plan is visible on the itinerary or hidden (only on its own page);
an all-day activity titles its day."""

import importlib
from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from journeys import presenters
from journeys.forms import ItemForm
from journeys.models import Item, Leg, Stay

from .factories import sample_trip


class ItineraryTests(TestCase):
    def setUp(self):
        self.trip, self.places = sample_trip()
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.client.cookies["planner_look"] = "new"
        self.url = reverse("manage:trip", args=[self.trip.pk])
        self.day1 = self.trip.days.get(date=date(2027, 1, 1))
        self.train = Leg.objects.get(number="G388")

    def day(self, number):
        return next(d for d in presenters.planner_days(self.trip) if d["number"] == number)

    def test_each_day_reads_short(self):
        Stay.objects.update(name="Ritz-Carlton Hong Kong")
        page = self.client.get(self.url).content.decode()
        self.assertIn("Hong Kong <span class=\"n-dim\">(Ritz-Carlton Hong Kong)</span>", page)  # where you sleep, and the hotel
        self.assertIn('n-i--plane', page)
        self.assertIn("Brisbane → Hong Kong", page)  # the flight, city to city
        self.assertIn('n-i--train', page)
        self.assertIn("Hong Kong → Shenzhen", page)
        self.assertEqual(self.day(1)["title"], "Hong Kong")  # the city you sleep in
        self.assertEqual(self.day(2)["title"], "Shenzhen")  # no stay that night: where the day's travel ends
        self.assertNotIn("Forward bookings", page)

    def test_three_activities_at_most_in_order_of_time(self):
        for hour, title in ((21, "Late supper"), (9, "Breakfast"), (12, "Lunch"), (15, "Tea")):
            Item.objects.create(day=self.day1, title=title, start_time=time(hour, 0))
        first = self.day(1)
        self.assertEqual([item.title for item in first["preview"]], ["Breakfast", "Lunch", "Tea"])
        self.assertEqual(first["more"], 2)  # Harbour walk (19:00) and Late supper
        self.assertContains(self.client.get(self.url), "+2 more")

    def test_an_all_day_activity_titles_its_day(self):
        tour = Item.objects.create(day=self.day1, title="Lantau Island", all_day=True)
        self.assertEqual(self.day(1)["title"], "Lantau Island")
        self.assertEqual([item.title for item in self.day(1)["all_day"]], ["Lantau Island"])
        self.assertNotIn(tour, self.day(1)["preview"])
        Item.objects.filter(pk=tour.pk).update(visible=False)  # hidden: off the itinerary, so not its title either
        self.assertEqual(self.day(1)["title"], "Hong Kong")

    def test_the_all_day_switch(self):
        walk = Item.objects.get(title="Harbour walk")
        activities = self.client.get(reverse("manage:activities", args=[self.trip.pk]))
        self.assertContains(activities, reverse("manage:item_all_day", args=[self.trip.pk, walk.pk]))
        self.client.post(reverse("manage:item_all_day", args=[self.trip.pk, walk.pk]))
        self.assertTrue(Item.objects.get(pk=walk.pk).all_day)
        self.client.post(reverse("manage:item_all_day", args=[self.trip.pk, walk.pk]))
        self.assertFalse(Item.objects.get(pk=walk.pk).all_day)

    def test_the_day_panel_lists_the_day_in_order(self):
        Stay.objects.update(check_in_time=time(15, 0))
        Item.objects.create(day=self.day1, title="Dim sum", start_time=time(11, 0))
        kinds = [(event["kind"], getattr(event["obj"], "title", "")) for event in self.day(1)["events"]]
        self.assertEqual(kinds, [("leg", ""), ("item", "Dim sum"), ("check_in", ""), ("item", "Harbour walk")])  # 00:50, 11:00, 15:00, 19:00

    def test_hidden_plans_stay_off_the_itinerary(self):
        Leg.objects.filter(pk=self.train.pk).update(visible=False)
        Stay.objects.update(visible=False)
        self.assertEqual(self.day(2)["legs"], [])
        self.assertEqual(self.day(1)["sleep"], {"city": "Hong Kong", "name": ""})  # where you sleep stays, without the hotel
        page = self.client.get(self.url).content.decode()
        self.assertNotIn("Hong Kong → Shenzhen", page)
        self.assertIn(self.train.origin.name, self.client.get(reverse("manage:legs", args=[self.trip.pk])).content.decode())

    def test_add_and_edit_open_in_the_panel_and_come_back_to_the_day(self):
        page = self.client.get(self.url).content.decode()
        done = reverse("manage:panel_done", args=[self.trip.pk])
        add = reverse("manage:stay_create", args=[self.trip.pk]) + "?panel=1&amp;next=" + done.replace("/", "%2F") + "%3Fday%3D2&amp;date=2027-01-02"
        self.assertIn(add, page)
        form = self.client.get(reverse("manage:stay_create", args=[self.trip.pk]), {"panel": 1, "date": "2027-01-02", "next": done + "?day=2"})
        self.assertContains(form, "data-panel")
        self.assertNotContains(form, 'class="n-top"')  # no bars or footer inside the panel
        self.assertNotContains(form, "hub-kit.js")
        self.assertContains(form, 'value="2027-01-02"')  # the stay starts that night…
        self.assertContains(form, 'value="2027-01-03"')  # …for one night
        self.assertEqual(form["X-Frame-Options"], "SAMEORIGIN")
        walk = Item.objects.get(title="Harbour walk")
        edit = reverse("manage:item_edit", args=[self.trip.pk, walk.pk])
        saved = self.client.post(edit + "?panel=1&next=" + done + "%3Fday%3D1",
                                 {"day": walk.day.pk, "title": "Harbour walk at dusk", "block": "evening", "start_time": "19:00", "visible": "on"})
        self.assertRedirects(saved, done + "?day=1", fetch_redirect_response=False)
        back = self.client.get(done + "?day=1")
        self.assertContains(back, "js/panel-done.js")
        self.assertContains(back, f'data-back="{self.url}?day=1"')
        self.assertContains(self.client.get(self.url + "?day=1"), 'data-open="1"')  # the day opens again

    def test_deleting_from_the_panel_comes_back_to_the_day(self):
        walk = Item.objects.get(title="Harbour walk")
        done = reverse("manage:panel_done", args=[self.trip.pk]) + "?day=1"
        form = self.client.get(reverse("manage:item_edit", args=[self.trip.pk, walk.pk]), {"panel": 1, "next": done})
        delete = reverse("manage:item_delete", args=[self.trip.pk, walk.pk])
        self.assertContains(form, delete + "?panel=1&amp;next=")
        gone = self.client.post(delete + "?panel=1&next=" + done.replace("?", "%3F").replace("=", "%3D"))
        self.assertRedirects(gone, done, fetch_redirect_response=False)
        self.assertFalse(Item.objects.filter(pk=walk.pk).exists())

    def test_the_way_back_stays_on_this_site(self):
        walk = Item.objects.get(title="Harbour walk")
        saved = self.client.post(reverse("manage:item_edit", args=[self.trip.pk, walk.pk]) + "?panel=1&next=https://evil.example/",
                                 {"day": walk.day.pk, "title": "Harbour walk", "block": "evening"})
        self.assertRedirects(saved, reverse("manage:day", args=[self.trip.pk, "2027-01-01"]), fetch_redirect_response=False)

    def test_choosing_a_day_says_where_you_are(self):
        form = ItemForm(trip=self.trip)
        labels = [label for _value, label in form.fields["day"].choices][1:]
        self.assertEqual(labels, ["Fri 1 Jan · Day 1 · Hong Kong", "Sat 2 Jan · Day 2 · Shenzhen", "Sun 3 Jan · Day 3"])  # as the itinerary titles them
        Item.objects.create(day=self.trip.days.get(date=date(2027, 1, 2)), title="Shenzhen Bay", all_day=True)
        labels = [label for _value, label in ItemForm(trip=self.trip).fields["day"].choices][1:]
        self.assertEqual(labels[1], "Sat 2 Jan · Day 2 · Shenzhen Bay")


class SpreadsheetNotesTests(TestCase):
    """The import's "The spreadsheet says …" notes are taken out (migration 0035), the rest of a note kept."""

    def test_only_the_spreadsheet_words_go(self):
        migration = importlib.import_module("journeys.migrations.0035_visible_on_itinerary")
        strip = lambda text: migration.SPREADSHEET.sub("", text).strip()  # noqa: E731
        self.assertEqual(strip("The spreadsheet says 'Guilin'; Guilin station is assumed (Guilin North is the other one). Please confirm."), "")
        self.assertEqual(strip("Seats 5A and 5B. The spreadsheet says 'Chengdu'; Chengdu East is assumed. Please confirm."), "Seats 5A and 5B.")
        self.assertEqual(strip("Seats 5A and 5B."), "Seats 5A and 5B.")
