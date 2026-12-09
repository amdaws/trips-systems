"""Inspiration pages (journeys/videos.py): a trip's saved videos, the inbox, the Save page the iPhone Shortcut opens, and
each video's own page (its player, votes, notes and tags, the places Claude found, and Make it an activity). Its notes
(what's in it) are under its card too, added there without leaving the page."""

import mimetypes
import time

from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import claude_read, videos
from .manage_views import _context, _next_url, _trip, staff_required
from .models import Trip, Video, VideoNote, VideoVote

LAST_TRIP = "inspiration:trip"   # the session remembers the trip last saved to, for the next Save
SORTS = {"votes": "Most wanted", "new": "Newest"}


def _video(request, video_pk):
    return get_object_or_404(videos.visible_to(request.user).select_related("trip", "place", "item__day", "saved_by")
                             .prefetch_related("votes__user", "notes__user"), pk=video_pk)


def _cards(request, queryset):
    found = list(queryset.select_related("saved_by", "place", "item__day").prefetch_related("votes__user", "notes__user"))
    return videos.tally(found, request.user)


def _trips(request):
    """This person's trips for the Move and Save choices: upcoming first, then the rest, newest first."""
    from datetime import date

    trips = list(Trip.objects.owned_by(request.user).order_by("-start_date"))
    ahead = sorted((t for t in trips if t.end_date >= date.today()), key=lambda t: t.start_date)
    return ahead + [t for t in trips if t.end_date < date.today()]


@staff_required
def trip_videos(request, pk):
    """A trip's Inspiration: its saved videos as cards, by votes or newest, filtered by a tag."""
    trip = _trip(request, pk)
    cards = _cards(request, trip.videos.all())
    tags = sorted({tag for video in cards for tag in video.tag_list})
    tag = request.GET.get("tag", "")
    if tag:
        cards = [video for video in cards if tag in video.tag_list]
    sort = request.GET.get("sort") if request.GET.get("sort") in SORTS else "votes"
    if sort == "votes":
        cards.sort(key=lambda v: (-v.score, -v.created_at.timestamp()))
    return render(request, "manage/inspiration.html", _context(
        trip, "inspiration", videos=cards, tags=tags, tag=tag, sort=sort, sorts=SORTS,
        inbox_count=videos.inbox(request.user).count(), total=trip.videos.count()))


@staff_required
def inbox(request):
    """Videos saved without a trip, waiting to be moved into one; how to set up the iPhone's Share button."""
    return render(request, "manage/inspiration_inbox.html", {
        "videos": _cards(request, videos.inbox(request.user)), "trips": _trips(request), "save_url": videos.save_url(request)})


@staff_required
def save(request):
    """Where the iPhone Shortcut (and the paste boxes) bring a video's link. GET: the link, and where to save it (the inbox
    or a trip, the last one chosen ready), with a note and tags. POST: save it, and open it."""
    trips = _trips(request)
    if request.method == "POST":
        text = request.POST.get("u", "")
        where = request.POST.get("trip", "")
        trip = next((t for t in trips if str(t.pk) == where), None)
        if where and where != "inbox" and trip is None:
            raise Http404
        try:
            video, created = videos.save(text, request.user, trip, note=request.POST.get("note", ""), tags=request.POST.get("tags", ""))
        except videos.LinkError as exc:
            messages.error(request, str(exc))
            return redirect(_next_url(request, reverse("manage:video_save") + "?u=" + _quoted(text)))
        private = created and not (video.title or video.still or video.platform == Video.Platform.TIKTOK)
        if request.FILES.get("picture"):
            try:
                videos.take_picture(video, request.FILES["picture"])
            except videos.PictureError as exc:
                messages.warning(request, f"Saved without the picture: {exc}")
        request.session[LAST_TRIP] = trip.pk if trip else "inbox"
        place = f"'{trip.title}'" if trip else "your inspiration inbox"
        if created:
            messages.success(request, f"Saved to {place}." + (" The platform didn't share its details: it may be private." if private else ""))
        else:
            messages.info(request, f"Already saved to {place}.")
        return redirect(_next_url(request, video.get_absolute_url()))
    text = request.GET.get("u", "")
    url = videos.link_in(text)
    link = None
    if url:
        try:
            link = videos.parse(url)
        except videos.LinkError:
            link = None
    last = request.session.get(LAST_TRIP)
    chosen = request.GET.get("trip") or (str(last) if last else "inbox")
    if chosen not in [str(t.pk) for t in trips]:
        chosen = "inbox"
    return render(request, "manage/inspiration_save.html", {
        "text": text, "url": url, "link": link, "platform": Video.Platform(link.platform).label if link else "",
        "trips": trips, "chosen": chosen, "tag_choices": videos.SUGGESTED_TAGS})


def _quoted(text):
    import urllib.parse

    return urllib.parse.quote(str(text or "")[:2000], safe="")


@staff_required
def video(request, video_pk):
    """One video: its player, what it says, the votes, the note and tags, the places Claude found, and what to do."""
    item = _video(request, video_pk)
    videos.tally([item], request.user)
    trip = item.trip
    tags = sorted(set(videos.SUGGESTED_TAGS) | ({t for v in trip.videos.all() for t in v.tag_list} if trip else set()))
    context = {"video": item, "places": videos.found_places(item), "trips": _trips(request), "choices": VideoVote.Choice,
               "tag_choices": [t for t in tags if t not in item.tag_list], "claude": claude_read.enabled()}
    if trip:
        return render(request, "manage/video.html", _context(trip, "inspiration", **context))
    return render(request, "manage/video.html", context)


