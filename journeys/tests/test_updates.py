"""The daily email of a trip's changes to the people planning it (journeys/updates.py; Aaron, 7 Dec 2026)."""

from datetime import date, datetime, time, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from journeys import changes, updates
from journeys.models import CoOrganiser, Item, Leg, Stay, Trip, TripChange, TripEmailChoice

from .factories import sample_trip
from .test_co_organisers import PEOPLE, trip_data, who
from .test_hub import KEY

BNE = ZoneInfo("Australia/Brisbane")


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=BNE)


@override_settings(SITE_ORIGIN="https://hub.example.test", TRIP_UPDATES_HOUR=7)
class WhatChangedTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.ann = User.objects.create(username="ann", first_name="Ann", email="ann@example.test")
        self.ben = User.objects.create(username="ben", first_name="Ben", email="ben@example.test")
        self.trip, self.places = sample_trip(owner=self.ann)
        CoOrganiser.objects.create(trip=self.trip, user=self.ben, added_by=self.ann)
        self.train = Leg.objects.get(number="G388")
        self.walk = Item.objects.get(title="Harbour walk")
        TripChange.objects.update(created_at=timezone.now() - timedelta(days=40))   # making the trip isn't news any more
        self.since = timezone.now() - timedelta(days=1)

    def entries(self):
        return updates.collect(self.trip, self.since, timezone.now())

    def by_action(self):
        return {(e.action, e.title) for e in self.entries()}

    def test_added_changed_and_removed_each_read_as_one_line(self):
        self.train.depart_time, self.train.arrive_time, self.train.seat_class = time(8, 5), time(8, 30), "Second"
        self.train.save()
        self.train.status = "booked"
        self.train.save()   # changed twice: still one line
        Stay.objects.create(trip=self.trip, label="Shenzhen 1", name="Hotel Ten", city=self.places["shenzhen"],
                            check_in_date=date(2027, 1, 2), check_out_date=date(2027, 1, 3))
        self.walk.delete()
        self.assertEqual(self.by_action(), {("changed", "Hong Kong → Shenzhen"), ("added", "Shenzhen 1"),
                                            ("removed", "Harbour walk")})
        changed = next(e for e in self.entries() if e.action == "changed")
        self.assertEqual(changed.badge, "High-speed train")
        self.assertEqual([(d["label"], d["was"], d["now"]) for d in changed.diffs],
                         [("Times", "07:20–07:44", "08:05–08:30"), ("Class", "", "Second"), ("Status", "Planned", "Booked")])
        added = next(e for e in self.entries() if e.action == "added")
        self.assertEqual((added.badge, added.when), ("Hotel", "Sat 2 Jan – Sun 3 Jan · 1 night"))
        self.assertIn("Hotel Ten", added.facts)
        removed = next(e for e in self.entries() if e.action == "removed")
        self.assertEqual((removed.when, removed.link), ("Fri 1 Jan · 19:00", None))
        self.assertEqual(changed.link, f"https://hub.example.test{reverse('manage:leg_edit', args=[self.trip.pk, self.train.pk])}")

    def test_what_came_and_went_or_changed_back_is_not_news(self):
        brief = Item.objects.create(day=self.walk.day, title="Brief idea")
        brief.delete()
        old = self.train.depart_time
        self.train.depart_time = time(9, 0)
        self.train.save()
        self.train.depart_time = old
        self.train.save()
        self.train.visible = False   # hiding it on the itinerary isn't news either
        self.train.save()
        self.assertEqual(self.entries(), [])

    def test_the_trip_itself(self):
        self.trip.start_date, self.trip.title = date(2026, 12, 31), "Hong Kong and Shenzhen"
        self.trip.save()
        [entry] = self.entries()
        self.assertEqual((entry.action, entry.badge), ("changed", "Trip"))
        self.assertEqual([(d["label"], d["was"], d["now"]) for d in entry.diffs],
                         [("Name", "Test Trip", "Hong Kong and Shenzhen"), ("Dates", "Fri 1 Jan – Sun 3 Jan 2027", "Thu 31 Dec – Sun 3 Jan 2027")])
        urls = {"trip": "/t/", "stays": "/s/", "activities": "/a/"}
        self.assertEqual(changes.recent(self.trip, True, urls), [], "the trip's own details stay out of the Recently updated list")
        self.trip.save(update_fields=["updates_sent_at"])   # the email's own bookkeeping is no change
        self.assertEqual(len(self.entries()), 1)

    def test_who_made_each_change(self):
        token = changes._actor.set(self.ben)
        try:
            self.walk.title = "Harbour walk and dinner"
            self.walk.save()
        finally:
            changes._actor.reset(token)
        self.train.depart_time = time(9, 0)
        self.train.save()   # a background job, say: nobody
        found = {e.title: e.by for e in self.entries()}
        self.assertEqual(found, {"Harbour walk and dinner": "Ben", "Hong Kong → Shenzhen": ""})

    def test_changes_kept_before_the_email_still_read(self):
        """Changes kept before 7 Dec 2026 have no private "before": the detail reads with its new value only."""
        self.train.number = "G390"
        self.train.save()
        change = TripChange.objects.latest("id")
        change.data.pop("was_private")
        change.save()
        [entry] = self.entries()
        self.assertEqual(entry.diffs, [{"label": "Number", "was": None, "now": "G390"}])

    def test_the_email(self):
        self.train.depart_time = time(8, 5)
        self.train.save()
        self.walk.delete()
        message, since, entries = updates.preview(self.trip, timezone.now())
        self.assertEqual(message["subject"], "Test Trip: 1 changed, 1 removed")
        for part in (message["text"], message["html"]):
            self.assertIn("Hong Kong → Shenzhen", part.replace("&rarr;", "→"))
            self.assertIn("Harbour walk", part)
            self.assertIn("07:20–07:44", part)
            self.assertIn("Ann and Ben", part)
        self.assertIn('href="https://hub.example.test' + reverse("manage:trip_settings", args=[self.trip.pk]) + '#emails"', message["html"])
        self.assertEqual(message["unsubscribe"], "https://hub.example.test" + reverse("manage:trip_settings", args=[self.trip.pk]) + "#emails")
        self.assertIn("prefers-color-scheme: dark", message["html"], "dark in the email apps that follow the device")
        self.assertNotIn("&amp;", message["text"])


