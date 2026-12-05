"""The planner's itinerary, New look (Aaron, 5 Dec 2026): each day short (its date, its title, its journeys with a plane or
train, where you sleep and its first three activities), opening into a day panel with everything visible that day in
order; Add and Edit open their forms inside the panel. A plan is visible on the itinerary or hidden (only on its own page);
an all-day activity titles its day."""

import importlib
import json
from datetime import date, time
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from journeys import day_moves, presenters
from journeys.forms import ItemForm
from journeys.models import Item, Leg, Stay, Trip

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

    def test_a_form_in_the_panel_keeps_the_look(self):
        # Inside the panel the Hub's kit isn't loaded, so the page can't see the look chosen: it must not put the
        # look cookie "right" (deleting it) and fetch itself again in the Original look (5 Dec 2026).
        form = self.client.get(reverse("manage:item_create", args=[self.trip.pk]), {"panel": 1}).content.decode()
        self.assertIn('if(r.hasAttribute("data-panel")){}else if(w!==h)', form)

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


class DayPanelStaysTests(TestCase):
    """The day panel's stays block (Aaron, 5 Dec 2026): the hotel you leave with its check-out time, the one you arrive
    at with its check-in time and a small link to the metro directions, or the one you're staying in; check-out is no
    longer on the timeline, and the hotel you arrive at is, at its planned arrival (else its check-in time)."""

    def setUp(self):
        self.trip, self.places = sample_trip()
        self.trip.end_date = date(2027, 1, 5)
        self.trip.save()
        for day in (4, 5):
            self.trip.days.get_or_create(date=date(2027, 1, day))
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.client.cookies["planner_look"] = "new"
        self.url = reverse("manage:trip", args=[self.trip.pk])
        self.first = Stay.objects.get()
        Stay.objects.filter(pk=self.first.pk).update(name="Ritz-Carlton Hong Kong", check_in_time=time(15, 0), check_out_time=time(11, 0))
        self.second = Stay.objects.create(trip=self.trip, label="Shenzhen", name="Futian Hotel", city=self.places["shenzhen"],
                                          check_in_date=date(2027, 1, 2), check_out_date=date(2027, 1, 5), check_in_time=time(14, 0))

    def day(self, number):
        return next(d for d in presenters.planner_days(self.trip) if d["number"] == number)

    def test_leaving_arriving_and_staying(self):
        moving = self.day(2)["stays"]
        self.assertEqual([(row["kind"], row["stay"].label, row.get("time")) for row in moving],
                         [("out", "Hong Kong 1", time(11, 0)), ("in", "Shenzhen", time(14, 0))])
        self.assertEqual(moving[1]["meta"], "Shenzhen · 3 nights")
        staying = self.day(3)["stays"]
        self.assertEqual([(row["kind"], row["night"], row["nights"]) for row in staying], [("staying", 2, 3)])
        kinds = [event["kind"] for event in self.day(2)["events"]]
        self.assertNotIn("check_out", kinds)   # leaving is in the stays block only
        self.assertEqual(kinds, ["leg", "check_in"])
        page = self.client.get(self.url + "?day=2").content.decode()
        self.assertIn('class="n-stays"', page)
        self.assertIn("Futian Hotel", page)
        self.assertIn('<span class="n-stays__time">11:00</span>', page)
        self.assertIn('<span class="n-stays__time">14:00</span>', page)
        self.assertIn("night 2 of 3", page)

    def test_a_hidden_stay_is_not_in_the_block(self):
        Stay.objects.filter(pk=self.second.pk).update(visible=False)
        self.assertEqual([row["kind"] for row in self.day(2)["stays"]], ["out"])
        self.assertEqual(self.day(3)["stays"], [])

    def test_the_way_to_the_hotel_you_arrive_at(self):
        def with_metro(trip, stays, exact=True):
            stays = list(stays)
            for stay in stays:
                stay.metro_view = {"station": {"name": "Futian"}, "arrival": {"leg_id": 0, "url": "https://www.metroman.cn/en/maps/shenzhen?from=a&to=b",
                                   "station": "Shenzhen North", "same": False, "route": {"duration": "25 min"}}} if stay.pk == self.second.pk else {}
            return stays
        with mock.patch("journeys.presenters.metro.for_stays", side_effect=with_metro):
            page = self.client.get(self.url).content.decode()
        self.assertIn('href="https://www.metroman.cn/en/maps/shenzhen?from=a&amp;to=b"', page)
        self.assertIn("Metro: Shenzhen North → Futian · 25 min", page)

    def test_the_hotel_you_arrive_at_is_on_the_timeline_at_its_arrival(self):
        check_in = next(e for e in self.day(2)["events"] if e["kind"] == "check_in")
        self.assertEqual((check_in["time"], check_in["key"], check_in["moved"]), (time(14, 0), f"stay:{self.second.pk}", False))
        Stay.objects.filter(pk=self.second.pk).update(arrival_time=time(9, 0))
        check_in = next(e for e in self.day(2)["events"] if e["kind"] == "check_in")
        self.assertEqual((check_in["time"], check_in["moved"]), (time(9, 0), True))
        self.assertEqual([e["kind"] for e in self.day(2)["events"]], ["leg", "check_in"])   # 07:20 train, then 09:00
        page = self.client.get(self.url).content.decode()
        self.assertIn("Arrive · Futian Hotel", page)
        self.assertIn("check-in from 14:00", page)
        self.assertIn('<span class="n-stays__time">14:00</span>', page)   # the booked check-in time stays in the block

    def test_the_stay_form_has_the_arrival(self):
        form = self.client.get(reverse("manage:stay_edit", args=[self.trip.pk, self.second.pk]))
        self.assertContains(form, 'name="arrival_time"')


