"""The daily email to the people planning a trip: what was added, changed and removed since the last one (Aaron, 7 Dec 2026).

Each morning at TRIP_UPDATES_HOUR (site time), every trip with "Email a daily summary of changes" ticked gets one email
covering what changed since the last one. It goes to everyone planning the trip (whoever started it and its co-organisers)
who hasn't stopped them for themselves (TripEmailChoice). Nothing goes on a day without changes. The trip's settings page
shows the next one and can send it at once, to everyone or to yourself only.

What changed comes from the trip's change list (changes.py: every transport, stay and activity added, changed or removed,
and the trip's own name, dates and description), with who made each change and what it looked like before. A plan touched
several times reads as one line: added (with its details), changed (each detail, was and now) or removed (what it was). A
plan added and removed again in between, or changed and changed back, isn't news.

In the Hub, the Hub sends it (core/hub.send_email: the planner names the people, the Hub has their addresses); on the
planner's own server, Django's email settings.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from core import hub

from . import changes
from .models import BookingStatus, Block, Leg, Stay, Trip, TripChange, TripEmailChoice, person_name

log = logging.getLogger("journeys")

LONGEST = 160            # characters of a description or note shown before it's cut short
ACTIONS = [("changed", "Changed"), ("added", "Added"), ("removed", "Removed")]
KIND_ORDER = {TripChange.Kind.TRIP: 0, TripChange.Kind.LEG: 1, TripChange.Kind.STAY: 2, TripChange.Kind.ITEM: 3}


# ---------- how values read ----------


def _day(value, year=False):
    if not value:
        return ""
    d = date.fromisoformat(value[:10])
    return d.strftime("%a %-d %b %Y" if year else "%a %-d %b")


def _clock(value):
    return value[:5] if value else ""


def _span(a, b, joiner="–"):
    return joiner.join(x for x in (a, b) if x) if a != b else a


def _short(text):
    text = " ".join((text or "").split())
    return text if len(text) <= LONGEST else text[: LONGEST - 1].rstrip() + "…"


def _status(value):
    return BookingStatus(value).label if value in BookingStatus.values else value


def _stay_kind(value):
    return Stay.Kind(value).label if value in Stay.Kind.values else value


def _block(value):
    return Block(value).label.split(" (")[0] if value in Block.values else value


def _stay_times(value):
    check_in, _, check_out = (value or "").partition(" ")
    parts = [f"check-in {_clock(check_in)}" if check_in else "", f"check-out {_clock(check_out)}" if check_out else ""]
    return ", ".join(p for p in parts if p)


def _trip_dates(start, end):
    if not (start and end):
        return ""
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    return f"{a:%a %-d %b} – {b:%a %-d %b %Y}"


# What each kind of plan is called, how its details read, and which of the snapshot's values each detail is made of
# (changes.state(): "public" and "private" together). Each detail: (label, keys, how it reads from the merged values).
DETAILS = {
    TripChange.Kind.LEG: [
        ("Type", ["mode"], lambda v: v.get("mode_label", "")),
        ("Route", ["from", "to"], lambda v: _span(v.get("from", ""), v.get("to", ""), " → ")),
        ("Stations", ["stations"], lambda v: v.get("stations", "")),
        ("Date", ["depart_date", "arrive_date"], lambda v: _span(_day(v.get("depart_date")), _day(v.get("arrive_date")), " → ")),
        ("Times", ["depart_time", "arrive_time"], lambda v: _span(_clock(v.get("depart_time")), _clock(v.get("arrive_time")))),
        ("Operator", ["operator"], lambda v: v.get("operator", "")),
        ("Number", ["number"], lambda v: v.get("number", "")),
        ("Class", ["seat_class"], lambda v: v.get("seat_class", "")),
        ("Status", ["status"], lambda v: _status(v.get("status", ""))),
        ("Note", ["note"], lambda v: _short(v.get("note", ""))),
    ],
    TripChange.Kind.STAY: [
        ("Name", ["label"], lambda v: v.get("label", "")),
        ("Type", ["kind"], lambda v: _stay_kind(v.get("kind", ""))),
        ("City", ["city"], lambda v: v.get("city", "")),
        ("Dates", ["check_in", "check_out"], lambda v: _span(_day(v.get("check_in")), _day(v.get("check_out")), " – ")),
        ("Times", ["times"], lambda v: _stay_times(v.get("times"))),
        ("Where", ["property"], lambda v: v.get("property", "")),
        ("Address", ["address"], lambda v: _short(v.get("address", ""))),
        ("Status", ["status"], lambda v: _status(v.get("status", ""))),
    ],
    TripChange.Kind.ITEM: [
        ("Name", ["title"], lambda v: v.get("title", "")),
        ("Day", ["date"], lambda v: _day(v.get("date"))),
        ("Time", ["block", "start_time", "end_time"],
         lambda v: _span(_clock(v.get("start_time")), _clock(v.get("end_time"))) or _block(v.get("block", ""))),
        ("Place", ["place"], lambda v: v.get("place", "")),
        ("Address", ["address"], lambda v: _short(v.get("address", ""))),
        ("Description", ["description"], lambda v: _short(v.get("description", ""))),
        ("Links", ["links"], lambda v: _short(" · ".join(line.split("|")[0].strip() for line in (v.get("links") or "").splitlines() if line.strip()))),
        ("Notes", ["notes"], lambda v: _short(v.get("notes", ""))),
        ("Status", ["status"], lambda v: _status(v.get("status", ""))),
    ],
    TripChange.Kind.TRIP: [
        ("Name", ["title"], lambda v: v.get("title", "")),
        ("Dates", ["start_date", "end_date"], lambda v: _trip_dates(v.get("start_date"), v.get("end_date"))),
        ("Who can see it", ["visibility"], lambda v: Trip.Visibility(v["visibility"]).label.split(":")[0] if v.get("visibility") in Trip.Visibility.values else ""),
        ("Introduction", ["summary"], lambda v: _short(v.get("summary", ""))),
    ],
}


def _values(snapshot):
    return {**(snapshot.get("public") or {}), **(snapshot.get("private") or {})}


def _badge(kind, v):
    if kind == TripChange.Kind.LEG:
        return v.get("mode_label") or "Transport", v.get("mode") or "other"
    if kind == TripChange.Kind.STAY:
        return _stay_kind(v.get("kind", "")) if v.get("kind") not in ("", "other") else "Stay", "stay"
    if kind == TripChange.Kind.ITEM:
        return "Activity", "activity"
    return "Trip", "trip"


def _title(kind, v):
    if kind == TripChange.Kind.LEG:
        return _span(v.get("from", ""), v.get("to", ""), " → ")
    if kind == TripChange.Kind.STAY:
        label, city = v.get("label", ""), v.get("city", "")
        return label + (f" · {city}" if city and city not in label else "")
    return v.get("title", "")


def _when(kind, v):
    if kind == TripChange.Kind.LEG:
        times = _span(_clock(v.get("depart_time")), _clock(v.get("arrive_time")))
        return " · ".join(x for x in (_day(v.get("depart_date")), times) if x)
    if kind == TripChange.Kind.STAY:
        nights = ""
        if v.get("check_in") and v.get("check_out"):
            n = (date.fromisoformat(v["check_out"]) - date.fromisoformat(v["check_in"])).days
            nights = f"{n} night{'s' if n != 1 else ''}"
        return " · ".join(x for x in (_span(_day(v.get("check_in")), _day(v.get("check_out")), " – "), nights) if x)
    if kind == TripChange.Kind.ITEM:
        time = _span(_clock(v.get("start_time")), _clock(v.get("end_time"))) or _block(v.get("block", ""))
        return " · ".join(x for x in (_day(v.get("date")), time) if x)
    return ""   # the trip itself: its dates are among what changed, when they did


def _booked(v):
    return "Booked" if v.get("status") == BookingStatus.BOOKED else ""   # planned is the usual: not worth saying


def _facts(kind, v):
    """The details worth having of a plan added or removed, besides its title and when."""
    if kind == TripChange.Kind.LEG:
        facts = [" ".join(x for x in (v.get("operator", ""), v.get("number", "")) if x)]
        if v.get("stations") and v.get("stations") != _title(kind, v):
            facts.append(v["stations"])
        facts += [v.get("seat_class", ""), _booked(v), _short(v.get("note", ""))]
    elif kind == TripChange.Kind.STAY:
        facts = [v.get("property", ""), _short(v.get("address", "")), _stay_times(v.get("times")), _booked(v)]
    elif kind == TripChange.Kind.ITEM:
        facts = [v.get("place", ""), _short(v.get("address", "")), _booked(v), _short(v.get("description", ""))]
    else:
        facts = []
    return [f for f in facts if f]


def _sort_key(kind, v):
    on = {TripChange.Kind.LEG: "depart_date", TripChange.Kind.STAY: "check_in", TripChange.Kind.ITEM: "date",
          TripChange.Kind.TRIP: "start_date"}[kind]
    at = {TripChange.Kind.LEG: "depart_time", TripChange.Kind.ITEM: "start_time"}.get(kind)
    return (KIND_ORDER[kind] if kind == TripChange.Kind.TRIP else 9, v.get(on) or "9999", (v.get(at) if at else "") or "99")


def _link(trip, kind, object_id):
    name = {TripChange.Kind.LEG: "manage:leg_edit", TripChange.Kind.STAY: "manage:stay_edit",
            TripChange.Kind.ITEM: "manage:item_edit"}.get(kind)
    path = reverse(name, args=[trip.pk, object_id]) if name else reverse("manage:trip_settings", args=[trip.pk])
    return settings.SITE_ORIGIN + path


# ---------- what changed ----------


@dataclass
class Entry:
    action: str            # added, changed or removed
    kind: str
    badge: str
    mode: str              # for its colour
    title: str
    when: str
    facts: list = field(default_factory=list)      # added or removed: its details
    diffs: list = field(default_factory=list)      # changed: [{"label", "was", "now"}]
    by: str = ""
    link: str | None = None
    sort: tuple = ()


def _entry(trip, group):
    first, last = group[0], group[-1]
    existed, exists = first.action != TripChange.Action.ADDED, last.action != TripChange.Action.REMOVED
    if not existed and not exists:
        return None                                   # added and removed again in between: never there for the email
    names = []
    for change in group:
        if change.by_id and person_name(change.by) not in names:
            names.append(person_name(change.by))
    now = _values(last.data)
    kind = last.kind
    if not existed:
        action, diffs = "added", []
    elif not exists:
        action, diffs = "removed", []
    else:
        action = "changed"
        if first.action == TripChange.Action.CHANGED:
            was_public, was_private = first.data.get("was") or {}, first.data.get("was_private")
        else:
            was_public, was_private = first.data.get("public") or {}, first.data.get("private")
        was = {**was_public, **(was_private or {})}
        touched = {key for change in group for key in change.changed}
        diffs = []
        for label, keys, show in DETAILS[kind]:
            if not touched & set(keys):
                continue
            known = all(key in was for key in keys) and (was_private is not None or all(key in was_public for key in keys))
            before, after = (show(was) if known else None), show(now)
            if known and before == after:
                continue                              # changed and changed back
            diffs.append({"label": label, "was": before, "now": after or "(none)"})
        if not diffs:
            return None
    badge, mode = _badge(kind, now)
    return Entry(action=action, kind=kind, badge=badge, mode=mode, title=_title(kind, now) or badge, when=_when(kind, now),
                 facts=_facts(kind, now) if action != "changed" else [], diffs=diffs, by=", ".join(names),
                 link=None if action == "removed" else _link(trip, kind, last.object_id), sort=_sort_key(kind, now))


def collect(trip, since, until):
    """What changed in the trip between these two moments, as one Entry per plan, in trip order within each action."""
    groups = {}
    for change in trip.changes.filter(created_at__gt=since, created_at__lte=until).select_related("by").order_by("created_at", "id"):
        groups.setdefault((change.kind, change.object_id), []).append(change)
    entries = [e for e in (_entry(trip, group) for group in groups.values()) if e is not None]
    entries.sort(key=lambda e: e.sort)
    return entries


# ---------- the email ----------


def window_start(trip, now):
    """Where the next email starts: when the last one went, else a day back; never further back than the change list keeps."""
    oldest = now - changes.WINDOW
    start = trip.updates_sent_at or (now - timedelta(days=1))
    return max(start, oldest)


def recipients(trip):
    """Everyone planning the trip who hasn't stopped its emails for themselves."""
    off = set(TripEmailChoice.objects.filter(trip=trip, updates=False).values_list("user_id", flat=True))
    return [u for u in trip.planners() if u.is_active and u.pk not in off]


