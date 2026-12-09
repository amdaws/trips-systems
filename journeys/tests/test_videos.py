"""Inspiration: videos saved from TikTok, Instagram, Facebook and YouTube for a trip (journeys/videos.py; Aaron, 8 Dec 2026).
From an iPhone's Share button (a Shortcut opening the Save page) or a pasted link; into a trip or the saver's inbox; seen
by everyone planning the trip, voted on, noted and tagged; Claude finds the places, which pin on the trip's map; one
becomes an activity."""

import json
import tempfile
from datetime import date, time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from journeys import claude_read, videos
from journeys.models import Item, Place, Trip, Video, VideoNote, VideoVote

from .test_co_organisers import PEOPLE, trip_data, who
from .test_hub import KEY

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64

INSTAGRAM_EMBED = """<div class="Caption"><a class="CaptionUsername" href="https://www.instagram.com/tokyofoodie/" target="_blank">tokyofoodie</a><br /><br />
The best tonkotsu in Shinjuku &#x1f35c;<br />📍 Fuunji, 2-14-3 Yoyogi<div class="CaptionComments"><a>View all 9 comments</a></div></div>
<img class="EmbeddedMediaImage" alt="Instagram post" src="https://scontent.cdninstagram.com/v/a.jpg?x=1&amp;y=2" />"""
FACEBOOK_PAGE = """<html><head><meta property="og:title" content="12K views &#xb7; 300 reactions | Night market in Taipei | Taipei Eats | Facebook" />
<meta property="og:description" content="Shilin night market: what to eat" /><meta property="og:image" content="https://scontent.xx.fbcdn.net/b.jpg" /></head></html>"""


def texts(video):
    return list(video.notes.values_list("text", flat=True))


def fake_get(responses):
    """A stand-in for videos._get: the answer for the first address prefix that matches."""
    def get(url, accept="", limit=0, follow=True):
        for prefix, answer in responses.items():
            if url.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise videos.LinkError(f"no fake for {url}")
    return get