class FittingTests(TestCase):
    """day_moves.fit: where a dropped plan's time goes."""

    def span(self, at, end=None):
        return {"at": at, "end": end}

    def test_after_the_plan_above_ends(self):
        self.assertEqual(day_moves.fit(self.span(9 * 60, 10 * 60 + 32), self.span(13 * 60), 60), 10 * 60 + 35)   # rounded up
        self.assertEqual(day_moves.fit(self.span(9 * 60), self.span(13 * 60), 60), 10 * 60)   # no end: an hour after it starts

    def test_at_the_top_it_ends_when_the_first_plan_starts(self):
        self.assertEqual(day_moves.fit(None, self.span(9 * 60), 90), 7 * 60 + 30)
        self.assertEqual(day_moves.fit(None, self.span(9 * 60), None), 8 * 60)
        self.assertEqual(day_moves.fit(None, self.span(30), 90), 0)   # not before the day starts

    def test_no_room_halfway(self):
        self.assertEqual(day_moves.fit(self.span(10 * 60), self.span(10 * 60 + 30), None), 10 * 60 + 15)
        self.assertEqual(day_moves.fit(self.span(10 * 60), self.span(10 * 60), None), 10 * 60)

    def test_within_the_day(self):
        self.assertEqual(day_moves.fit(self.span(23 * 60 + 30), None, None), 23 * 60 + 55)
        self.assertIsNone(day_moves.fit(None, None, 60))


