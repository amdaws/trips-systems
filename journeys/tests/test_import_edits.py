"""Editing a booking under review in the Bookings inbox (Aaron, 5 Dec 2026): every detail read from the confirmation can
be typed over or filled in, the amount too, and what it is (a stay, an activity, transport) changed; what was typed is
kept on the booking and used when it is added."""

from datetime import date, time
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from journeys.models import BookingImport, BudgetItem, Day, Leg, Place, Trip

from .test_booking_sites import KLOOK_TRANSFER


class ImportEditTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.trip = Trip.objects.create(title="Australia", slug="oz", start_date=date(2027, 1, 4), end_date=date(2027, 1, 10))
        for offset in range(7):
            Day.objects.create(trip=self.trip, date=date(2027, 1, 4 + offset))
        airport = Place.objects.create(kind=Place.Kind.AIRPORT, name="Sydney Airport", lat=-33.94, lon=151.18, tz="Australia/Sydney")
        hotel = Place.objects.create(kind=Place.Kind.HOTEL, name="The Langham Sydney", lat=-33.86, lon=151.20, tz="Australia/Sydney")
        self.leg = Leg.objects.create(trip=self.trip, mode=Leg.Mode.CAR, origin=airport, destination=hotel, depart_date=date(2027, 1, 5))
        self.record = BookingImport.objects.create(trip=self.trip, source=BookingImport.Source.PASTE, text=KLOOK_TRANSFER)
        self.url = reverse("manage:import_review", args=[self.record.pk])

    def post(self, **data):
        return self.client.post(self.url, data, follow=True)

    def test_every_detail_is_a_box_with_what_was_read(self):
        page = self.client.get(self.url).content.decode()
        self.assertIn('name="value_booking_ref" value="KL87654321"', page)
        self.assertIn('type="date" name="value_activity_date" value="2027-01-05"', page)
        self.assertIn('name="value_start_time" value="07:30"', page)
        self.assertIn('name="value_pickup" value="Sydney Airport International Terminal T1"', page)
        self.assertIn('name="value_amount" value="89.00"', page)
        self.assertIn('value="save">Save changes', page)
        self.assertIn('<option value="transfer" selected>Transport</option>', page)

    def test_typed_over_and_added(self):
        with mock.patch("journeys.manage_views.routing.refresh_path"):
            self.post(action="apply", trip=self.trip.pk, target=self.leg.pk, fields=["booking_ref", "start_time"], budget="1",
                      value_booking_ref="KL-CHANGED", value_start_time="0845", value_amount="120", value_currency="aud")
        self.leg.refresh_from_db()
        self.assertEqual((self.leg.booking_ref, self.leg.depart_time), ("KL-CHANGED", time(8, 45)))
        line = BudgetItem.objects.get()
        self.assertEqual((line.actual, line.actual_currency), (Decimal("120.00"), "AUD"))
        self.assertEqual(BookingImport.objects.get(pk=self.record.pk).status, BookingImport.Status.APPLIED)

    def test_save_changes_keeps_them_and_shows_what_was_read(self):
        page = self.post(action="save", value_pickup="Sydney Airport T1", value_dropoff="The Langham").content.decode()
        self.assertIn("Saved your changes.", page)
        self.assertEqual(BookingImport.objects.get(pk=self.record.pk).edits["pickup"], "Sydney Airport T1")
        self.assertIn('name="value_pickup" value="Sydney Airport T1"', page)
        self.assertIn("Changed by you · read as: Sydney Airport International Terminal T1", page)
        self.assertEqual(BookingImport.objects.get(pk=self.record.pk).status, BookingImport.Status.NEW)

    def test_a_detail_that_wasnt_read_can_be_typed_in(self):
        BookingImport.objects.filter(pk=self.record.pk).update(text=KLOOK_TRANSFER.replace("Pick-up time: 07:30\n", ""))
        self.assertIn('placeholder="HH:MM" name="value_start_time" value=""', self.client.get(self.url).content.decode())
        with mock.patch("journeys.manage_views.routing.refresh_path"):
            self.post(action="apply", trip=self.trip.pk, target=self.leg.pk, fields=["start_time"], value_start_time="9:05")
        self.leg.refresh_from_db()
        self.assertEqual(self.leg.depart_time, time(9, 5))

    def test_what_doesnt_make_sense_is_said_and_nothing_is_added(self):
        page = self.post(action="apply", trip=self.trip.pk, target=self.leg.pk, fields=["start_time"], value_start_time="half past",
                         value_activity_date="someday", value_amount="lots").content.decode()
        for words in ("Departure time: give a 24-hour time", "Departure date: give a date", "Amount paid: give an amount"):
            self.assertIn(words, page)
        self.assertEqual(BookingImport.objects.get(pk=self.record.pk).status, BookingImport.Status.NEW)
        self.leg.refresh_from_db()
        self.assertIsNone(self.leg.depart_time)

    def test_say_what_it_is(self):
        page = self.post(action="retrip", trip=self.trip.pk, kind="stay").content.decode()
        self.assertEqual(BookingImport.objects.get(pk=self.record.pk).edits["kind"], "stay")
        self.assertIn("Which stay is this?", page)
        self.assertIn('name="value_check_in_date"', page)
        page = self.post(action="retrip", trip=self.trip.pk, kind="activity").content.decode()
        self.assertIn("Which activity is this?", page)
        self.assertIn('name="value_meeting_point"', page)

    def test_only_your_own(self):
        someone = get_user_model().objects.create_superuser("someone", "someone@example.com", None)
        self.client.force_login(someone)
        BookingImport.objects.filter(pk=self.record.pk).update(owner=get_user_model().objects.get(username="aaron"), trip=None)
        self.assertEqual(self.client.post(self.url, {"action": "save", "value_pickup": "x"}).status_code, 404)