class LinkTests(TestCase):
    def test_each_platforms_links(self):
        cases = {
            "https://www.tiktok.com/@kyoto.eats/video/7301234567890123456?is_from_webapp=1&sender_device=pc":
                ("tiktok", "https://www.tiktok.com/@kyoto.eats/video/7301234567890123456", "7301234567890123456",
                 "https://www.tiktok.com/player/v1/7301234567890123456?description=1&music_info=1&rel=0", True),
            "https://www.instagram.com/reel/C9xYz123AbC/?igsh=abc":
                ("instagram", "https://www.instagram.com/reel/C9xYz123AbC/", "C9xYz123AbC",
                 "https://www.instagram.com/reel/C9xYz123AbC/embed/captioned/", True),
            "https://www.instagram.com/someone/p/C9xYz123AbC/":
                ("instagram", "https://www.instagram.com/p/C9xYz123AbC/", "C9xYz123AbC",
                 "https://www.instagram.com/p/C9xYz123AbC/embed/captioned/", True),
            "https://www.facebook.com/reel/1234567890123456/?mibextid=abc":
                ("facebook", "https://www.facebook.com/reel/1234567890123456", "1234567890123456",
                 "https://www.facebook.com/plugins/video.php?href=https%3A%2F%2Fwww.facebook.com%2Freel%2F1234567890123456&show_text=false", True),
            "https://m.facebook.com/watch/?v=987654321098":
                ("facebook", "https://www.facebook.com/watch/?v=987654321098", "987654321098",
                 "https://www.facebook.com/plugins/video.php?href=https%3A%2F%2Fwww.facebook.com%2Fwatch%2F%3Fv%3D987654321098&show_text=false", False),
            "https://youtube.com/shorts/dQw4w9WgXcQ?si=xyz":
                ("youtube", "https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ",
                 "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?rel=0&playsinline=1", True),
            "https://youtu.be/dQw4w9WgXcQ":
                ("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ",
                 "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?rel=0&playsinline=1", False),
            "https://www.xiaohongshu.com/explore/65a1b2c3":
                ("web", "https://www.xiaohongshu.com/explore/65a1b2c3", "", "", False),
        }
        for url, (platform, link, vid, embed, tall) in cases.items():
            with self.subTest(url):
                found = videos.parse(url)
                self.assertEqual((found.platform, found.url, found.video_id, found.embed, found.tall, found.resolve),
                                 (platform, link, vid, embed, tall, False))

    def test_short_links_are_followed(self):
        for url in ("https://vm.tiktok.com/ZSabc123/", "https://www.tiktok.com/t/ZTabc/", "https://fb.watch/abcDEF/",
                    "https://www.facebook.com/share/r/1AbCdEf/", "https://www.instagram.com/share/reel/BAxyz/"):
            with self.subTest(url):
                self.assertTrue(videos.parse(url).resolve)
        hops = {"https://vm.tiktok.com/ZSabc123/": ("https://www.tiktok.com/@kyoto.eats/video/7301234567890123456?_r=1", "", b"")}
        with mock.patch.object(videos, "_get", side_effect=lambda url, **kw: hops[url]):
            found = videos.resolve(videos.parse("https://vm.tiktok.com/ZSabc123/"))
        self.assertEqual(found.url, "https://www.tiktok.com/@kyoto.eats/video/7301234567890123456")
        # Facebook sends a signed-out visitor to its login page, with the video as "next".
        login = "https://www.facebook.com/login/?next=https%3A%2F%2Fwww.facebook.com%2Freel%2F1234567890123456%2F"
        with mock.patch.object(videos, "_get", return_value=(login, "", b"")):
            found = videos.resolve(videos.parse("https://www.facebook.com/share/r/1AbCdEf/"))
        self.assertEqual(found.url, "https://www.facebook.com/reel/1234567890123456")

    def test_the_link_in_shared_words(self):
        self.assertEqual(videos.link_in("Check out this video! https://vm.tiktok.com/ZSabc123/. #japan"), "https://vm.tiktok.com/ZSabc123/")
        self.assertEqual(videos.link_in("no link here"), "")
        with self.assertRaises(videos.LinkError):
            videos.parse("ftp://example.com/x")

    def test_reading_each_platform(self):
        tiktok = {"title": "Kyoto's best matcha #kyoto", "author_name": "Kyoto Eats", "author_url": "https://www.tiktok.com/@kyoto.eats",
                  "thumbnail_url": "https://p16-sign.tiktokcdn.com/a.jpeg"}
        with mock.patch.object(videos, "_get", side_effect=fake_get({"https://www.tiktok.com/oembed": ("", "application/json", json.dumps(tiktok).encode())})):
            found = videos.read(videos.parse("https://www.tiktok.com/@kyoto.eats/video/7301234567890123456"))
        self.assertEqual(found, {"title": "Kyoto's best matcha #kyoto", "author": "Kyoto Eats",
                                 "author_url": "https://www.tiktok.com/@kyoto.eats", "still": "https://p16-sign.tiktokcdn.com/a.jpeg"})
        with mock.patch.object(videos, "_get", side_effect=fake_get({"https://www.instagram.com/": ("", "text/html", INSTAGRAM_EMBED.encode())})):
            found = videos.read(videos.parse("https://www.instagram.com/reel/C9xYz123AbC/"))
        self.assertEqual(found["author"], "tokyofoodie")
        self.assertEqual(found["title"], "The best tonkotsu in Shinjuku \U0001f35c\n📍 Fuunji, 2-14-3 Yoyogi")
        self.assertEqual(found["still"], "https://scontent.cdninstagram.com/v/a.jpg?x=1&y=2")
        with mock.patch.object(videos, "_get", side_effect=fake_get({"https://www.facebook.com/": ("", "text/html", FACEBOOK_PAGE.encode())})):
            found = videos.read(videos.parse("https://www.facebook.com/reel/1234567890123456"))
        self.assertEqual((found["title"], found["author"], found["still"]),
                         ("Shilin night market: what to eat", "Taipei Eats", "https://scontent.xx.fbcdn.net/b.jpg"))
        with mock.patch.object(videos, "_get", side_effect=videos.LinkError("The site answered with an error (404).")):
            self.assertEqual(videos.read(videos.parse("https://www.instagram.com/reel/C9xYz123AbC/")), {}, "a private post: just the link")

    def test_tiktok_names_the_account_from_its_link(self):
        """TikTok shows some servers only its player (no caption, account or still): the link still names the account."""
        bare = {"version": "1.0", "type": "video", "html": "<iframe></iframe>", "embed_product_id": "7301234567890123456"}
        user = get_user_model().objects.create(username="hub-9")
        with mock.patch.object(videos, "_get", side_effect=fake_get({"https://www.tiktok.com/oembed": ("", "application/json", json.dumps(bare).encode())})):
            video, _ = videos.save("https://www.tiktok.com/@kyoto.eats/video/7301234567890123456", user)
        self.assertEqual((video.title, video.author, video.author_url, video.heading),
                         ("", "@kyoto.eats", "https://www.tiktok.com/@kyoto.eats", "TikTok video by @kyoto.eats"))
        self.assertTrue(video.embed_url, "it still plays")
        # Claude is asked to find the caption on the web, and it's kept.
        answer = {"summary": "Matcha in Kyoto.", "caption": "Kyoto's best matcha #kyoto", "places": []}
        with override_settings(ANTHROPIC_API_KEY="test"), mock.patch.object(claude_read, "video_places", return_value=answer) as asked:
            self.assertEqual(videos.find_places(video), 0)
        self.assertIn("Search the web for this video's link", asked.call_args.args[0])
        video.refresh_from_db()
        self.assertEqual(video.title, "Kyoto's best matcha #kyoto")

    def test_tags(self):
        self.assertEqual(videos.clean_tags("Food, #nightMarket,, food , Day  Trip"), "food, nightmarket, day trip")