def wants_updates(trip, user):
    choice = TripEmailChoice.objects.filter(trip=trip, user=user).first()
    return choice is None or choice.updates


def set_wants_updates(trip, user, on):
    TripEmailChoice.objects.update_or_create(trip=trip, user=user, defaults={"updates": bool(on)})


def last_send_time(now):
    """The most recent time the daily emails were due (today's TRIP_UPDATES_HOUR, or yesterday's before then)."""
    local = timezone.localtime(now)
    due = local.replace(hour=settings.TRIP_UPDATES_HOUR, minute=0, second=0, microsecond=0)
    return due if local >= due else due - timedelta(days=1)


def next_send_time(now):
    return last_send_time(now) + timedelta(days=1)


def switched_on(trip, now=None):
    """The daily email was just switched on: the first one, at the next send time, covers the changes since the last send
    time (so nothing goes at once, and the morning's changes aren't missed)."""
    trip.updates_sent_at = last_send_time(now or timezone.now())
    trip.save(update_fields=["updates_sent_at"])


def _counts(entries):
    return [(action, label, sum(1 for e in entries if e.action == action)) for action, label in ACTIONS]


def subject(trip, entries):
    parts = [f"{n} {action}" for action, _, n in _counts(entries) if n]
    return f"{trip.title}: {', '.join(parts)}"


