"""The Calendar page (Aaron, 5 Dec 2026): each month of the trip as a grid with a dot on each date for each kind of plan
visible on the itinerary that day; a date opens its day panel (New look) or its plans in a list (Original). Planners
have it next to Itinerary; visitors too, with the visitor rules, except on a trip that hides its dates."""

from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from journeys import presenters
from journeys.models import Item, Leg, Stay, Trip

from .factories import sample_trip


class CalendarMonthsTests(TestCase):
    def setUp(self):
        self.trip, self.places = sample_trip()

    def cells(self, days):
        return {c["date"]: c for month in presenters.calendar_months(days) for week in month["weeks"] for c in week if c["in_month"]}

    def test_a_grid_a_month_monday_first(self):
        months = presenters.calendar_months(presenters.planner_days(self.trip))
        self.assertEqual([m["first"] for m in months], [date(2027, 1, 1)])
        first_week = months[0]["weeks"][0]
        self.assertEqual(first_week[0]["date"], date(2026, 12, 28))   # a Monday
        self.assertFalse(first_week[0]["in_month"])
        self.assertEqual(first_week[4]["date"], date(2027, 1, 1))   # Friday
        self.assertTrue(all(len(week) == 7 for week in months[0]["weeks"]))

    def test_a_dot_for_each_kind_of_plan(self):
        Stay.objects.update(check_in_time=time(15, 0))
        cells = self.cells(presenters.planner_days(self.trip))
        self.assertEqual(cells[date(2027, 1, 1)]["kinds"], ["flight", "item", "stay"])   # the flight, the harbour walk, checking in
        self.assertEqual(cells[date(2027, 1, 1)]["said"], "1 flight, 1 activity, 1 check-in or out")
        self.assertEqual(cells[date(2027, 1, 2)]["kinds"], ["hsr", "stay"])   # the G388, a high-speed train, in red; the hidden plan isn't on it
        self.assertEqual(cells[date(2027, 1, 3)]["kinds"], [])
        self.assertIsNone(cells[date(2027, 1, 4)]["day"])   # after the trip

    def test_hidden_plans_are_not_counted(self):
        Leg.objects.filter(number="G388").update(visible=False)
        Stay.objects.update(visible=False)
        cells = self.cells(presenters.planner_days(self.trip))
        self.assertEqual(cells[date(2027, 1, 2)]["kinds"], [])


class PlannerCalendarTests(TestCase):
    def setUp(self):
        self.trip, self.places = sample_trip()
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.url = reverse("manage:calendar", args=[self.trip.pk])

    def test_next_to_itinerary_in_both_looks(self):
        for look in ("new", "original"):
            self.client.cookies["planner_look"] = look
            page = self.client.get(reverse("manage:trip", args=[self.trip.pk])).content.decode()
            self.assertIn(f'href="{self.url}"', page)
            self.assertLess(page.index(">Itinerary<"), page.index(f'href="{self.url}"'))

    def test_new_look_dates_open_the_day_panel(self):
        self.client.cookies["planner_look"] = "new"
        page = self.client.get(self.url).content.decode()
        self.assertIn('id="cal-day-1" data-open-day="1"', page)
        self.assertIn("January 2027", page)
        self.assertIn('class="cal-dot cal-dot--flight"', page)
        self.assertIn(f'data-trip-url="{self.url}"', page)   # a form done, back to the Calendar
        self.assertIn('data-day-plan="1"', page)
        self.assertIn("SECRET-HOTEL", page)   # the planner sees the hotel
        self.assertIn("js/day-moves.js", page)
        self.assertContains(self.client.get(self.url + "?day=2"), 'data-open="2"')

    def test_original_look_lists_the_dates_with_plans(self):
        self.client.cookies["planner_look"] = "original"
        page = self.client.get(self.url).content.decode()
        self.assertIn('href="#cal-1"', page)
        self.assertIn('id="cal-1"', page)
        self.assertNotIn('id="cal-3"', page)   # nothing planned on day 3
        self.assertIn(reverse("manage:day", args=[self.trip.pk, "2027-01-03"]), page)   # its own page instead
        self.assertIn("CX156", page)

    def test_only_your_trips(self):
        other = Trip.objects.create(title="Theirs", slug="theirs", start_date=date(2027, 1, 1), end_date=date(2027, 1, 2),
                                    owner=get_user_model().objects.create_user("someone", "someone@example.com", "x"))
        self.assertEqual(self.client.get(reverse("manage:calendar", args=[other.pk])).status_code, 404)


