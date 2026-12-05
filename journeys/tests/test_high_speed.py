"""Every high-speed train in red (Aaron, 5 Dec 2026): a G, D or C train, or one ticked as high-speed without a number."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from journeys.models import Leg

from .factories import sample_trip


class HighSpeedTests(TestCase):
    def setUp(self):
        self.trip, self.places = sample_trip()

    def test_ticked_without_a_number(self):
        leg = Leg.objects.create(trip=self.trip, mode=Leg.Mode.TRAIN, origin=self.places["xkl"], destination=self.places["szn"], depart_date=date(2027, 1, 3))
        self.assertEqual((leg.is_high_speed, leg.mode_class), (False, "train"))
        leg.high_speed = True
        self.assertEqual((leg.is_high_speed, leg.mode_class, leg.mode_label), (True, "hsr", "High-speed train"))
        leg.mode = Leg.Mode.BUS   # only trains
        self.assertFalse(leg.is_high_speed)

    def test_the_transport_form_has_it(self):
        self.client.force_login(get_user_model().objects.create_superuser("aaron", "aaron@example.com", None))
        self.assertContains(self.client.get(reverse("manage:leg_create", args=[self.trip.pk])), 'name="high_speed"')
