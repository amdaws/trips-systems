"""Dismissing bookings waiting for review straight from the Bookings inbox (Aaron, 5 Dec 2026): one by its own button, or
several ticked; they go to Recently handled as Dismissed, where Put back returns them."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from journeys.models import BookingImport

from .factories import sample_trip


class InboxDismissTests(TestCase):
    def setUp(self):
        self.trip, _ = sample_trip()
        self.me = get_user_model().objects.create_superuser("aaron", "aaron@example.com", None)
        self.client.force_login(self.me)
        make = lambda subject, **extra: BookingImport.objects.create(owner=self.me, trip=self.trip, subject=subject, text="x", **extra)  # noqa: E731
        self.first, self.second, self.third = make("Train to Guilin"), make("Hotel in Chengdu"), make("Li River cruise")
        self.added = make("Flight home", status=BookingImport.Status.APPLIED)
        self.url = reverse("manage:imports_dismiss")

    def status(self, record):
        return BookingImport.objects.get(pk=record.pk).status

    def test_each_waiting_booking_has_dismiss_and_a_tick_box(self):
        page = self.client.get(reverse("manage:imports")).content.decode()
        self.assertIn(f'name="only" value="{self.first.pk}"', page)
        self.assertIn(f'name="imports" value="{self.first.pk}" data-bulk-item', page)
        self.assertIn(f'action="{self.url}" class="bulk-bar" data-bulk-bar', page)
        self.assertNotIn(f'value="{self.added.pk}"', page)   # added to a trip already: nothing to dismiss

    def test_one_alone_needs_no_tick_boxes(self):
        BookingImport.objects.exclude(pk=self.first.pk).delete()
        page = self.client.get(reverse("manage:imports")).content.decode()
        self.assertIn(f'name="only" value="{self.first.pk}"', page)
        self.assertNotIn("data-bulk-item", page)

    def test_dismiss_one(self):
        response = self.client.post(self.url, {"only": self.first.pk, "imports": [self.second.pk]}, follow=True)
        self.assertEqual((self.status(self.first), self.status(self.second)), ("dismissed", "new"))   # just that one
        self.assertContains(response, "Dismissed Train to Guilin.")
        self.assertContains(response, reverse("manage:import_restore", args=[self.first.pk]))   # Put back, under Recently handled

    def test_dismiss_several(self):
        response = self.client.post(self.url, {"imports": [self.first.pk, self.third.pk, self.added.pk]}, follow=True)
        self.assertEqual([self.status(r) for r in (self.first, self.second, self.third, self.added)], ["dismissed", "new", "dismissed", "applied"])
        self.assertContains(response, "Dismissed 2 bookings.")

    def test_put_back(self):
        self.client.post(self.url, {"only": self.first.pk})
        response = self.client.post(reverse("manage:import_restore", args=[self.first.pk]), follow=True)
        self.assertEqual(self.status(self.first), "new")
        self.assertContains(response, "Put Train to Guilin back in Waiting for review.")
        self.assertEqual(self.client.post(reverse("manage:import_restore", args=[self.added.pk])).status_code, 404)   # only dismissed ones

    def test_only_your_own(self):
        someone = get_user_model().objects.create_user("someone", "someone@example.com", "x")
        theirs = BookingImport.objects.create(owner=someone, subject="Theirs", text="x")
        self.client.post(self.url, {"only": theirs.pk})
        self.assertEqual(self.status(theirs), "new")
        self.client.force_login(someone)
        self.client.post(reverse("manage:import_restore", args=[self.first.pk]))
        self.assertEqual(self.status(self.first), "new")

    def test_only_by_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
