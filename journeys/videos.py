"""Inspiration: videos saved from TikTok, Instagram, Facebook and YouTube (or any other page) for a trip.

How one arrives: on an iPhone, the video's Share button runs a Shortcut that opens the planner's Save page with its link
(see save_url and templates/manage/inspiration_setup.html); anywhere, its link can be pasted on an Inspiration page.
Saved without a trip, it waits in the inbox of whoever saved it until it's moved into one. In a trip, everyone planning it
sees it, votes on it (Must do, Maybe, Skip), notes what's in it (under its card) and tags it, has Claude find the places it shows (pinned on the
trip's map), and turns one into an activity.

A video is kept as its link, never a copy. What the planner reads about it, once, when it's saved, comes from what the
platforms show anyone without signing in: TikTok's and YouTube's oEmbed answers, Instagram's embed page, and a Facebook
or other page's preview tags. Its still is kept on the planner's server, so the lists load nothing from the platforms;
their player loads only when someone presses play. A private post, or a platform that won't answer, leaves just the
link, which still opens in the app.
"""

import html
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from django.core.files.base import ContentFile
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from . import claude_read, geocode, stay_import
from .models import Place, Trip, Video, VideoNote, VideoVote

log = logging.getLogger(__name__)

# The platforms show their pages to a phone's browser; the planner asks as one, as the player in the page would.
PHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
            "Version/18.0 Mobile/15E148 Safari/604.1")
MAX_PAGE = 3_000_000
MAX_STILL = 4_000_000
TIMEOUT = 10
STILL_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}

# A link in shared words ("Check out this video! https://vm.tiktok.com/ZSabc/"), and what may trail it.
URL_IN_TEXT = re.compile(r"https?://[^\s<>\"'«»“”]+", re.I)
TRAILING = ".,;:!?)]}>'\"…"

TIKTOK_VIDEO = re.compile(r"^/@([^/]+)/(video|photo)/(\d{6,25})")
INSTAGRAM_POST = re.compile(r"^/(?:[A-Za-z0-9_.]{1,40}/)?(p|reels?|tv)/([A-Za-z0-9_-]{5,40})")
FACEBOOK_REEL = re.compile(r"^/reel/(\d{5,25})")
FACEBOOK_VIDEO = re.compile(r"^/(?:[^/]+/)?videos/(?:[^/]+/)*?(\d{5,25})")
YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{6,20}$")

# The tags offered on a video, beside any the trip already uses.
SUGGESTED_TAGS = ["food", "drink", "sight", "view", "nightlife", "shopping", "stay", "day trip", "tip"]
SCORES = {VideoVote.Choice.MUST: 2, VideoVote.Choice.MAYBE: 1, VideoVote.Choice.SKIP: -1}
PLACE_KINDS = {"food": "Food", "drink": "Drinks", "sight": "Sight", "view": "View", "shopping": "Shopping", "stay": "Stay",
               "activity": "Activity", "area": "Area", "other": "Place"}


class LinkError(Exception):
    """Why a link can't be saved, in words for the page."""


@dataclass
class Link:
    platform: str
    url: str            # the link to open it with
    video_id: str = ""
    embed: str = ""     # the platform's player, for a frame
    tall: bool = True   # upright (9:16) rather than widescreen
    resolve: bool = False   # a short link (vm.tiktok.com, fb.watch, /share/…): where it leads is the video
    account: str = ""   # who posted it, when the link says (TikTok's /@name/)


def link_in(text):
    """The first web link in shared text, or ''."""
    match = URL_IN_TEXT.search(str(text or ""))
    return match[0].rstrip(TRAILING) if match else ""