class DayMoveTests(TestCase):
    """Picking up an activity, or the hotel you arrive at, and dropping it elsewhere in the day (manage:day_move)."""

    def setUp(self):
        self.trip, self.places = sample_trip()
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.client.cookies["planner_look"] = "new"
        self.day1 = self.trip.days.get(date=date(2027, 1, 1))
        self.url = reverse("manage:day_move", args=[self.trip.pk, "2027-01-01"])
        self.flight = Leg.objects.get(number="CX156")
        self.walk = Item.objects.get(title="Harbour walk")   # 19:00
        self.lunch = Item.objects.create(day=self.day1, title="Dim sum", start_time=time(11, 0), end_time=time(12, 30))
        self.stay = Stay.objects.get()
        Stay.objects.filter(pk=self.stay.pk).update(check_in_time=time(15, 0))

    def order(self):
        day = next(d for d in presenters.planner_days(self.trip) if d["date"] == date(2027, 1, 1))
        return [event["key"] for event in day["events"]]

    def post(self, body):
        return self.client.post(self.url, json.dumps(body), content_type="application/json")

    def test_the_grips(self):
        page = self.client.get(reverse("manage:trip", args=[self.trip.pk])).content.decode()
        self.assertIn(f'data-key="item:{self.walk.pk}" data-movable', page)
        self.assertIn(f'data-key="stay:{self.stay.pk}" data-movable', page)
        self.assertIn(f'data-key="leg:{self.flight.pk}">', page)   # journeys keep their times: no grip
        self.assertIn(f'data-move-url="{self.url}"', page)
        self.assertIn("js/day-moves.js", page)

    def test_an_activity_takes_a_time_that_fits(self):
        self.assertEqual(self.order(), [f"leg:{self.flight.pk}", f"item:{self.lunch.pk}", f"stay:{self.stay.pk}", f"item:{self.walk.pk}"])
        # The walk, dropped just after the flight (lands 07:20): it starts then.
        answer = self.post({"moved": f"item:{self.walk.pk}", "order": [f"leg:{self.flight.pk}", f"item:{self.walk.pk}", f"item:{self.lunch.pk}", f"stay:{self.stay.pk}"]})
        self.assertEqual(answer.status_code, 200)
        data = answer.json()
        self.assertEqual(data["time"], "07:20")
        self.assertEqual(data["undo"], {"start": "19:00", "end": None})
        self.assertEqual(Item.objects.get(pk=self.walk.pk).start_time, time(7, 20))
        self.assertIn(f'data-key="item:{self.walk.pk}"', data["plan"])
        self.assertIn('id="day-1"', data["row"])
        self.assertEqual(self.order()[1], f"item:{self.walk.pk}")
        # Dim sum (an hour and a half), dropped last, after the hotel (15:00, no end): an hour later, its length kept.
        data = self.post({"moved": f"item:{self.lunch.pk}", "order": [f"leg:{self.flight.pk}", f"item:{self.walk.pk}", f"stay:{self.stay.pk}", f"item:{self.lunch.pk}"]}).json()
        lunch = Item.objects.get(pk=self.lunch.pk)
        self.assertEqual((lunch.start_time, lunch.end_time, lunch.block), (time(16, 0), time(17, 30), "afternoon"))   # its length kept
        self.assertEqual(data["time"], "16:00")

    def test_undo(self):
        data = self.post({"moved": f"item:{self.walk.pk}", "order": [f"leg:{self.flight.pk}", f"item:{self.walk.pk}", f"item:{self.lunch.pk}", f"stay:{self.stay.pk}"]}).json()
        back = self.post({"moved": f"item:{self.walk.pk}", "undo": data["undo"]})
        self.assertTrue(back.json()["undone"])
        self.assertEqual(Item.objects.get(pk=self.walk.pk).start_time, time(19, 0))

    def test_the_hotel_moves_by_its_arrival(self):
        data = self.post({"moved": f"stay:{self.stay.pk}", "order": [f"leg:{self.flight.pk}", f"stay:{self.stay.pk}", f"item:{self.lunch.pk}", f"item:{self.walk.pk}"]}).json()
        stay = Stay.objects.get(pk=self.stay.pk)
        self.assertEqual((stay.arrival_time, stay.check_in_time), (time(7, 20), time(15, 0)))   # bags in after landing; check-in as booked
        self.assertEqual(data["undo"], {"arrival": None})
        self.assertIn("Back to check-in time", data["plan"])
        self.post({"moved": f"stay:{self.stay.pk}", "undo": {"arrival": None}})   # Back to check-in time
        self.assertIsNone(Stay.objects.get(pk=self.stay.pk).arrival_time)

    def test_journeys_dont_move(self):
        self.assertEqual(self.post({"moved": f"leg:{self.flight.pk}", "order": self.order()}).status_code, 400)

    def test_a_page_out_of_date(self):
        stale = self.post({"moved": f"item:{self.walk.pk}", "order": [f"item:{self.walk.pk}", f"leg:{self.flight.pk}"]})
        self.assertEqual(stale.status_code, 409)
        self.assertTrue(stale.json()["stale"])
        self.assertIn("data-day-plan", stale.json()["plan"])
        self.assertEqual(Item.objects.get(pk=self.walk.pk).start_time, time(19, 0))

    def test_only_this_days_plans_and_your_own_trips(self):
        other = Item.objects.get(title="Hidden plan")   # day 2
        self.assertEqual(self.post({"moved": f"item:{other.pk}", "order": self.order() + [f"item:{other.pk}"]}).status_code, 409)
        theirs, _ = sample_trip_for(get_user_model().objects.create_user("someone", "someone@example.com", "x"))
        item = Item.objects.filter(day__trip=theirs).first()
        url = reverse("manage:day_move", args=[theirs.pk, "2027-01-01"])
        self.assertEqual(self.client.post(url, json.dumps({"moved": f"item:{item.pk}", "order": []}), content_type="application/json").status_code, 404)
        self.assertEqual(self.client.get(self.url).status_code, 405)