@override_settings(HUB_MODE=True, HUB_PROXY_KEY=KEY, MEDIA_ROOT=tempfile.mkdtemp(), ANTHROPIC_API_KEY="")
class InspirationTests(TestCase):
    TIKTOK = "https://www.tiktok.com/@kyoto.eats/video/7301234567890123456"

    def setUp(self):
        patcher = mock.patch("core.hub.people", return_value=PEOPLE)
        patcher.start()
        self.addCleanup(patcher.stop)
        User = get_user_model()
        self.ann = User.objects.create(username="hub-1", first_name="Ann")
        self.ben = User.objects.create(username="hub-2", first_name="Ben")
        self.cy = User.objects.create(username="hub-3", first_name="Cy")
        self.client.post(reverse("manage:trip_create"), trip_data("Japan 2027", [2]), headers=who(1))
        self.trip = Trip.objects.get(title="Japan 2027")
        self.client.post(reverse("manage:trip_create"), trip_data("Cy's trip"), headers=who(3))
        self.other = Trip.objects.get(title="Cy's trip")
        tiktok = {"title": "Kyoto's best matcha\nat Ippodo #kyoto", "author_name": "Kyoto Eats",
                  "author_url": "https://www.tiktok.com/@kyoto.eats", "thumbnail_url": "https://p16-sign.tiktokcdn.com/a.jpeg"}
        patcher = mock.patch.object(videos, "_get", side_effect=fake_get({
            "https://www.tiktok.com/oembed": ("", "application/json", json.dumps(tiktok).encode()),
            "https://p16-sign.tiktokcdn.com/": ("", "image/jpeg", JPEG),
        }))
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, n=1, text=None, trip="inbox", **extra):
        return self.client.post(reverse("manage:video_save"), {"u": text or f"Look! {self.TIKTOK}?lang=en", "trip": trip, **extra},
                                headers=who(n))

    def test_the_shortcut_opens_the_save_page_ready(self):
        response = self.client.get(reverse("manage:video_save"), {"u": f"Kyoto matcha {self.TIKTOK}"}, headers=who(1))
        self.assertContains(response, "Save it to")
        self.assertContains(response, 'value="inbox" checked')
        self.assertContains(response, "Japan 2027")
        self.assertNotContains(response, f'name="trip" value="{self.other.pk}"', msg_prefix="only the trips they plan")
        self.assertContains(response, "n-plat--tiktok")
        response = self.client.get(reverse("manage:video_save"), {"u": "nothing to see"}, headers=who(1))
        self.assertContains(response, "There's no link in what was shared")

    def test_saved_to_the_inbox_then_moved_into_a_trip(self):
        response = self.save(note="Go early", tags="Drink, matcha")
        video = Video.objects.get()
        self.assertRedirects(response, video.get_absolute_url(), fetch_redirect_response=False)
        self.assertIsNone(video.trip)
        self.assertEqual((video.saved_by, video.platform, video.url, video.author), (self.ann, "tiktok", self.TIKTOK, "Kyoto Eats"))
        self.assertEqual((video.heading, texts(video), video.tags), ("Kyoto's best matcha", ["Go early"], "drink, matcha"))
        self.assertTrue(video.still.name.endswith(".jpg"))
        self.assertEqual(self.client.get(reverse("manage:video_still", args=[video.pk]), headers=who(1)).status_code, 200)
        # Only Ann sees her inbox.
        self.assertContains(self.client.get(reverse("manage:inspiration"), headers=who(1)), "Kyoto&#x27;s best matcha")
        self.assertNotContains(self.client.get(reverse("manage:inspiration"), headers=who(2)), "matcha")
        for n in (2, 3):
            self.assertEqual(self.client.get(video.get_absolute_url(), headers=who(n)).status_code, 404)
            self.assertEqual(self.client.get(reverse("manage:video_still", args=[video.pk]), headers=who(n)).status_code, 404)
        # Saving the same link again keeps one, with the note added (once).
        self.save(text=f"{self.TIKTOK}", note="Closes at 5")
        self.save(text=f"{self.TIKTOK}", note="Go early")
        self.assertEqual((Video.objects.count(), texts(video)), (1, ["Go early", "Closes at 5"]))
        # Moved into the trip: Ben, who plans it too, sees it; Cy still doesn't.
        self.client.post(reverse("manage:video_move", args=[video.pk]), {"trip": self.trip.pk}, headers=who(1))
        video.refresh_from_db()
        self.assertEqual(video.trip, self.trip)
        self.assertContains(self.client.get(reverse("manage:trip_videos", args=[self.trip.pk]), headers=who(2)), "Kyoto&#x27;s best matcha")
        self.assertEqual(self.client.get(video.get_absolute_url(), headers=who(3)).status_code, 404)
        # Ben can't put Ann's video into his own inbox, or into a trip he doesn't plan.
        self.client.post(reverse("manage:video_move", args=[video.pk]), {"trip": "inbox"}, headers=who(2))
        self.assertEqual(self.client.post(reverse("manage:video_move", args=[video.pk]), {"trip": self.other.pk}, headers=who(2)).status_code, 404)
        video.refresh_from_db()
        self.assertEqual(video.trip, self.trip)

    def test_saved_straight_into_a_trip_remembers_it(self):
        self.save(trip=self.trip.pk)
        self.assertEqual(Video.objects.get().trip, self.trip)
        response = self.client.get(reverse("manage:video_save"), {"u": "https://youtu.be/dQw4w9WgXcQ"}, headers=who(1))
        self.assertContains(response, f'value="{self.trip.pk}" checked')
        self.assertEqual(self.save(n=3, trip=self.trip.pk).status_code, 404, "not a trip Cy plans")

    def test_a_bad_link_says_why(self):
        response = self.client.post(reverse("manage:video_save"), {"u": "just words", "trip": "inbox"}, headers=who(1), follow=True)
        self.assertContains(response, "There&#x27;s no link there")
        self.assertFalse(Video.objects.exists())

    def test_votes_notes_and_tags(self):
        self.save(trip=self.trip.pk)
        video = Video.objects.get()
        vote = reverse("manage:video_vote", args=[video.pk])
        self.client.post(vote, {"choice": "must"}, headers=who(1))
        self.client.post(vote, {"choice": "maybe"}, headers=who(2))
        self.assertEqual(dict(VideoVote.objects.values_list("user__username", "choice")), {"hub-1": "must", "hub-2": "maybe"})
        page = self.client.get(video.get_absolute_url(), headers=who(2))
        self.assertContains(page, '<button type="submit" class="n-vote n-vote--maybe" name="choice" value="maybe" aria-pressed="true">', html=False)
        self.assertContains(page, "Ann")
        self.client.post(vote, {"choice": "maybe", "mine": "maybe"}, headers=who(2))   # pressed again: taken back
        self.assertEqual(VideoVote.objects.count(), 1)
        self.client.post(reverse("manage:video_edit", args=[video.pk]), {"tags": "food, #Kyoto"}, headers=who(2))
        self.client.post(reverse("manage:video_note_add", args=[video.pk]), {"text": "Book ahead"}, headers=who(2))
        video.refresh_from_db()
        self.assertEqual((texts(video), video.tags), (["Book ahead"], "food, kyoto"))
        listing = self.client.get(reverse("manage:trip_videos", args=[self.trip.pk]), {"tag": "kyoto"}, headers=who(1))
        self.assertContains(listing, "Must do · 1")
        self.assertContains(self.client.get(reverse("manage:trip_videos", args=[self.trip.pk]), {"tag": "view"}, headers=who(1)), "No videos tagged view")

    def test_notes_under_each_card(self):
        """Aaron, 9 Dec 2026: a small panel under each video, with notes on what's in it."""
        self.save(trip=self.trip.pk, note="Matcha at Ippodo")
        video = Video.objects.get()
        listing = reverse("manage:trip_videos", args=[self.trip.pk])
        add = reverse("manage:video_note_add", args=[video.pk])
        back = f"{listing}#notes-{video.pk}"
        # Under its card: just the notes (no count, date or name), and a box to add one, which comes back to the card.
        page = self.client.get(listing, {"sort": "new"}, headers=who(2))
        self.assertContains(page, f'id="notes-{video.pk}"')
        self.assertContains(page, "Matcha at Ippodo")
        self.assertContains(page, '<p class="n-vnotes__head">What\'s in it</p>')
        self.assertNotContains(page, "Ann · ")
        self.assertNotContains(page, 'class="n-vnote__by"', msg_prefix="none of Ben's own yet: no remove, no name")
        self.assertContains(page, f'action="{add}"')
        self.assertContains(page, f'name="next" value="{listing}?sort=new#notes-{video.pk}"')
        response = self.client.post(add, {"text": "  The view at 0:40 is Kiyomizu-dera  ", "next": back}, headers=who(2))
        self.assertRedirects(response, back, fetch_redirect_response=False)
        # From inspiration.js (so a playing video keeps playing): just the notes, redrawn.
        reply = self.client.post(add, {"text": "Closes at 5", "next": back}, headers={**who(1), "X-Requested-With": "fetch"})
        self.assertEqual(reply.status_code, 200)
        self.assertTemplateUsed(reply, "manage/_video_notes.html")
        self.assertNotContains(reply, "<html")
        self.assertContains(reply, f'name="next" value="{back}"')
        self.assertNotContains(reply, "You · ")
        self.assertNotContains(reply, "Ben · ")
        self.assertEqual(texts(video), ["Matcha at Ippodo", "The view at 0:40 is Kiyomizu-dera", "Closes at 5"])
        self.client.post(add, {"text": "   "}, headers=who(1))
        self.client.post(add, {"text": "Closes at 5"}, headers=who(1))
        self.assertEqual(len(texts(video)), 3, "nothing for an empty or repeated note")
        # Only whoever wrote a note removes it.
        bens = video.notes.get(user=self.ben)
        remove = reverse("manage:video_note_delete", args=[video.pk, bens.pk])
        self.assertNotContains(reply, f'action="{remove}"')
        self.client.post(remove, headers=who(1))
        self.assertTrue(VideoNote.objects.filter(pk=bens.pk).exists())
        self.assertContains(self.client.get(listing, headers=who(2)), f'action="{remove}"')
        self.client.post(remove, headers=who(2))
        self.assertFalse(VideoNote.objects.filter(pk=bens.pk).exists())
        # Cy doesn't plan the trip.
        self.assertEqual(self.client.post(add, {"text": "Hi"}, headers=who(3)).status_code, 404)
        self.assertEqual(len(texts(video)), 2)
        # On its own page too; Claude reads them when it finds the places, and an activity made from it starts with them.
        own = self.client.get(video.get_absolute_url(), headers=who(1))
        self.assertContains(own, "<span>What's in it</span>")
        self.assertContains(own, "You · ", msg_prefix="on its page, who wrote each and when")
        self.assertContains(own, 'name="page" value="1"')
        reply = self.client.post(add, {"text": "Go early", "page": "1"}, headers={**who(1), "X-Requested-With": "fetch"})
        self.assertContains(reply, 'name="page" value="1"')
        self.assertIn("- Matcha at Ippodo\n- Closes at 5\n- Go early", videos.caption_for_claude(video))
        form = self.client.get(reverse("manage:item_create", args=[self.trip.pk]), {"video": video.pk}, headers=who(1))
        self.assertContains(form, "- Matcha at Ippodo")
        # Removed with the video.
        video_pk = video.pk
        self.client.post(reverse("manage:video_delete", args=[video_pk]), headers=who(1))
        self.assertFalse(VideoNote.objects.filter(video_id=video_pk).exists())

    def test_claude_finds_the_places_and_one_becomes_an_activity(self):
        self.save(trip=self.trip.pk)
        video = Video.objects.get()
        answer = {"summary": "Where to drink matcha in Kyoto.", "places": [
            {"name": "Ippodo Tea", "name_local": "一保堂茶舗", "kind": "drink", "city": "Kyoto", "country": "JP",
             "address": "Teramachi-dori Nijo", "why": "Matcha made in front of you"},
            {"name": "Nowhere Café", "name_local": "", "kind": "food", "city": "Kyoto", "country": "JP", "address": "", "why": ""},
        ]}
        result = {"name": "一保堂茶舗", "lat": 35.0136, "lon": 135.7671, "source_id": "node/1", "kind": "attraction", "country": "JP"}
        searched = []

        def search(query, limit=6, country=""):
            searched.append((query, country))
            return [result] if query == "一保堂茶舗" else []

        with override_settings(ANTHROPIC_API_KEY="test"), mock.patch.object(claude_read, "video_places", return_value=answer) as asked, \
                mock.patch("journeys.geocode.search", side_effect=search):
            self.client.post(reverse("manage:video_places", args=[video.pk]), headers=who(2))
        self.assertIn("Kyoto's best matcha", asked.call_args.args[0])
        self.assertNotIn("Japan 2027", asked.call_args.args[0], "Claude reads the video, never the trip")
        self.assertEqual(searched[0], ("一保堂茶舗", "JP"), "the local name first")
        video.refresh_from_db()
        ippodo = Place.objects.get(source_id="node/1")
        self.assertEqual([p["place"] for p in video.places], [ippodo.pk, None])
        self.assertEqual((video.place, video.summary), (ippodo, "Where to drink matcha in Kyoto."))
        # On the trip's map, for its planners only.
        pins = self.client.get(reverse("manage:trip_map", args=[self.trip.pk]), headers=who(1)).json()["videos"]
        self.assertEqual([(p["name"], p["lat"], p["url"]) for p in pins], [("Ippodo Tea", 35.0136, video.get_absolute_url())])
        # Make it an activity: the form starts with the place, and saving links the video to it.
        form = self.client.get(reverse("manage:item_create", args=[self.trip.pk]), {"video": video.pk, "place": 0}, headers=who(1))
        self.assertContains(form, 'value="Ippodo Tea"')
        self.assertContains(form, "Making an activity from")
        self.assertContains(form, f'name="video" value="{video.pk}"')
        day = self.trip.days.first()
        response = self.client.post(reverse("manage:item_create", args=[self.trip.pk]), {
            "day": day.pk, "title": "Ippodo Tea", "block": "morning", "start_time": "10:00", "place": ippodo.pk,
            "links": f"TikTok video | {self.TIKTOK}", "people": 2, "status": "planned", "visible": "on", "video": video.pk,
        }, headers=who(1))
        self.assertEqual(response.status_code, 302, response.content[:1500])
        item = Item.objects.get(title="Ippodo Tea")
        video.refresh_from_db()
        self.assertEqual(video.item, item)
        self.assertContains(self.client.get(reverse("manage:activities", args=[self.trip.pk]), headers=who(2)), "From a TikTok video")
        self.assertContains(self.client.get(reverse("manage:trip_videos", args=[self.trip.pk]), headers=who(2)), "Planned for")

    def test_not_on_public_pages(self):
        self.save(trip=self.trip.pk)
        self.trip.visibility = Trip.Visibility.PUBLIC
        self.trip.save()
        self.client.logout()
        public = self.client.get(self.trip.get_public_url())
        self.assertNotContains(public, "matcha")
        self.assertNotContains(public, "Inspiration")
        public_map = self.client.get(reverse("journeys:map", args=[self.trip.slug]))
        self.assertEqual(public_map.status_code, 200)
        self.assertNotIn("videos", public_map.json())

    def test_tiktoks_preview_and_a_picture_of_your_own(self):
        """Aaron, 9 Dec 2026: a TikTok video's picture didn't come through (TikTok shows this server none). Its card shows
        TikTok's own player, paused on its cover, until someone adds a picture of their own (a screenshot)."""
        self.save(trip=self.trip.pk)
        video = Video.objects.get()
        videos.drop_picture(video)
        listing = reverse("manage:trip_videos", args=[self.trip.pk])
        cover = "https://www.tiktok.com/player/v1/7301234567890123456?controls=0&amp;"
        page = self.client.get(listing, headers=who(2))
        self.assertContains(page, f'<iframe class="n-cover" src="{cover}')
        self.assertContains(page, "data-cover")
        own = self.client.get(video.get_absolute_url(), headers=who(2))
        self.assertContains(own, "data-cover")
        self.assertContains(own, "Add a picture")
        self.assertContains(own, 'enctype="multipart/form-data"')
        # Ben adds a screenshot: it's the card's picture now, in place of TikTok's preview.
        picture = reverse("manage:video_picture", args=[video.pk])
        self.client.post(picture, {"picture": SimpleUploadedFile("shot.png", PNG, "image/png")}, headers=who(2))
        video.refresh_from_db()
        self.assertTrue(video.still.name.endswith(".png"))
        page = self.client.get(listing, headers=who(1))
        self.assertNotContains(page, "data-cover")
        self.assertContains(page, reverse("manage:video_still", args=[video.pk]))
        still = self.client.get(reverse("manage:video_still", args=[video.pk]), headers=who(1))
        self.assertEqual((still.status_code, still["Content-Type"]), (200, "image/png"))
        self.assertContains(self.client.get(video.get_absolute_url(), headers=who(1)), "Change the picture")
        # Not a picture, or too big: it says why, and the picture stays.
        first = video.still.name
        for upload, why in ((SimpleUploadedFile("notes.txt", b"hello", "image/png"), "isn&#x27;t a picture the planner can show"),
                            (SimpleUploadedFile("big.png", PNG + b"0" * videos.MAX_PICTURE, "image/png"), "too big")):
            response = self.client.post(picture, {"picture": upload}, headers=who(1), follow=True)
            self.assertContains(response, why)
        video.refresh_from_db()
        self.assertEqual(video.still.name, first)
        # Cy doesn't plan the trip; removing the picture brings TikTok's preview back, and the file goes.
        self.assertEqual(self.client.post(picture, {"remove": "1"}, headers=who(3)).status_code, 404)
        self.client.post(picture, {"remove": "1"}, headers=who(1))
        video.refresh_from_db()
        self.assertFalse(video.still)
        self.assertFalse(default_storage.exists(first))
        self.assertContains(self.client.get(listing, headers=who(1)), "data-cover")

    def test_a_picture_chosen_when_saving(self):
        page = self.client.get(reverse("manage:video_save"), {"u": self.TIKTOK}, headers=who(1))
        self.assertContains(page, 'enctype="multipart/form-data"')
        self.assertContains(page, 'name="picture"')
        self.assertContains(page, "take a screenshot in TikTok first")
        kept = set(default_storage.listdir("inspiration")[1]) if default_storage.exists("inspiration") else set()
        self.save(trip=self.trip.pk, picture=SimpleUploadedFile("shot.png", PNG, "image/png"))
        video = Video.objects.get()
        self.assertTrue(video.still.name.endswith(".png"), "the chosen picture, in place of the platform's")
        added = set(default_storage.listdir("inspiration")[1]) - kept
        self.assertEqual(added, {video.still.name.split("/")[-1]}, "the platform's still, read first, isn't left behind")
        response = self.save(text="https://youtu.be/dQw4w9WgXcQ", trip=self.trip.pk, picture=SimpleUploadedFile("a.txt", b"hello"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Video.objects.count(), 2, "saved, without the picture")
        self.assertFalse(Video.objects.get(platform="youtube").still)

    def test_removed(self):
        self.save(trip=self.trip.pk)
        video = Video.objects.get()
        response = self.client.post(reverse("manage:video_delete", args=[video.pk]), headers=who(2))
        self.assertRedirects(response, reverse("manage:trip_videos", args=[self.trip.pk]), fetch_redirect_response=False)
        self.assertFalse(Video.objects.exists())

    def test_the_trip_bar_the_dashboard_and_the_players_frames(self):
        page = self.client.get(reverse("manage:trip_videos", args=[self.trip.pk]), headers=who(1))
        self.assertContains(page, 'aria-current="page"><i class="n-i n-i--spark" aria-hidden="true"></i>Inspiration</a>')
        self.assertContains(page, "No videos yet")
        self.save()
        self.assertContains(self.client.get(reverse("manage:dashboard"), headers=who(1)), "Inspiration inbox <span class=\"n-count\">1</span>")
        policy = page.headers.get("Content-Security-Policy") or page.headers.get("Content-Security-Policy-Report-Only")
        for host in ("https://www.tiktok.com", "https://www.instagram.com", "https://www.facebook.com", "https://www.youtube-nocookie.com"):
            self.assertIn(host, policy)
        inbox = self.client.get(reverse("manage:inspiration"), headers=who(1))
        self.assertContains(inbox, "/inspiration/save/?u=</code>")
        self.assertContains(inbox, "Show in Share Sheet")