@staff_required
def video_still(request, video_pk):
    item = _video(request, video_pk)
    if not item.still:
        raise Http404
    try:
        handle = item.still.open("rb")
    except FileNotFoundError:
        raise Http404
    response = FileResponse(handle, content_type=mimetypes.guess_type(item.still.name)[0] or "image/jpeg")
    response["Cache-Control"] = "private, max-age=604800"
    return response


def _back(request, item):
    return redirect(_next_url(request, item.get_absolute_url()))


@staff_required
@require_POST
def video_vote(request, video_pk):
    item = _video(request, video_pk)
    if item.trip_id is None:   # an inbox video has only its saver: votes are for a trip's planners
        return _back(request, item)
    choice = request.POST.get("choice", "")
    videos.vote(item, request.user, "" if choice == request.POST.get("mine") else choice)
    return _back(request, item)


@staff_required
@require_POST
def video_picture(request, video_pk):
    """A picture chosen for the video (a screenshot of it: TikTok shares none with the planner), or, with "remove", none."""
    item = _video(request, video_pk)
    if request.POST.get("remove"):
        videos.drop_picture(item)
        messages.success(request, "Picture removed.")
        return _back(request, item)
    try:
        videos.take_picture(item, request.FILES.get("picture"))
    except videos.PictureError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Picture added.")
    return _back(request, item)


@staff_required
@require_POST
def video_edit(request, video_pk):
    item = _video(request, video_pk)
    item.tags = videos.clean_tags(request.POST.get("tags", ""))
    item.save(update_fields=["tags", "updated_at"])
    messages.success(request, "Saved the tags.")
    return _back(request, item)


def _notes(request, item):
    """After a note is added or removed: from inspiration.js (which sends it without leaving the page, so a playing video
    keeps playing), the redrawn notes; otherwise back to the page it was sent from."""
    if request.headers.get("X-Requested-With") == "fetch":
        item = _video(request, item.pk)
        videos.tally([item], request.user)
        return render(request, "manage/_video_notes.html", {"video": item, "next": _next_url(request, ""),
                                                            "page": request.POST.get("page") == "1"})
    return _back(request, item)


@staff_required
@require_POST
def video_note_add(request, video_pk):
    item = _video(request, video_pk)
    videos.add_note(item, request.user, request.POST.get("text", ""))
    return _notes(request, item)


@staff_required
@require_POST
def video_note_delete(request, video_pk, note_pk):
    """Only whoever wrote a note removes it (a note by someone no longer here, anyone who sees the video)."""
    item = _video(request, video_pk)
    note = get_object_or_404(VideoNote, pk=note_pk, video=item)
    if note.user_id in (None, request.user.pk):
        note.delete()
    elif request.headers.get("X-Requested-With") != "fetch":
        messages.error(request, "Only whoever wrote a note can remove it.")
    return _notes(request, item)


@staff_required
@require_POST
def video_move(request, video_pk):
    """Into one of this person's trips, or back to their inbox (only their own: another planner's stays in the trip)."""
    item = _video(request, video_pk)
    where = request.POST.get("trip", "")
    if where == "inbox":
        if item.saved_by_id != request.user.pk:
            messages.error(request, "Only whoever saved it can take it back to their inbox.")
            return _back(request, item)
        item.trip = None
    else:
        trip = get_object_or_404(Trip.objects.owned_by(request.user), pk=where if where.isdigit() else 0)
        if trip.videos.filter(url=item.url).exclude(pk=item.pk).exists():
            messages.info(request, f"'{trip.title}' already has this video.")
            return _back(request, item)
        item.trip = trip
    if item.item_id and (item.trip_id is None or item.item.day.trip_id != item.trip_id):
        item.item = None   # the activity made from it stays in its own trip
    item.save()
    messages.success(request, f"Moved to '{item.trip.title}'." if item.trip else "Moved to your inspiration inbox.")
    return _back(request, item)


@staff_required
@require_POST
def video_places(request, video_pk):
    """Have Claude find the places the video shows, and pin them on the map."""
    started = time.monotonic()
    item = _video(request, video_pk)
    if not claude_read.enabled():
        messages.error(request, "Claude isn't set up on this planner.")
        return _back(request, item)
    found = videos.find_places(item, started=started)
    if found is None:
        messages.error(request, "Claude didn't answer in time. Try again in a moment.")
    elif found == 0:
        messages.info(request, "Claude couldn't tell which places it shows from its caption. Add a note naming them, "
                               "and try again.")
    else:
        unpinned = sum(1 for p in item.places if not p.get("place"))
        messages.success(request, f"Found {found} place{'s' if found != 1 else ''}." + (
            f" {unpinned} couldn't be found on the map yet: press Find the places again." if unpinned else ""))
    return _back(request, item)


@staff_required
@require_POST
def video_delete(request, video_pk):
    item = _video(request, video_pk)
    trip = item.trip
    if item.still:
        item.still.delete(save=False)
    item.delete()
    messages.success(request, "Video removed.")
    return redirect(reverse("manage:trip_videos", args=[trip.pk]) if trip else reverse("manage:inspiration"))
