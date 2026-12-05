"""Moving a plan in the itinerary's day panel (js/day-moves.js, manage_views.day_move): an activity, or the hotel you
arrive at, picked up and dropped between two other plans takes a time that fits there (Aaron, 5 Dec 2026). It starts
when the plan above it ends, or an hour after that one starts if it has no end, keeping its own length; dropped at the
top, it ends when the first plan starts. Where that leaves no room before the next plan, it goes halfway between the
two. Journeys never move: they keep their booked times. Times are rounded to 5 minutes, within the day.

The hotel you arrive at moves by its planned arrival (Stay.arrival_time); its booked check-in time stays as it is. An
activity's new time is saved as any edit is, so the trip's "Recently updated" list and the calendars have it."""

from datetime import time

from django.db import transaction

from .models import Item, Stay

STEP = 5  # minutes
HOUR = 60
LAST = 23 * 60 + 55


class Stale(Exception):
    """The day the page showed is no longer the day as stored (changed in another tab, or by someone else)."""


def minutes(value):
    return None if value is None else value.hour * 60 + value.minute


def clock(total):
    return time(total // 60, total % 60)


def fit(before, after, length):
    """Where something `length` minutes long (None: no end) goes when dropped after `before` and before `after`
    (each {"at": minutes, "end": minutes or None}, or None at either end of the day): its start, in minutes."""
    if before:
        start = before["end"] if before["end"] is not None else before["at"] + HOUR
        start = -(-start // STEP) * STEP   # rounded up: never before the plan above ends
    elif after:
        start = (after["at"] - (length or HOUR)) // STEP * STEP
    else:
        return None
    if after and start >= after["at"]:   # no room before the next plan: halfway between them
        low = before["at"] if before else 0
        start = max(low, (low + (after["at"] - low) // 2) // STEP * STEP)
    return min(max(start, 0), LAST)


def _span(event):
    return {"at": minutes(event["at"]), "end": minutes(event["end"])}


def move(day, moved, order):
    """Move `moved` ("item:12" or "stay:3") of `day` (presenters.planner_days) to where it is in `order`, the day's
    timeline keys as the page now shows them. Returns (what it was, its new time) as {"start", "end"} or {"arrival"}
    for undo(). Raises Stale if `order` isn't the day's own plans, KeyError if `moved` can't move."""
    events = {event["key"]: event for event in day["events"]}
    if sorted(order) != sorted(events) or len(set(order)) != len(order):
        raise Stale
    event = events[moved]
    if not event["movable"]:
        raise KeyError(moved)
    at = order.index(moved)
    before = _span(events[order[at - 1]]) if at > 0 else None
    after = _span(events[order[at + 1]]) if at + 1 < len(order) else None
    with transaction.atomic():
        if event["kind"] == "check_in":
            stay = Stay.objects.select_for_update().get(pk=event["obj"].pk)
            was = {"arrival": stay.arrival_time}
            start = fit(before, after, None)
            if start is not None:
                new = clock(start)
                Stay.objects.filter(pk=stay.pk).update(arrival_time=None if new == stay.check_in_time else new)
            return was, ({"arrival": clock(start)} if start is not None else was)
        item = Item.objects.select_for_update().get(pk=event["obj"].pk)
        was = {"start": item.start_time, "end": item.end_time}
        length = minutes(item.end_time) - minutes(item.start_time) if item.start_time and item.end_time and item.end_time > item.start_time else None
        start = fit(before, after, length)
        if start is not None:
            item.start_time = clock(start)
            if length:
                item.end_time = clock(min(start + length, 23 * 60 + 59))
            item.save()   # as an edit: the trip's list of changes and the calendars have it
        # Activities at the same time keep the order they were dropped in.
        for index, key in enumerate(k for k in order if k.startswith("item:")):
            Item.objects.filter(pk=int(key.split(":")[1]), day=item.day).update(order=index)
        return was, {"start": item.start_time, "end": item.end_time}


def undo(trip, moved, was):
    """Put a moved plan back as it was (move()'s first answer, from the page)."""
    kind, _, pk = moved.partition(":")
    if kind == "stay":
        stay = Stay.objects.get(pk=int(pk), trip=trip)
        Stay.objects.filter(pk=stay.pk).update(arrival_time=was.get("arrival"))
        return
    item = Item.objects.get(pk=int(pk), day__trip=trip)
    item.start_time, item.end_time = was.get("start"), was.get("end")
    item.save()