class VisitorCalendarTests(TestCase):
    def setUp(self):
        self.trip, self.places = sample_trip()
        Stay.objects.update(check_in_time=time(15, 0))
        self.url = reverse("journeys:dates", args=[self.trip.slug])

    def test_in_both_looks_without_hotel_names_or_numbers(self):
        for look in ("new", "original"):
            self.client.cookies["planner_look"] = look
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 200)
            page = response.content.decode()
            for secret in ("SECRET-HOTEL", "CX156", "G388", "SECRET-ITEM-NOTE", "SECRETREF1", "Hidden plan"):
                self.assertNotIn(secret, page, f"{look}: {secret}")
            self.assertIn("Hong Kong", page)   # the hotel's city instead
            self.assertIn("~01:00", page)   # the flight at 00:50, to the nearest hour
            self.assertIn("~07:30", page)   # the train at 07:20, to the quarter hour
            self.assertIn("Harbour walk", page)
            self.assertIn(f'href="{self.url}"', self.client.get(reverse("journeys:trip", args=[self.trip.slug])).content.decode())

    def test_new_look_panel_is_read_only(self):
        self.client.cookies["planner_look"] = "new"
        page = self.client.get(self.url).content.decode()
        self.assertIn('data-open-day="1"', page)
        self.assertIn('data-day-plan="1"', page)
        self.assertNotIn("data-panel-form", page)
        self.assertNotIn("data-grip", page)
        self.assertNotIn("/manage/", page.split('id="day-panel"')[1])

    def test_the_secret_link_sees_everything(self):
        page = self.client.get(reverse("journeys:shared_dates", args=[self.trip.share_token])).content.decode()
        self.assertIn("SECRET-HOTEL", page)
        self.assertIn("CX156", page)

    def test_not_for_a_trip_that_hides_its_dates(self):
        Trip.objects.filter(pk=self.trip.pk).update(hide_dates=True)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertNotIn(self.url, self.client.get(reverse("journeys:trip", args=[self.trip.slug])).content.decode())
        self.assertEqual(self.client.get(reverse("journeys:shared_dates", args=[self.trip.share_token])).status_code, 200)

    def test_not_for_a_private_trip(self):
        Trip.objects.filter(pk=self.trip.pk).update(visibility=Trip.Visibility.PRIVATE)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_visible_only(self):
        Item.objects.filter(title="Harbour walk").update(visible=False)
        self.assertNotIn("Harbour walk", self.client.get(self.url).content.decode())


class HighSpeedTests(TestCase):
    """Every high-speed train in red (Aaron, 5 Dec 2026): a G, D or C train, or one ticked as high-speed without a number."""

    def setUp(self):
        self.trip, self.places = sample_trip()

    def test_ticked_without_a_number(self):
        leg = Leg.objects.create(trip=self.trip, mode=Leg.Mode.TRAIN, origin=self.places["xkl"], destination=self.places["szn"], depart_date=date(2027, 1, 3))
        self.assertEqual((leg.is_high_speed, leg.mode_class), (False, "train"))
        leg.high_speed = True
        self.assertEqual((leg.is_high_speed, leg.mode_class, leg.mode_label), (True, "hsr", "High-speed train"))
        leg.mode = Leg.Mode.BUS   # only trains
        self.assertFalse(leg.is_high_speed)

    def test_a_red_dot_on_the_calendar(self):
        Leg.objects.create(trip=self.trip, mode=Leg.Mode.TRAIN, origin=self.places["xkl"], destination=self.places["szn"],
                           depart_date=date(2027, 1, 3), high_speed=True)
        cells = {c["date"]: c for month in presenters.calendar_months(presenters.planner_days(self.trip)) for week in month["weeks"] for c in week}
        self.assertEqual(cells[date(2027, 1, 3)]["kinds"], ["hsr"])
        self.assertEqual(cells[date(2027, 1, 3)]["said"], "1 high-speed train")

    def test_the_transport_form_has_it(self):
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.assertContains(self.client.get(reverse("manage:leg_create", args=[self.trip.pk])), 'name="high_speed"')