@override_settings(SITE_ORIGIN="https://hub.example.test", TRIP_UPDATES_HOUR=7)
class SendingTests(TestCase):
    """On the planner's own server: Django's email (in tests, its outbox)."""

    def setUp(self):
        User = get_user_model()
        self.ann = User.objects.create(username="ann", first_name="Ann", email="ann@example.test")
        self.ben = User.objects.create(username="ben", first_name="Ben", email="ben@example.test")
        self.trip, _ = sample_trip(owner=self.ann, email_updates=True)
        CoOrganiser.objects.create(trip=self.trip, user=self.ben, added_by=self.ann)
        TripChange.objects.update(created_at=at(5, 9))
        self.train = Leg.objects.get(number="G388")

    def change(self, when):
        self.train.depart_time = time(self.train.depart_time.hour + 1, 0)
        self.train.save()
        TripChange.objects.filter(pk=TripChange.objects.latest("id").pk).update(created_at=when)

    def test_each_morning_to_everyone_planning_it(self):
        self.trip.updates_sent_at = at(6, 7)
        self.trip.save()
        self.change(at(6, 15))
        self.assertEqual(updates.send_due(at(7, 6, 59)), [], "not before seven")
        [(trip, result)] = updates.send_due(at(7, 7, 1))
        self.assertEqual((result.entries, sorted(u.first_name for u in result.sent)), (1, ["Ann", "Ben"]))
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["ann@example.test", "ben@example.test"])
        self.assertEqual(mail.outbox[0].subject, "Test Trip: 1 changed")
        self.assertEqual(mail.outbox[0].alternatives[0].mimetype, "text/html")
        self.assertIn("List-Unsubscribe", mail.outbox[0].extra_headers)
        self.assertEqual(updates.send_due(at(7, 9)), [], "once a day")
        self.change(at(7, 10))
        [(trip, result)] = updates.send_due(at(8, 7, 2))
        self.assertEqual(result.entries, 1, "the next covers what changed since the last")
        self.assertEqual(len(mail.outbox), 4)

    def test_no_email_without_changes_or_with_it_off(self):
        self.trip.updates_sent_at = at(6, 7)
        self.trip.save()
        [(trip, result)] = updates.send_due(at(7, 7, 1))
        self.assertEqual((result.entries, mail.outbox), (0, []))
        self.change(at(7, 8))
        Trip.objects.filter(pk=self.trip.pk).update(email_updates=False)
        self.assertEqual(updates.send_due(at(8, 7, 1)), [])

    def test_each_person_can_stop_them(self):
        TripEmailChoice.objects.create(trip=self.trip, user=self.ben, updates=False)
        self.assertEqual(updates.recipients(self.trip), [self.ann])
        self.trip.updates_sent_at = at(6, 7)
        self.trip.save()
        self.change(at(6, 15))
        updates.send_due(at(7, 7, 1))
        self.assertEqual([m.to[0] for m in mail.outbox], ["ann@example.test"])

    def test_switching_it_on_starts_from_the_last_morning(self):
        updates.switched_on(self.trip, at(7, 15))
        self.assertEqual(self.trip.updates_sent_at, at(7, 7))
        updates.switched_on(self.trip, at(7, 6))
        self.assertEqual(self.trip.updates_sent_at, at(6, 7))

    def test_a_copy_for_yourself_does_not_count(self):
        self.trip.updates_sent_at = at(6, 7)
        self.trip.save()
        self.change(at(6, 15))
        result = updates.send(self.trip, at(6, 16), only=[self.ben])
        self.assertEqual(([m.to for m in mail.outbox], result.entries), ([["ben@example.test"]], 1))
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.updates_sent_at, at(6, 7), "everyone still gets it in the morning")


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY, SITE_ORIGIN="https://hub.example.test", TRIP_UPDATES_HOUR=7)
class InTheHubTests(TestCase):
    """In the Hub: the Hub sends it, to the people the planner names by their Hub id; and the trip's settings page."""

    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=PEOPLE)
        patcher.start()
        self.addCleanup(patcher.stop)
        User = get_user_model()
        self.ann = User.objects.create(username="hub-1", first_name="Ann", email="ann@example.test")
        self.ben = User.objects.create(username="hub-2", first_name="Ben", email="ben@example.test")
        response = self.client.post(reverse("manage:trip_create"), trip_data("Japan 2027", [2], email_updates="on"), headers=who(1))
        self.assertEqual(response.status_code, 302, response.content[:800])
        self.trip = Trip.objects.get(title="Japan 2027")
        self.settings_url = reverse("manage:trip_settings", args=[self.trip.pk])

    def add_activity(self, by):
        day = self.trip.days.first()
        token = changes._actor.set(by)
        try:
            return Item.objects.create(day=day, title="Tea ceremony", start_time=time(14, 0))
        finally:
            changes._actor.reset(token)

    def test_switched_on_when_made_and_the_hub_sends_it(self):
        self.assertTrue(self.trip.email_updates)
        self.assertIsNotNone(self.trip.updates_sent_at, "the first covers the changes since the last morning")
        self.add_activity(self.ben)
        answer = {"sent": [1, 2], "skipped": [], "email_ready": True}
        with mock.patch("core.hub.send_email", return_value=answer) as send:
            result = updates.send(self.trip)
        self.assertEqual(sorted(u.first_name for u in result.sent), ["Ann", "Ben"])
        (ids, subject, text, html), kw = send.call_args
        self.assertEqual((sorted(ids), subject, kw["kind"]), ([1, 2], "Japan 2027: 1 added", "trip-updates"))
        self.assertIn("Tea ceremony", html)
        self.assertIn("By Ben", text)
        self.assertNotIn("@example.test", html + text, "the planner names people; the Hub has their addresses")

    def test_when_the_hub_cannot_be_asked_it_tries_again(self):
        self.add_activity(self.ann)
        before = self.trip.updates_sent_at
        with mock.patch("core.hub.send_email", return_value=None):
            result = updates.send(self.trip)
        self.assertFalse(result.reachable)
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.updates_sent_at, before)

    def test_the_settings_page(self):
        page = self.client.get(self.settings_url, headers=who(1))
        self.assertContains(page, 'id="emails"')
        self.assertContains(page, "Email a daily summary of changes")
        self.assertContains(page, "Send them to me")
        self.assertContains(page, "Nothing has changed since")
        self.add_activity(self.ben)
        page = self.client.get(self.settings_url, headers=who(1))
        self.assertContains(page, "<strong>1</strong> change since")
        self.assertContains(page, "to Ann and Ben.")
        self.assertContains(page, "Email it to me only")
        preview = self.client.get(reverse("manage:trip_email_preview", args=[self.trip.pk]), headers=who(2))
        self.assertContains(preview, "Japan 2027: 1 added")
        raw = self.client.get(reverse("manage:trip_email_preview", args=[self.trip.pk]) + "?raw=1", headers=who(2))
        self.assertContains(raw, "Tea ceremony")
        self.assertEqual(self.client.get(reverse("manage:trip_email_preview", args=[self.trip.pk]), headers=who(3)).status_code, 404,
                         "only the people planning it")

    def test_stopping_them_for_yourself(self):
        data = trip_data("Japan 2027", email_updates="on", slug=self.trip.slug)
        response = self.client.post(self.settings_url, data, headers=who(2))   # Ben saves without "Send them to me"
        self.assertEqual(response.status_code, 302, response.content[:800])
        self.assertEqual(updates.recipients(self.trip), [self.ann])
        self.assertFalse(self.client.get(self.settings_url, headers=who(2)).context["emails"]["me"].value())
        data["emails-me"] = "on"
        self.client.post(self.settings_url, data, headers=who(2))
        self.assertEqual(updates.recipients(self.trip), [self.ann, self.ben])

    def test_send_now_buttons(self):
        self.add_activity(self.ann)
        send_url = reverse("manage:trip_email_send", args=[self.trip.pk])
        with mock.patch("core.hub.send_email", return_value={"sent": [2], "skipped": [], "email_ready": True}) as send:
            response = self.client.post(send_url, {"to": "me"}, headers=who(2))
        self.assertRedirects(response, self.settings_url + "#emails", fetch_redirect_response=False)
        self.assertEqual(send.call_args[0][0], [2], "to Ben only")
        with mock.patch("core.hub.send_email", return_value={"sent": [1, 2], "skipped": [], "email_ready": True}) as send:
            self.client.post(send_url, {"to": "everyone"}, headers=who(2))
        self.assertEqual(sorted(send.call_args[0][0]), [1, 2])
        with mock.patch("core.hub.send_email") as send:
            self.client.post(send_url, {"to": "everyone"}, headers=who(2))
        send.assert_not_called()   # nothing new since
        self.assertEqual(self.client.get(send_url, headers=who(2)).status_code, 405)

    def test_changes_made_in_the_planner_are_noted_as_whose(self):
        item = self.add_activity(self.ann)
        response = self.client.post(reverse("manage:item_delete", args=[self.trip.pk, item.pk]), headers=who(2))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TripChange.objects.filter(kind="item", action="removed").get().by, self.ben)
