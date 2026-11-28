"""A trip's own address for booking emails (Trip.email_name; journeys/inbound.py): china@<TRIP_EMAIL_DOMAIN> files what the
people planning the trip forward there under that trip, in the bookings inbox (Aaron, 29 Nov 2026)."""

from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from journeys.models import BookingImport, CoOrganiser, Trip, clean_email_name, email_name_for

from .test_hub import KEY
from .test_hub import hub as hub_headers

DOMAIN = "trip-planner.example.test"
TOKEN = "inbound-token-123"


EMAILS = {1: "ann@example.test", 2: "ben@example.test", 3: "cy@example.test"}


def hub(n):
    """The Hub's headers for person n, with their own email address (the Hub keeps the planner's copy up to date)."""
    return hub_headers(n, email=EMAILS[n])


def email_from(sender, to=f"china@{DOMAIN}", subject="Hotel booked", body="Booking at Grand Hotel, booking number ABC123"):
    return (f"From: {sender}\r\nTo: {to}\r\nSubject: {subject}\r\nMessage-ID: <1@example.test>\r\n"
            f"Content-Type: text/plain; charset=utf-8\r\n\r\n{body}\r\n").encode()


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY, INBOUND_EMAIL_TOKEN=TOKEN, INBOUND_ALLOWED_SENDERS=[], TRIP_EMAIL_DOMAIN=DOMAIN)
class TripEmailTests(TestCase):
    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        User = get_user_model()
        self.ann = User.objects.create(username="hub-1", first_name="Ann", email="ann@example.test")
        self.ben = User.objects.create(username="hub-2", first_name="Ben", email="ben@example.test")
        self.cy = User.objects.create(username="hub-3", first_name="Cy", email="cy@example.test")
        self.china = Trip.objects.create(title="China 2027", slug="china-2027", start_date=date(2027, 5, 1), end_date=date(2027, 5, 9),
                                         owner=self.ann, email_name="china")
        CoOrganiser.objects.create(trip=self.china, user=self.ben)
        self.japan = Trip.objects.create(title="Japan 2027", slug="japan-2027", start_date=date(2027, 9, 1), end_date=date(2027, 9, 9), owner=self.cy)
        self.url = reverse("inbound_email", args=[TOKEN])

    def deliver(self, raw, to=f"china@{DOMAIN}", verified="yes"):
        headers = {"X-Envelope-To": to, "Accept": "application/json"}
        if verified is not None:
            headers["X-Hub-Mail-Verified"] = verified
        response = self.client.post(self.url, raw, content_type="message/rfc822", headers=headers)
        self.assertEqual(response.status_code, 200)
        return response.json()["result"]

    def settings_form(self, trip, by, name):
        data = {"title": trip.title, "slug": trip.slug, "start_date": trip.start_date, "end_date": trip.end_date,
                "visibility": "private", "train_ticket_window": 15, "email_name": name,
                "travellers-TOTAL_FORMS": 0, "travellers-INITIAL_FORMS": 0}
        return self.client.post(reverse("manage:trip_settings", args=[trip.pk]), data, headers=hub(by))

    # ---------- the address ----------

    def test_a_trip_gets_the_address_typed_in_its_settings(self):
        page = self.client.get(reverse("manage:trip_settings", args=[self.japan.pk]), headers=hub(3)).content.decode()
        self.assertIn('name="email_name"', page)
        self.assertIn(f"@{DOMAIN}", page)
        self.assertIn('placeholder="japan"', page, "the first word of the title is the suggestion")
        self.assertEqual(self.settings_form(self.japan, 3, "  Japan-Trip ").status_code, 302)
        self.japan.refresh_from_db()
        self.assertEqual(self.japan.email_address(), f"japan-trip@{DOMAIN}")
        self.assertContains(self.client.get(reverse("manage:trip", args=[self.japan.pk]), headers=hub(3)), f"japan-trip@{DOMAIN}")
        self.assertEqual(self.settings_form(self.japan, 3, "").status_code, 302)
        self.japan.refresh_from_db()
        self.assertIsNone(self.japan.email_name, "an empty box takes the address away")

    def test_an_address_belongs_to_one_trip_and_is_checked(self):
        response = self.settings_form(self.japan, 3, "China")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already another trip")
        for bad in ("-x", "a b", "x" * 41, "postmaster", "ümlaut"):
            with self.assertRaises(ValidationError, msg=bad):
                clean_email_name(bad)
        self.assertEqual(clean_email_name("China@" + DOMAIN), "china")
        self.assertEqual((email_name_for("China 2027"), email_name_for("2027 Korea and Japan"), email_name_for("Admin trip")), ("china", "korea", ""), "never a name the mail system keeps")

    def test_without_a_mail_domain_there_are_no_addresses(self):
        with override_settings(TRIP_EMAIL_DOMAIN=""):
            self.assertNotContains(self.client.get(reverse("manage:trip_settings", args=[self.china.pk]), headers=hub(1)), 'name="email_name"')
            self.assertEqual(self.china.email_address(), "")
            self.assertIsNone(Trip.for_email(f"china@{DOMAIN}"))

    # ---------- email sent to it ----------

    def test_the_mail_service_can_ask_whether_a_trip_has_an_address(self):
        ask = lambda to: self.client.get(self.url, {"to": to}).json()["trip"]  # noqa: E731
        self.assertTrue(ask(f"china@{DOMAIN}"))
        self.assertTrue(ask(f"China+hotels@{DOMAIN.upper()}"), "case and +anything do not matter")
        self.assertFalse(ask(f"chian@{DOMAIN}"))
        self.assertFalse(ask("china@elsewhere.example.test"))
        self.assertEqual(self.client.get(reverse("inbound_email", args=["wrong"]), {"to": f"china@{DOMAIN}"}).status_code, 404)

    def test_what_someone_planning_the_trip_forwards_waits_under_that_trip(self):
        self.assertEqual(self.deliver(email_from("Ben <BEN@example.test>")), "ok")
        record = BookingImport.objects.get(subject="Hotel booked")
        self.assertEqual((record.trip, record.owner, record.source, record.status), (self.china, self.ben, "email", "new"))
        self.assertIn("ABC123", record.text)
        for n in (1, 2):   # in the inbox of everyone planning it
            self.assertContains(self.client.get(reverse("manage:imports"), headers=hub(n)), "Hotel booked")
        self.assertNotContains(self.client.get(reverse("manage:imports"), headers=hub(3)), "Hotel booked")
        self.assertContains(self.client.get(reverse("manage:trip", args=[self.china.pk]), headers=hub(1)), "1 waiting")
        self.assertEqual(self.deliver(email_from("Ann <ann@example.test>", subject="Train"), to=f"china+trains@{DOMAIN}"), "ok")
        self.assertEqual(BookingImport.objects.get(subject="Train").trip, self.china)

    def test_without_the_envelope_the_emails_own_to_line_is_used(self):
        response = self.client.post(self.url, email_from("ann@example.test", to=f"Our China trip <china@{DOMAIN}>"), content_type="message/rfc822")
        self.assertEqual(response.content, b"ok")
        self.assertEqual(BookingImport.objects.get().trip, self.china)

    def test_nobody_else_can_put_bookings_into_a_trip(self):
        self.assertEqual(self.deliver(email_from("Cy <cy@example.test>")), "not_allowed", "Cy has the planner, but does not plan this trip")
        self.assertEqual(self.deliver(email_from("stranger@example.net")), "not_allowed")
        self.assertEqual(self.deliver(email_from("ann@example.test"), verified="no"), "unverified", "the mail service could not confirm the sender")
        self.assertEqual(self.deliver(email_from("ann@example.test"), to=f"chian@{DOMAIN}"), "no_trip")
        self.assertFalse(BookingImport.objects.exists())
        answer = self.client.post(self.url, email_from("stranger@example.net"), content_type="message/rfc822",
                                  headers={"X-Envelope-To": f"china@{DOMAIN}"})
        self.assertEqual(answer.content, b"ignored", "in plain text, a turned-away email looks accepted")

    def test_someone_who_stops_planning_it_can_no_longer_send_to_it(self):
        self.china.leave(self.ben)
        self.assertEqual(self.deliver(email_from("ben@example.test")), "not_allowed")

    def test_the_planners_one_receiving_address_still_works_as_before(self):
        self.assertEqual(self.client.post(self.url, {"from": "Ben <ben@example.test>", "subject": "Old way", "body-plain": "Booking at Grand Hotel"}).content, b"ok")
        self.assertEqual(BookingImport.objects.get(subject="Old way").owner, self.ben)