def compose(trip, entries, since, now):
    """The email: {"subject", "text", "html", "unsubscribe"}."""
    local_since = timezone.localtime(since)
    today = timezone.localtime(now).date()
    days = (trip.start_date - today).days
    countdown = (f"{days} days to go" if days > 1 else "Tomorrow" if days == 1 else "Today" if days == 0
                 else "Under way" if today <= trip.end_date else "")
    names = [person_name(u) for u in trip.planners()]
    planners = ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)
    settings_url = settings.SITE_ORIGIN + reverse("manage:trip_settings", args=[trip.pk]) + "#emails"
    context = {
        "trip": trip, "since": f"{local_since:%a %-d %b}, {local_since:%H:%M}",
        "dates": f"{trip.start_date:%a %-d %b} – {trip.end_date:%a %-d %b %Y}", "countdown": countdown,
        "counts": [c for c in _counts(entries) if c[2]],
        "sections": [{"action": action, "label": label, "entries": [e for e in entries if e.action == action]}
                     for action, label in ACTIONS if any(e.action == action for e in entries)],
        "trip_url": settings.SITE_ORIGIN + reverse("manage:trip", args=[trip.pk]),
        "settings_url": settings_url, "planners": planners, "total": len(entries),
    }
    return {
        "subject": subject(trip, entries),
        "text": render_to_string("emails/trip_updates.txt", context).strip() + "\n",
        "html": render_to_string("emails/trip_updates.html", context),
        "unsubscribe": settings_url,
    }