def _host(parts):
    host = (parts.hostname or "").lower()
    for prefix in ("www.", "m.", "mobile.", "web.", "mbasic."):
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def parse(url):
    """What a link is: a Link for the platform's video, a plain page (platform "web"), or LinkError."""
    url = str(url or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise LinkError("That isn't a web link. Copy the video's link (Share, then Copy link) and paste it here.")
    host, path = _host(parts), parts.path or "/"
    query = urllib.parse.parse_qs(parts.query)

    if host in ("vm.tiktok.com", "vt.tiktok.com") or (host == "tiktok.com" and path.startswith("/t/")):
        return Link("tiktok", url, resolve=True)
    if host == "tiktok.com":
        match = TIKTOK_VIDEO.match(path)
        if match:
            user, kind, vid = match.groups()
            link = f"https://www.tiktok.com/@{user}/{kind}/{vid}"
            embed = f"https://www.tiktok.com/player/v1/{vid}?description=1&music_info=1&rel=0" if kind == "video" else ""
            return Link("tiktok", link, vid, embed, account=user)
        return Link("tiktok", url)

    if host in ("instagram.com", "instagr.am"):
        if path.startswith("/share/"):
            return Link("instagram", url, resolve=True)
        match = INSTAGRAM_POST.match(path)
        if match:
            kind, code = match.groups()
            kind = "reel" if kind.startswith("reel") else kind
            link = f"https://www.instagram.com/{kind}/{code}/"
            return Link("instagram", link, code, link + "embed/captioned/", tall=True)
        return Link("instagram", url)

    if host in ("facebook.com", "fb.com", "fb.watch"):
        if host == "fb.watch" or path.startswith("/share/"):
            return Link("facebook", url, resolve=True)
        match = FACEBOOK_REEL.match(path)
        if match:
            link = f"https://www.facebook.com/reel/{match[1]}"
            return Link("facebook", link, match[1], _facebook_player(link), tall=True)
        if path.rstrip("/") == "/watch" and query.get("v", [""])[0].isdigit():
            vid = query["v"][0]
            link = f"https://www.facebook.com/watch/?v={vid}"
            return Link("facebook", link, vid, _facebook_player(link), tall=False)
        match = FACEBOOK_VIDEO.match(path)
        if match:
            link = f"https://www.facebook.com{path.rstrip('/')}/"
            return Link("facebook", link, match[1], _facebook_player(link), tall=False)
        return Link("facebook", url)

    if host in ("youtube.com", "youtu.be", "youtube-nocookie.com", "music.youtube.com"):
        vid, tall = "", False
        if host == "youtu.be":
            vid = path.strip("/").split("/")[0]
        elif path.startswith(("/shorts/", "/live/", "/embed/")):
            vid, tall = path.split("/")[2], path.startswith("/shorts/")
        elif path.rstrip("/") == "/watch":
            vid = query.get("v", [""])[0]
        if YOUTUBE_ID.match(vid or ""):
            link = f"https://www.youtube.com/shorts/{vid}" if tall else f"https://www.youtube.com/watch?v={vid}"
            return Link("youtube", link, vid, f"https://www.youtube-nocookie.com/embed/{vid}?rel=0&playsinline=1", tall)
        return Link("youtube", url, tall=False)

    return Link("web", url, tall=False)


def _facebook_player(link):
    return "https://www.facebook.com/plugins/video.php?" + urllib.parse.urlencode({"href": link, "show_text": "false"})


# ---------- reading the platforms ----------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _get(url, accept="text/html,application/xhtml+xml", limit=MAX_PAGE, follow=True):
    """(final address, content type, bytes) of a public address, following up to 5 redirects (each checked to be on the
    public internet, as the page reader does). follow=False stops at the first redirect: its address, "", b""."""
    opener = urllib.request.build_opener(_NoRedirect)
    for _hop in range(6):
        stay_import._check_public(url)
        request = urllib.request.Request(url, headers={"User-Agent": PHONE_UA, "Accept": accept, "Accept-Language": "en-AU,en;q=0.9"})
        try:
            response = opener.open(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                url = urllib.parse.urljoin(url, exc.headers["Location"])
                if not follow:
                    return url, "", b""
                continue
            raise LinkError(f"The site answered with an error ({exc.code}).")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LinkError(f"The site didn't respond ({getattr(exc, 'reason', exc)}).")
        with response:
            if not stay_import._peer_is_public(response):
                raise LinkError("That address isn't a public website.")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise LinkError("That page is too large.")
            return response.geturl() or url, response.headers.get_content_type(), data
    raise LinkError("That link redirects too many times.")


def resolve(link):
    """Where a short link leads, as a Link (the short one again when it leads nowhere the planner knows)."""
    url = link.url
    for _hop in range(5):
        try:
            nxt, _type, _data = _get(url, follow=False)
        except (LinkError, stay_import.PageError):
            break
        if nxt == url:
            break
        url = nxt
        # Facebook sends a signed-out visitor to its login page with the video as "next".
        parts = urllib.parse.urlsplit(url)
        if "login" in parts.path:
            inner = urllib.parse.parse_qs(parts.query).get("next", [""])[0]
            if inner:
                url = inner
        found = parse(url)
        if found.video_id:
            return found
    return link


def _text(fragment):
    """Words from a bit of HTML: line breaks kept, tags dropped, entities read."""
    fragment = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    fragment = re.sub(r"<[^>]+>", "", fragment)
    lines = [" ".join(line.split()) for line in html.unescape(fragment).splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _meta(page, name):
    for pattern in (rf'<meta[^>]+(?:property|name)="{re.escape(name)}"[^>]+content="([^"]*)"',
                    rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{re.escape(name)}"'):
        match = re.search(pattern, page, re.I)
        if match:
            return html.unescape(match[1]).strip()
    return ""


def _oembed(endpoint, link):
    _final, _type, data = _get(f"{endpoint}?{urllib.parse.urlencode({'url': link, 'format': 'json'})}", accept="application/json")
    found = json.loads(data.decode("utf-8", "replace"))
    return {"title": found.get("title") or "", "author": found.get("author_name") or "", "author_url": found.get("author_url") or "",
            "still": found.get("thumbnail_url") or ""}


def _instagram(link):
    _final, _type, data = _get(link.embed)
    page = data.decode("utf-8", "replace")
    found = {}
    author = re.search(r'class="(?:CaptionUsername|UsernameText)"[^>]*>([^<]+)<', page)
    if author:
        found["author"] = html.unescape(author[1]).strip()
        found["author_url"] = f"https://www.instagram.com/{found['author']}/"
    caption = re.search(r'class="Caption">\s*<a[^>]*class="CaptionUsername"[^>]*>.*?</a>(.*?)<div class="CaptionComments"', page, re.S)
    if caption:
        found["title"] = _text(caption[1])
    still = re.search(r'class="EmbeddedMediaImage"[^>]*src="([^"]+)"', page) or re.search(r'<img[^>]+src="([^"]+)"[^>]+class="EmbeddedMediaImage"', page)
    if still:
        found["still"] = html.unescape(still[1])
    return found


def _preview_tags(link):
    """A page's own preview (the Open Graph tags a link preview uses)."""
    _final, kind, data = _get(link.url)
    if kind and "html" not in kind:
        return {}
    page = data.decode("utf-8", "replace")
    title, words = _meta(page, "og:title"), _meta(page, "og:description")
    if not title:
        match = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
        title = _text(match[1]) if match else ""
    found = {"still": _meta(page, "og:image") or _meta(page, "twitter:image")}
    if link.platform == "facebook":
        # "2.8M views · 1.3K reactions | How to share | Page | Facebook": the caption is the description.
        bits = [bit.strip() for bit in title.split(" | ") if bit.strip() and bit.strip() != "Facebook"
                and not re.search(r"\b(views|reactions|likes|comments)\b", bit)]
        found["title"] = words or (bits[0] if bits else "")
        if len(bits) > 1:
            found["author"] = bits[-1]
    else:
        found["title"] = "\n".join(part for part in (title, words) if part)
        found["author"] = _meta(page, "og:site_name")
    return found


def read(link):
    """What the platform says about a video without signing in: {title, author, author_url, still} (the still's
    address), or {} when it won't say (a private post, a blocked page, no answer in time)."""
    try:
        if link.platform == "tiktok" and link.video_id:
            return _oembed("https://www.tiktok.com/oembed", link.url)
        if link.platform == "youtube" and link.video_id:
            found = _oembed("https://www.youtube.com/oembed", link.url)
            found["still"] = f"https://i.ytimg.com/vi/{link.video_id}/hqdefault.jpg"
            return found
        if link.platform == "instagram" and link.embed:
            return _instagram(link)
        return _preview_tags(link)
    except (LinkError, stay_import.PageError, ValueError, UnicodeError) as exc:
        log.info("Couldn't read the %s video %s: %s", link.platform, link.url, exc)
        return {}


def keep_still(video, address):
    """Download the video's still and keep it with the video (lists show it without asking the platform). False if not."""
    if not address or not address.startswith("https://"):
        return False
    try:
        _final, kind, data = _get(address, accept="image/*", limit=MAX_STILL)
    except (LinkError, stay_import.PageError) as exc:
        log.info("Couldn't fetch the still for video %s: %s", video.pk, exc)
        return False
    if kind not in STILL_TYPES or not data:
        return False
    video.still.save(f"still{STILL_TYPES[kind]}", ContentFile(data), save=False)
    return True


# ---------- saving ----------


def save(text, user, trip=None, note="", tags=""):
    """Save the video linked in `text` (shared words or a pasted link) for `trip`, or in `user`'s inbox, with `note` as
    its first note. Returns (video, created): a link already saved there is the one already saved (with the note added).
    LinkError when the words hold no link."""
    url = link_in(text)
    if not url:
        raise LinkError("There's no link there. In the app, press Share, then Copy link, and paste it here.")
    link = parse(url)
    if link.resolve:
        link = resolve(link)
    same = Video.objects.filter(url=link.url, **({"trip": trip} if trip else {"trip__isnull": True, "saved_by": user})).first()
    if same:
        add_note(same, user, note)
        if tags:
            same.tags = clean_tags(", ".join(same.tag_list + clean_tags(tags).split(", ")))
        same.save()
        return same, False
    found = read(link)
    if link.account and not found.get("author"):   # TikTok tells some servers nothing but its player: the link names the account
        found["author"], found["author_url"] = f"@{link.account}", f"https://www.tiktok.com/@{link.account}"
    video = Video(trip=trip, saved_by=user, platform=link.platform, url=link.url[:600], video_id=link.video_id[:100],
                  embed_url=link.embed[:800], tall=link.tall, title=(found.get("title") or "")[:5000],
                  author=(found.get("author") or "")[:200], author_url=_https(found.get("author_url"))[:600],
                  tags=clean_tags(tags))
    keep_still(video, found.get("still") or "")
    video.save()
    add_note(video, user, note)
    return video, True


NOTE_LENGTH = 1000


def add_note(video, user, text):
    """A note on the video by `user` (what's in it): None when it's empty, or the same as one already there."""
    text = str(text or "").strip()[:NOTE_LENGTH].strip()
    if not text or video.notes.filter(text=text).exists():
        return None
    return VideoNote.objects.create(video=video, user=user, text=text)


MAX_PICTURE = 10_000_000
PICTURE_SIGNS = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"), (b"GIF87a", ".gif"), (b"GIF89a", ".gif"))


class PictureError(Exception):
    """A chosen picture the planner can't keep; the message says why, for the person who chose it."""


def take_picture(video, upload):
    """Keep a picture someone chose (a screenshot of the video, say) as the video's still, in place of any other. Only a
    JPEG, PNG, WebP or GIF, as its first bytes show, of at most 10 MB. PictureError otherwise."""
    if not upload:
        raise PictureError("Choose a picture first.")
    if upload.size > MAX_PICTURE:
        raise PictureError("That picture is too big (10 MB at most). A screenshot is plenty.")
    data = upload.read()
    ext = next((ext for sign, ext in PICTURE_SIGNS if data.startswith(sign)), "")
    if not ext and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = ".webp"
    if not ext:
        raise PictureError("That isn't a picture the planner can show: choose a JPEG or PNG, such as a screenshot.")
    if video.still:
        video.still.delete(save=False)
    video.still.save(f"still{ext}", ContentFile(data), save=False)
    video.save(update_fields=["still", "updated_at"])


def drop_picture(video):
    if video.still:
        video.still.delete(save=False)
        video.save(update_fields=["still", "updated_at"])


def _https(url):
    return url if str(url or "").startswith("https://") else ""


def clean_tags(text):
    """Tags as kept: lower case, separated by commas ("Food, #nightMarket" -> "food, nightmarket"); at most 10."""
    tags = []
    for tag in re.split(r"[,#\n]", str(text or "")):
        tag = " ".join(tag.split()).lower()[:30]
        if tag and tag not in tags:
            tags.append(tag)
    return ", ".join(tags[:10])


def visible_to(user):
    """The videos this person may see: those in trips they plan, and their own inbox."""
    return Video.objects.filter(Q(trip__in=Trip.objects.owned_by(user)) | Q(trip__isnull=True, saved_by=user))


def inbox(user):
    return Video.objects.filter(trip__isnull=True, saved_by=user)


def save_url(request):
    """The full address of the Save page, for the iPhone Shortcut (it adds the shared link, encoded, after "?u=")."""
    return request.build_absolute_uri(reverse("manage:video_save")) + "?u="


# ---------- votes ----------


def vote(video, user, choice):
    """Set (or, with "", take back) this person's vote."""
    if choice in VideoVote.Choice.values:
        VideoVote.objects.update_or_create(video=video, user=user, defaults={"choice": choice})
    else:
        VideoVote.objects.filter(video=video, user=user).delete()


def tally(videos, user):
    """Each video's .score (Must do 2, Maybe 1, Skip −1), .mine (this person's vote), .counts ({choice: [names]}),
    .buttons ([(choice, label, names)], for its page), .lead ("Must do · 2": the most-given vote, for its card) and
    .saved_name (who saved it, as the other planners know them), and .note_list: its notes, each with .by (who wrote it:
    "You", or their name) and .mine (theirs to remove)."""
    from .models import person_name

    for video in videos:
        video.score, video.mine, video.counts = 0, "", {choice: [] for choice in VideoVote.Choice.values}
        for each in video.votes.all():
            video.score += SCORES.get(each.choice, 0)
            video.counts[each.choice].append("You" if each.user_id == user.pk else person_name(each.user))
            if each.user_id == user.pk:
                video.mine = each.choice
        video.buttons = [(choice, label, video.counts[choice]) for choice, label in VideoVote.Choice.choices]
        top = next(((choice, label, names) for choice, label, names in video.buttons if names), None)
        video.lead = (top[0], f"{top[1]} · {len(top[2])}") if top else None
        saver = video.saved_by if video.saved_by_id else None
        video.saved_name = "you" if video.saved_by_id == user.pk else (person_name(saver) if saver else "")
        video.note_list = list(video.notes.all())
        for note in video.note_list:
            note.mine = note.user_id == user.pk or note.user_id is None   # a note by someone no longer here: anyone may tidy it
            note.by = "You" if note.user_id == user.pk else (person_name(note.user) if note.user_id else "")
    return videos


# ---------- places ----------


def caption_for_claude(video):
    """What Claude reads to find the places: the platform, account, caption and the planners' notes (never the trip). Without
    a caption (TikTok shows some servers only its player), Claude looks for it on the web."""
    parts = [f"Platform: {video.get_platform_display()}", f"Link: {video.url}"]
    if video.author:
        parts.append(f"Posted by: {video.author}")
    if video.title:
        parts.append(f"Caption:\n{video.title[:4000]}")
    else:
        parts.append("Caption: not given. Search the web for this video's link (or its account and words) to find it.")
    notes = notes_text(video)
    if notes:
        parts.append(f"Notes from the people planning the trip, on what's in it:\n{notes[:1500]}")
    return "\n\n".join(parts)


def notes_text(video):
    """Its notes as one piece of text, a line each (oldest first)."""
    return "\n".join(f"- {note.text}" for note in video.notes.all())


def find_places(video, started=None, budget=26):
    """Have Claude name the places the video shows, then pin each on the map (by its local name first, as activities
    are). Claude's answer is kept (claude_read), so asking again only pins those the map couldn't find in time.
    Returns how many places it found, or None when Claude is off or didn't answer."""
    started = started or time.monotonic()
    answer = claude_read.video_places(caption_for_claude(video), timeout=max(0, budget - 6 - (time.monotonic() - started)))
    if not answer:
        return None
    pinned = {(p.get("name"), p.get("city")): p.get("place") for p in video.places or []}
    places = []
    for found in answer.get("places", [])[:6]:
        found["place"] = pinned.get((found.get("name"), found.get("city")))
        if not found["place"] and time.monotonic() - started < budget - 2:
            place = _pin(found)
            found["place"] = place.pk if place else None
        places.append(found)
    video.places = places
    video.summary = (answer.get("summary") or "")[:300]
    if not video.title and answer.get("caption"):
        video.title = answer["caption"][:5000]
    first = next((p["place"] for p in places if p.get("place")), None)
    if first and not video.place_id:
        video.place_id = first
    video.places_at = timezone.now()
    video.save()
    return len(places)


def _pin(found):
    queries = []
    if found.get("name_local"):
        queries.append(found["name_local"])
    if found.get("name"):
        queries.append(", ".join(part for part in (found["name"], found.get("city")) if part))
    if found.get("address"):
        queries.append(", ".join(part for part in (found["address"], found.get("city")) if part and part not in found["address"]))
    country = found.get("country", "") if re.match(r"^[A-Z]{2}$", found.get("country", "")) else ""
    for query in queries:
        try:
            results = geocode.search(query, limit=1, country=country)
        except Exception as exc:  # the map search is busy or down: leave it unpinned
            log.info("Couldn't pin %r: %s", query, exc)
            return None
        if results:
            kind = Place.Kind.HOTEL if found.get("kind") == "stay" else Place.Kind.ATTRACTION
            return geocode.save_result(results[0], kind=kind, name=(found.get("name") or results[0]["name"])[:200],
                                       name_local=(found.get("name_local") or None))
    return None


def found_places(video):
    """Claude's places with their Place (or None), and a label for their kind, for the video's page."""
    ids = [p.get("place") for p in video.places or [] if p.get("place")]
    known = Place.objects.in_bulk(ids)
    return [dict(p, index=i, pinned=known.get(p.get("place")), kind_label=PLACE_KINDS.get(p.get("kind"), "Place"))
            for i, p in enumerate(video.places or [])]


def map_pins(trip):
    """The trip's videos' pinned places, for the itinerary map (planners only)."""
    pins, seen = [], set()
    videos = trip.videos.exclude(places=[]).only("pk", "title", "author", "platform", "places")
    for video in videos:
        for found in video.places or []:
            if found.get("place"):
                seen.add(found["place"])
    known = Place.objects.in_bulk(seen)
    for video in videos:
        for found in video.places or []:
            place = known.get(found.get("place"))
            if place:
                pins.append({"lat": place.lat, "lon": place.lon, "name": found.get("name") or place.name,
                             "why": found.get("why", ""), "video": video.heading, "platform": video.get_platform_display(),
                             "url": video.get_absolute_url()})
    return pins


def activity_initial(video, index=None):
    """What a new activity made from the video starts with: the place Claude found (or the video's own words)."""
    found = (video.places or [])[index] if index is not None and 0 <= index < len(video.places or []) else None
    initial = {"links": f"{video.get_platform_display()} video | {video.url}"}
    if found:
        initial["title"] = (found.get("name") or video.heading)[:200]
        initial["name_local"] = (found.get("name_local") or "")[:200]
        initial["address"] = (found.get("address") or "")[:300]
        initial["description"] = (found.get("why") or "")[:500]
        if found.get("place"):
            initial["place"] = Place.objects.filter(pk=found["place"]).first()
    else:
        initial["title"] = video.heading[:200]
        if video.place_id:
            initial["place"] = video.place
    notes = notes_text(video)
    if notes:
        initial["private_notes"] = notes
    return initial