def sample_trip_for(owner):
    trip = Trip.objects.create(title="Theirs", slug="theirs", start_date=date(2027, 1, 1), end_date=date(2027, 1, 1), owner=owner)
    day = trip.days.get_or_create(date=date(2027, 1, 1))[0]
    Item.objects.create(day=day, title="Their plan", start_time=time(9, 0))
    return trip, day


class DayTitleTests(TestCase):
    """A day's title: its location by default, or one typed in (Aaron, 5 Dec 2026)."""

    def setUp(self):
        self.trip, self.places = sample_trip()
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.client.cookies["planner_look"] = "new"
        self.day1 = self.trip.days.get(date=date(2027, 1, 1))
        self.url = reverse("manage:day_title", args=[self.trip.pk, "2027-01-01"])

    def title(self):
        return next(d for d in presenters.planner_days(self.trip) if d["number"] == 1)["title"]

    def test_the_location_by_default_even_with_an_old_summary(self):
        self.assertEqual(self.day1.title, "Fly to Hong Kong")   # the old public summary isn't the title
        self.assertEqual(self.title(), "Hong Kong")

    def test_typed_in_from_the_panel(self):
        Item.objects.create(day=self.day1, title="Lantau Island", all_day=True)
        data = self.client.post(self.url, json.dumps({"title": "  Arrival   day "}), content_type="application/json").json()
        self.assertEqual(data["title"], "Arrival day")
        self.assertEqual(self.title(), "Arrival day")   # over the all-day activity too
        self.assertIn("Arrival day", data["row"])
        self.assertIn("Use the location", data["plan"])
        self.assertIn("Fri 1 Jan · Day 1 · Arrival day", [label for _v, label in ItemForm(trip=self.trip).fields["day"].choices])
        self.client.post(self.url, json.dumps({"title": ""}), content_type="application/json")
        self.assertEqual(self.title(), "Lantau Island")   # back to what it was

    def test_the_pencil_is_in_the_panel_and_the_field_on_the_days_page(self):
        page = self.client.get(reverse("manage:trip", args=[self.trip.pk])).content.decode()
        self.assertIn(f'data-title-url="{self.url}"', page)
        self.assertContains(self.client.get(reverse("manage:day", args=[self.trip.pk, "2027-01-01"])), 'name="custom_title"')

    def test_visitors_see_it_on_the_calendar(self):
        type(self.day1).objects.filter(pk=self.day1.pk).update(custom_title="Arrival day")
        self.assertContains(self.client.get(reverse("journeys:dates", args=[self.trip.slug])), "Arrival day")

    def test_only_your_trips_and_only_by_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        other = Trip.objects.create(title="Theirs", slug="theirs", start_date=date(2027, 1, 1), end_date=date(2027, 1, 1),
                                    owner=get_user_model().objects.create_user("someone", "someone@example.com", "x"))
        other.days.get_or_create(date=date(2027, 1, 1))
        url = reverse("manage:day_title", args=[other.pk, "2027-01-01"])
        self.assertEqual(self.client.post(url, json.dumps({"title": "x"}), content_type="application/json").status_code, 404)