@dataclass
class Result:
    entries: int = 0
    sent: list = field(default_factory=list)        # planner accounts it went to
    missed: list = field(default_factory=list)      # planner accounts it could not go to just now
    reachable: bool = True                          # False: the Hub couldn't be asked; try again later


def _deliver(people, message):
    """Send to these planner accounts. Returns (sent, missed, reachable)."""
    if settings.HUB_MODE:
        ids = {hub.hub_id(u): u for u in people if hub.hub_id(u) is not None}
        if not ids:
            return [], list(people), True
        answer = hub.send_email(list(ids), message["subject"], message["text"], message["html"],
                                unsubscribe=message["unsubscribe"], kind="trip-updates")
        if answer is None:
            return [], list(people), False
        sent = [ids[i] for i in answer["sent"] if i in ids]
        return sent, [u for u in people if u not in sent], True
    sent = []
    for user in people:
        if not user.email:
            continue
        mail = EmailMultiAlternatives(message["subject"], message["text"], to=[user.email],
                                      headers={"List-Unsubscribe": f"<{message['unsubscribe']}>"})
        mail.attach_alternative(message["html"], "text/html")
        try:
            mail.send()
            sent.append(user)
        except Exception as error:   # one address failing doesn't stop the rest
            log.warning("Trip update email to %s not sent: %s", user.pk, error)
    return sent, [u for u in people if u not in sent], True


def preview(trip, now=None):
    """The next email as it stands (None when nothing has changed since the last one), and where it starts."""
    now = now or timezone.now()
    since = window_start(trip, now)
    entries = collect(trip, since, now)
    return (compose(trip, entries, since, now) if entries else None), since, entries


def send(trip, now=None, only=None):
    """Send the trip's email of changes since the last one: to everyone who gets them, or `only` these people (a copy for
    yourself, which doesn't count as the trip's email). Returns a Result."""
    now = now or timezone.now()
    message, since, entries = preview(trip, now)
    result = Result(entries=len(entries))
    if message is not None:
        people = only if only is not None else recipients(trip)
        result.sent, result.missed, result.reachable = _deliver(people, message)
    if only is None and result.reachable:
        trip.updates_sent_at = now
        trip.save(update_fields=["updates_sent_at"])
    return result


def send_due(now=None):
    """The morning run (run_jobs): each trip with the daily email on that hasn't had today's yet. Returns [(trip, Result)]."""
    now = now or timezone.now()
    due = last_send_time(now)
    done = []
    for trip in Trip.objects.filter(email_updates=True).filter(Q(updates_sent_at__isnull=True) | Q(updates_sent_at__lt=due)):
        try:
            done.append((trip, send(trip, now)))
        except Exception as error:   # one trip's trouble doesn't hold up the others
            log.exception("Trip update email for trip %s failed: %s", trip.pk, error)
    return done
