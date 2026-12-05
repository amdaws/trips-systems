"""Planner dashboard: everything behind the login (and Cloudflare Access) at /manage/."""

import functools
import hashlib
import json
import math
import mimetypes
import re
import secrets
import urllib.parse
from collections import defaultdict
from pathlib import Path
from datetime import date, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.views.decorators.http import require_GET, require_POST

from core import hub, looks

from . import activity_import, booking_costs, day_moves, booking_import, changes, claude_read, guides, link_details, to_book, trip_check, china_coords, flights, geocode, leg_import, metro, money, nights, presenters, routing, site_links, stay_import, transit
from .forms import (
    BookingImportForm,
    ConfirmationForm,
    BudgetItemForm,
    ChecklistItemForm,
    DayForm,
    DocumentForm,
    ItemForm,
    LegForm,
    PlaceGuideForm,
    StayForm,
    PlanningWithForm,
    TravellerFormSet,
    TripForm,
)
from .models import AddedFrom, Airline, BookingImport, BookingStatus, BudgetItem, ChecklistItem, CoOrganiser, Day, Document, ExchangeRate, Item, Leg, Place, PlaceGuide, Stay, Trip, normalise, person_name
from .search import MODE_KINDS, find_places, match_airport, match_station, parse_leg, place_json

def _may_plan(user):
    """Who may use the private pages: in the Hub, anyone it signed in (the Hub already checked they were given the planner);
    on the planner's own server, its staff, as before."""
    if settings.HUB_MODE:
        return user.is_authenticated and user.is_active
    return user.is_active and user.is_staff


# Kept under its old name: every private page uses it.
staff_required = user_passes_test(_may_plan, login_url="manage:login")


# ---------- helpers ----------


def _trip(request, pk):
    """One of this person's trips (Trip.objects.owned_by); anyone else's is "not found"."""
    return get_object_or_404(Trip.objects.owned_by(request.user), pk=pk)


def _imports(user):
    """This person's bookings inbox: imports that are theirs or attached to one of their trips (and, on the planner's own
    server, imports from before owners existed that have no trip yet)."""
    rule = Q(owner=user) | Q(trip__in=Trip.objects.owned_by(user))
    if not settings.HUB_MODE:
        rule |= Q(owner__isnull=True, trip__isnull=True)
    return BookingImport.objects.filter(rule)


def _context(trip, tab, **extra):
    return {"trip": trip, "tab": tab, **extra}


def _unique_slug(title, exclude_pk=None):
    base = slugify(title)[:90] or "trip"
    slug, n = base, 2
    while Trip.objects.filter(slug=slug).exclude(pk=exclude_pk).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def _sync_days(trip):
    """Make sure there's a Day for every date of the trip; drop empty days outside it."""
    existing = set(trip.days.values_list("date", flat=True))
    new, current = [], trip.start_date
    while current <= trip.end_date:
        if current not in existing:
            new.append(Day(trip=trip, date=current))
        current += timedelta(days=1)
    Day.objects.bulk_create(new)
    outside = trip.days.exclude(date__range=(trip.start_date, trip.end_date)).annotate(n=Count("items"))
    kept = [day for day in outside if day.n]
    outside.filter(n=0).delete()
    return len(new), kept


def _share_links(request, trip):
    absolute = request.build_absolute_uri
    return {
        "public": absolute(reverse("journeys:trip", args=[trip.slug])) if trip.visibility == Trip.Visibility.PUBLIC else None,
        "unlisted": absolute(reverse("journeys:shared_trip", args=[trip.share_token])) if trip.is_shared else None,
        "calendar": absolute(reverse("journeys:private_calendar", args=[trip.calendar_token])),
    }


def _budget_totals(trip):
    """The budget page's figures. Spent is what's been paid; the estimate is that plus the estimated
    costs of stays, transport and activities that are still planned (booking_costs.estimate_for)."""
    items = list(trip.budget_items.select_related("paid_by", "stay", "leg", "item__day"))
    travellers = list(trip.travellers.all())
    for line in items:
        line.plan = booking_costs.plan_of(line)
        line.estimate_value, line.is_planned_estimate = booking_costs.estimate_for(line)
        line.cost_unrecorded = booking_costs.cost_unrecorded(line)  # booked, but what it cost isn't on it yet
        plan = line.plan
        line.when = (plan.check_in_date if isinstance(plan, Stay) else plan.depart_date if isinstance(plan, Leg)
                     else plan.day.date if isinstance(plan, Item) else None)
    actual = sum((i.actual_aud or Decimal(0) for i in items), Decimal(0))
    estimate = sum((i.estimate_value for i in items), Decimal(0))
    groups = defaultdict(list)
    for item in items:
        groups[item.category].append(item)
    categories = [
        {
            "label": BudgetItem.Category(key).label,
            # In date order (lines without a plan last, as entered), so planned items sit among what's booked around them.
            "items": sorted(rows, key=lambda r: (r.when is None, r.when or date.min, r.order, r.pk)),
            "estimate": sum((r.estimate_value for r in rows), Decimal(0)),
            "actual": sum((r.actual_aud or Decimal(0) for r in rows), Decimal(0)),
        }
        for key, rows in sorted(groups.items(), key=lambda kv: list(BudgetItem.Category.values).index(kv[0]))
    ]
    return {
        "categories": categories,
        "estimate": estimate,
        "actual": actual,
        "planned": sum((i.estimate_value for i in items if i.is_planned_estimate), Decimal(0)),
        "count": len(items),
        "per_person": (actual / len(travellers)).quantize(Decimal("0.01")) if travellers else None,
        "per_person_estimate": (estimate / len(travellers)).quantize(Decimal("0.01")) if travellers else None,
        "paid_by": [
            (t, sum((i.actual_aud or Decimal(0) for i in items if i.paid_by_id == t.pk), Decimal(0))) for t in travellers
        ],
        "missing_rates": [i for i in items if (i.actual is not None and i.actual_aud is None)
                          or (i.is_planned_estimate and i.estimate is not None and i.estimate_aud is None)],
        "travellers": travellers,
    }


def _plan_extra(plan):
    """For an existing stay, transport or activity's edit page: how it was added, what's missing, and
    whether Refresh details can read its link again."""
    if not plan:
        return {}
    kind = "stay" if isinstance(plan, Stay) else "leg" if isinstance(plan, Leg) else "item"
    return {"plan": plan, "plan_kind": kind, "missing": booking_costs.missing_details(plan),
            "plan_link": booking_costs.plan_link(plan) if plan.status == BookingStatus.PLANNED else ""}


def _record_booking_cost(request, form, plan, created=False):
    """After a stay, activity or transport form is saved: its one Cost onto its budget line (an estimate
    while planned, what it cost once booked), and for a new one, how it was added."""
    note = booking_costs.save_cost(plan, form.cost_changed(), status_changed="status" in form.changed_data)
    if note:
        messages.info(request, note)
    if created:
        filled_from = form.cleaned_data.get("filled_from", "").strip()
        plan.added_from = AddedFrom.LINK if filled_from else AddedFrom.HAND
        plan.added_from_url = filled_from[:500] if filled_from.startswith(("http://", "https://")) else ""
        plan.save(update_fields=["added_from", "added_from_url"])
    # A planned one with a link: read the page now (when it's new or its link changed) to fill its gaps.
    if plan.status == BookingStatus.PLANNED and booking_costs.plan_link(plan) and (created or {"url", "links"} & set(form.changed_data)):
        _report_refresh(request, *link_details.refresh(plan), note=plan.details_note)


def _report_refresh(request, filled, missing, error, note=""):
    if error:
        messages.warning(request, f"Couldn't read its link: {error} Press Refresh details on it to try again.")
        return
    found = f"Filled in from its link: {', '.join(filled)}." if filled else "Its link had nothing new to fill in."
    messages.info(request, found + (f" Still missing: {', '.join(missing)}." if missing else "") + (f" {note}" if note else ""))


@staff_required
@require_POST
def refresh_details(request, pk, kind, plan_pk):
    """Refresh details, in a planned stay, transport or activity's edit area: read its link again and fill its gaps."""
    trip = _trip(request, pk)
    if kind not in CONFIRM_KINDS:
        raise Http404
    model, trip_field, page = CONFIRM_KINDS[kind]
    plan = get_object_or_404(model, pk=plan_pk, **{trip_field: trip})
    _report_refresh(request, *link_details.refresh(plan), note=plan.details_note)
    edit = {"stay": "manage:stay_edit", "leg": "manage:leg_edit", "item": "manage:item_edit"}[kind]
    return redirect(reverse(edit, args=[trip.pk, plan.pk]))


def _form_page(request, trip, tab, form, title, back, delete_url=None, extra=None, template="manage/form.html"):
    if delete_url and request.GET.get("panel") and request.GET.get("next"):   # opened in the itinerary's day panel
        delete_url += "?" + urllib.parse.urlencode({"panel": 1, "next": _next_url(request, back)})
    return render(request, template, _context(trip, tab, form=form, title=title, back=back, delete_url=delete_url, **(extra or {})))


def _next_url(request, default):
    """Where to go after a form: the 'next' parameter if it points within this site, else the default."""
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return default


def _parse_day(day_date):
    try:
        return date.fromisoformat(day_date)
    except ValueError:
        raise Http404


# ---------- dashboard and trips ----------


@staff_required
def dashboard(request):
    today = timezone.localdate()
    trips = (Trip.objects.owned_by(request.user).annotate(n_legs=Count("legs", distinct=True)).order_by("-start_date")
             .select_related("owner").prefetch_related(Prefetch("co_organisers", queryset=CoOrganiser.objects.select_related("user"))))
    for trip in trips:   # who else plans each one, by name
        trip.planning_with = [person_name(u) for u in trip.planners() if u.pk != request.user.pk]
    inbox_count = _imports(request.user).filter(status=BookingImport.Status.NEW).count()
    return render(request, "manage/dashboard.html", {"trips": trips, "today": today, "inbox_count": inbox_count})


def _planning_with(request, trip=None):
    """The trip form's "Planning with" (in the Hub only: the people come from the Hub)."""
    if not settings.HUB_MODE:
        return None
    return PlanningWithForm(request.POST or None, prefix="planning", user=request.user, trip=trip, hub_people=hub.people())


def _names(users):
    names = [person_name(u) for u in users]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


@staff_required
def trip_create(request):
    form = TripForm(request.POST or None)
    formset = TravellerFormSet(request.POST or None, prefix="travellers")
    planning = _planning_with(request)
    form.fields["slug"].required = False
    if request.method == "POST" and form.is_valid() and formset.is_valid() and (planning is None or planning.is_valid()):
        added = []
        with transaction.atomic():
            trip = form.save(commit=False)
            trip.slug = form.cleaned_data["slug"] or _unique_slug(trip.title)
            trip.owner = request.user
            trip.save()
            formset.instance = trip
            formset.save()
            if planning is not None:
                added, _ = trip.set_co_organisers(request.user, planning.chosen())
            _sync_days(trip)
        if added:
            messages.success(request, f"Created '{trip}', planned with {_names(added)}. It's private (only the people planning it) until you change its visibility.")
        else:
            messages.success(request, f"Created '{trip}'. It's private until you change its visibility.")
        return redirect(trip.get_manage_url())
    return render(request, "manage/trip_form.html", {"form": form, "formset": formset, "planning": planning, "creating": True})


@staff_required
def trip_settings(request, pk):
    trip = _trip(request, pk)
    form = TripForm(request.POST or None, instance=trip)
    formset = TravellerFormSet(request.POST or None, instance=trip, prefix="travellers")
    planning = _planning_with(request, trip)
    if request.method == "POST" and form.is_valid() and formset.is_valid() and (planning is None or planning.is_valid()):
        added = gone = ()
        with transaction.atomic():
            trip = form.save()
            formset.save()
            if planning is not None:
                added, gone = trip.set_co_organisers(request.user, planning.chosen())
            added_days, kept = _sync_days(trip)
        messages.success(request, "Trip settings saved." + (f" Added {added_days} new day(s)." if added_days else ""))
        if added:
            messages.success(request, f"{_names(added)} now plan{'s' if len(added) == 1 else ''} this trip with you.")
        if gone:
            messages.success(request, f"{_names(gone)} no longer plan{'s' if len(gone) == 1 else ''} this trip.")
        if kept:
            messages.warning(request, f"{len(kept)} day(s) outside the new dates still have plans: " + ", ".join(f"{d.date:%-d %b}" for d in kept))
        return redirect("manage:trip_settings", trip.pk)
    heir = trip.co_organisers.select_related("user").first()
    return render(request, "manage/trip_form.html", _context(
        trip, "settings", form=form, formset=formset, planning=planning, share=_share_links(request, trip),
        starter=trip.started_by(request.user), heir=person_name(heir.user) if heir else None,
        started_by=person_name(trip.owner) if trip.owner_id else None))


@staff_required
@require_POST
def trip_new_link(request, pk, which):
    trip = _trip(request, pk)
    if which == "share":
        trip.share_token = secrets.token_urlsafe(18)
        messages.success(request, "Made a new secret link. The old one no longer works.")
    elif which == "calendar":
        trip.calendar_token = secrets.token_urlsafe(18)
        messages.success(request, "Made a new calendar link. Re-subscribe on your devices.")
    else:
        raise Http404
    trip.save(update_fields=["share_token", "calendar_token", "updated_at"])
    return redirect("manage:trip_settings", trip.pk)


@staff_required
def trip_delete(request, pk):
    trip = _trip(request, pk)
    if not trip.started_by(request.user):   # a co-organiser can leave the trip, not delete it for everyone
        messages.error(request, f"Only {person_name(trip.owner)}, who started this trip, can delete it. You can stop planning it instead.")
        return redirect("manage:trip_settings", trip.pk)
    if request.method == "POST":
        title = trip.title
        trip.delete()
        messages.success(request, f"Deleted '{title}'.")
        return redirect("manage:dashboard")
    return render(request, "manage/confirm_delete.html", _context(trip, "settings", thing=f"the whole trip '{trip}'", back=reverse("manage:trip_settings", args=[trip.pk])))


@staff_required
@require_POST
def trip_leave(request, pk):
    """This person stops planning the trip; the others keep it (whoever started it hands it to whoever joined next)."""
    with transaction.atomic():
        trip = get_object_or_404(Trip.objects.owned_by(request.user).select_for_update(), pk=pk)
        was_starter = trip.owner_id == request.user.pk
        try:
            now = trip.leave(request.user)
        except ValueError:
            messages.error(request, "You're the only one planning this trip, so there's nobody to leave it to. Delete it instead if you no longer need it.")
            return redirect("manage:trip_settings", trip.pk)
    if now is None:
        raise Http404
    messages.success(request, f"You no longer plan '{trip}'." + (f" {person_name(now)} looks after it now." if was_starter else ""))
    return redirect("manage:dashboard")


@staff_required
def trip_overview(request, pk):
    trip = _trip(request, pk)
    today = timezone.localdate()
    new_look = looks.current() == looks.NEW
    open_day = request.GET.get("day", "")
    itinerary = _itinerary(trip) if new_look else None
    context = _context(
        trip, "overview",
        # The New look: each day short, opening into a side panel with everything visible on it (presenters.planner_days);
        # the Original: its day-by-day transport, as before. Either way only what is visible on the itinerary.
        itinerary=itinerary,
        days=None if new_look else presenters.timeline(trip, private=True, only_visible=True),
        open_day=int(open_day) if open_day.isdigit() else None,
        summary=presenters.summary(trip),
        budget=_budget_totals(trip),
        pending_routes=trip.legs.filter(path_status=Leg.PathStatus.PENDING).count(),
        share=_share_links(request, trip),
        today=today,
    )
    return render(request, "manage/trip.html", context)


def _itinerary(trip):
    """presenters.planner_days, ready for the New look's itinerary and day panel (manage/_itin_row.html,
    manage/_day_plan.html): a form opened in the day panel shows there (panel=1) and comes back to its day."""
    days = presenters.planner_days(trip)
    done = reverse("manage:panel_done", args=[trip.pk])
    for index, day in enumerate(days):
        day["panel_query"] = urllib.parse.urlencode({"panel": 1, "next": f"{done}?day={day['number']}"})
        day["previous"] = days[index - 1]["number"] if index else None
        day["following"] = days[index + 1]["number"] if index + 1 < len(days) else None
    return days


def _clock(value):
    return value.strftime("%H:%M") if value else None


def _parse_clock(value):
    if value in (None, ""):
        return None
    try:
        hour, minute = (int(part) for part in str(value).split(":")[:2])
        return time(hour, minute)
    except (TypeError, ValueError):
        raise Http404


@staff_required
@require_POST
def day_move(request, pk, day_date):
    """An activity, or the hotel you arrive at, picked up and dropped in the itinerary's day panel (js/day-moves.js):
    JSON {"moved": "item:12", "order": [the day's timeline keys, as the page now shows them]} gives it a time that fits
    there (day_moves.py); {"moved": ..., "undo": {...}} puts it back. Answers with its new time, what undoes it, and the
    day's row and panel drawn again ("stale" if the day had changed elsewhere: the page shows it as it now is)."""
    trip = _trip(request, pk)
    date_ = _parse_day(day_date)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": "Not understood."}, status=400)
    moved = str(body.get("moved", "")) if isinstance(body, dict) else ""
    day = next((d for d in _itinerary(trip) if d["date"] == date_), None)
    if day is None:
        raise Http404
    if not re.fullmatch(r"(item|stay):\d+", moved):
        return JsonResponse({"error": "Not understood."}, status=400)
    answer, status = {}, 200
    try:
        if isinstance(body.get("undo"), dict):
            was = body["undo"]
            day_moves.undo(trip, moved, {key: _parse_clock(was.get(key)) for key in ("start", "end", "arrival") if key in was})
            answer["undone"] = True
        else:
            order = body.get("order")
            if not isinstance(order, list) or not all(isinstance(key, str) for key in order):
                return JsonResponse({"error": "Not understood."}, status=400)
            was, now = day_moves.move(day, moved, order)
            answer.update(time=_clock(now.get("start") or now.get("arrival")), undo={key: _clock(value) for key, value in was.items()})
    except day_moves.Stale:
        answer, status = {"stale": True}, 409
    except (KeyError, Item.DoesNotExist, Stay.DoesNotExist):
        raise Http404
    answer.update(_day_drawn(request, trip, date_))
    return JsonResponse(answer, status=status)


def _day_drawn(request, trip, date_):
    """A day's row in the itinerary and its panel, drawn again (after a move or a new title)."""
    day = next(d for d in _itinerary(trip) if d["date"] == date_)
    context = {"trip": trip, "d": day}
    return {"row": render_to_string("new/manage/_itin_row.html", context, request),
            "plan": render_to_string("new/manage/_day_plan.html", context, request)}


@staff_required
@require_POST
def day_title(request, pk, day_date):
    """A day's own title, typed in its panel (Aaron, 5 Dec 2026): JSON {"title": "..."}; empty puts back the location
    (or its all-day activity). Answers with the day's row and panel drawn again."""
    trip = _trip(request, pk)
    day = get_object_or_404(Day, trip=trip, date=_parse_day(day_date))
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("title", ""), str):
        return JsonResponse({"error": "Not understood."}, status=400)
    day.custom_title = " ".join(body.get("title", "").split())[:120]
    day.save(update_fields=["custom_title"])
    return JsonResponse({"title": day.custom_title, **_day_drawn(request, trip, day.date)})


@staff_required
def calendar(request, pk):
    """The trip's Calendar (Aaron, 5 Dec 2026): each month of the trip as a grid, a dot on each date for each kind of
    plan visible on the itinerary that day (presenters.calendar_months). In the New look a date opens its day panel
    right there, as on the itinerary (manage/_day_panel.html: Edit, Add, moving plans); in the Original, a list of the
    dates with plans follows the months."""
    trip = _trip(request, pk)
    open_day = request.GET.get("day", "")
    days = _itinerary(trip)
    return render(request, "manage/calendar.html", _context(
        trip, "calendar", itinerary=days, months=presenters.calendar_months(days, timezone.localdate()),
        kinds=presenters.CALENDAR_KINDS, open_day=int(open_day) if open_day.isdigit() else None,
        panel_url=reverse("manage:calendar", args=[trip.pk]),
    ))


@staff_required
def trip_map(request, pk):
    return JsonResponse(presenters.map_data(_trip(request, pk), private=True))


# ---------- days and itinerary items ----------


@staff_required
def day_edit(request, pk, day_date):
    trip = _trip(request, pk)
    day = get_object_or_404(Day, trip=trip, date=_parse_day(day_date))
    form = DayForm(request.POST or None, instance=day)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Saved {day.date:%a %-d %b}.")
        return redirect("manage:day", trip.pk, day.date.isoformat())
    timeline = [d for d in presenters.timeline(trip, private=True, activities=True) if d["day"].pk == day.pk]
    previous = trip.days.filter(date__lt=day.date).order_by("-date").first()
    following = trip.days.filter(date__gt=day.date).order_by("date").first()
    return render(request, "manage/day.html", _context(trip, "overview", day=day, form=form, days=timeline, previous=previous, following=following))


@staff_required
def item_form(request, pk, item_pk=None):
    trip = _trip(request, pk)
    item = get_object_or_404(Item, pk=item_pk, day__trip=trip) if item_pk else None
    initial = {}  # a new activity starts as Planned, so its cost is an estimate
    if not item and request.GET.get("date"):
        initial["day"] = trip.days.filter(date=_parse_day(request.GET["date"])).first()
    form = ItemForm(request.POST or None, instance=item, initial=initial, trip=trip)
    if request.method == "POST" and form.is_valid():
        created = item is None
        item = form.save(commit=False)
        item.directions = {"pending": True}  # the background job works out how to get there
        item.save()
        _record_booking_cost(request, form, item, created)
        messages.success(request, f"Saved '{item.title}'.")
        return redirect(_next_url(request, reverse("manage:day", args=[trip.pk, item.day.date.isoformat()])))
    back = _next_url(request, reverse("manage:day", args=[trip.pk, (item.day.date if item else initial.get("day").date if initial.get("day") else trip.start_date).isoformat()]))
    delete_url = reverse("manage:item_delete", args=[trip.pk, item.pk]) if item else None
    return _form_page(request, trip, "activities", form, "Edit activity" if item else "Add an activity", back, delete_url,
                      extra={"activity_import": True, "creating": item is None, **_plan_extra(item)})


@staff_required
def item_delete(request, pk, item_pk):
    trip = _trip(request, pk)
    item = get_object_or_404(Item, pk=item_pk, day__trip=trip)
    back = _next_url(request, reverse("manage:day", args=[trip.pk, item.day.date.isoformat()]))
    if request.method == "POST":
        item.delete()
        messages.success(request, "Activity deleted.")
        return redirect(back)
    return render(request, "manage/confirm_delete.html", _context(trip, "overview", thing=f"'{item.title}'", back=back))


@staff_required
def activities(request, pk):
    """Every sight and activity in the trip, by day, with how to get there from that night's hotel."""
    trip = _trip(request, pk)
    items = metro.for_activities(trip, Item.objects.filter(day__trip=trip).select_related("day", "place").prefetch_related("budget_items")
                                 .order_by("day__date", "order", "start_time", "id"))
    night_names = nights.night_names(trip)  # each night's city, from the stays
    travellers = trip.travellers.count()
    days = []
    for item in items:
        item.missing = booking_costs.missing_details(item)
        item.cost_view = booking_costs.activity_cost(item, travellers)  # cost per person × people = total
        if not days or days[-1]["day"] != item.day:
            days.append({"day": item.day, "night": night_names.get(item.day.date), "items": []})
        days[-1]["items"].append(item)
    trip_days = list(trip.days.all())
    for day in trip_days:
        day.night = night_names.get(day.date)
    return render(request, "manage/activities.html", _context(trip, "activities", days=days, trip_days=trip_days,
                                                              default_people=booking_costs.default_people(trip, travellers)))


@staff_required
@require_POST
def activities_bulk(request, pk):
    """Act on the activities ticked on the Activities page: make them visible or hidden on the itinerary, move them
    to another day, or delete them (after a page listing exactly what will go)."""
    trip = _trip(request, pk)
    back = reverse("manage:activities", args=[trip.pk])
    ids = [value for value in request.POST.getlist("items") if value.isdigit()]
    items = Item.objects.filter(day__trip=trip, pk__in=ids).select_related("day")
    count = items.count()
    if not count:
        messages.info(request, "Tick at least one activity first.")
        return redirect(back)
    noun = f"{count} activit{'y' if count == 1 else 'ies'}"
    action = request.POST.get("action")
    if action in ("visible", "hidden"):
        changes.record_updates(items, visible=action == "visible")
        messages.success(request, f"Made {noun} {'visible on the itinerary' if action == 'visible' else 'hidden: only on this page'}.")
    elif action == "move":
        day_id = request.POST.get("day", "")
        day = trip.days.filter(pk=day_id).first() if day_id.isdigit() else None
        if day is None:
            messages.info(request, "Pick the day to move them to.")
            return redirect(back)
        changes.record_updates(items, day=day, directions={"pending": True})  # directions set out from that night's hotel
        messages.success(request, f"Moved {noun} to {day.date:%a %-d %b}.")
    elif action == "people":
        people = request.POST.get("people", "")
        if not people.isdigit() or not 1 <= int(people) <= 99:
            messages.info(request, "Enter how many people (1 to 99).")
            return redirect(back)
        travellers = trip.travellers.count()
        for item in items:
            booking_costs.set_people(item, int(people), travellers)
        messages.success(request, f"Set {noun} to {people} {'person' if people == '1' else 'people'}: each cost per person is kept, "
                                  "and the totals on the budget now match.")
    elif action == "delete":
        if request.POST.get("confirm") != "yes":
            rows = [{"pk": item.pk, "title": item.title, "detail": f"{item.day.date:%a %-d %b} · Day {item.day.number}"} for item in items]
            return render(request, "manage/confirm_bulk_delete.html", _context(
                trip, "activities", rows=rows, field="items", noun="activity" if count == 1 else "activities", back=back))
        items.delete()
        messages.success(request, f"Deleted {noun}.")
    else:
        messages.info(request, "Choose what to do with them.")
    return redirect(back)


@staff_required
@require_POST
def item_toggle(request, pk, item_pk):
    """Make an activity visible on the itinerary, or hidden (only on the Activities page)."""
    trip = _trip(request, pk)
    item = get_object_or_404(Item, pk=item_pk, day__trip=trip)
    changes.record_updates(Item.objects.filter(pk=item.pk), visible=not item.visible)
    return redirect(_next_url(request, reverse("manage:activities", args=[trip.pk])))


@staff_required
@require_POST
def item_all_day(request, pk, item_pk):
    """Mark an activity all day, or not: an all-day activity titles its day on the itinerary."""
    trip = _trip(request, pk)
    item = get_object_or_404(Item, pk=item_pk, day__trip=trip)
    Item.objects.filter(pk=item.pk).update(all_day=not item.all_day)
    return redirect(_next_url(request, reverse("manage:activities", args=[trip.pk])))


@staff_required
def panel_done(request, pk):
    """Where a form opened in the itinerary's day panel goes when it is saved, deleted or left: a page that tells
    the itinerary to show that day again (js/panel-done.js), or, opened on its own, goes there itself."""
    trip = _trip(request, pk)
    day = request.GET.get("day", "")
    back = reverse("manage:trip", args=[trip.pk]) + (f"?day={day}" if day.isdigit() else "")
    return render(request, "manage/panel_done.html", {"back": back, "day": day if day.isdigit() else ""})


def _import_review_other(request, record, trips, trip, found, kind, read):
    """Reviewing an activity or transfer booking (Klook, Viator): add it to an activity or road leg."""
    target = (booking_import.match_activity if kind == "activity" else booking_import.match_transfer)(trip, found)
    if trip and kind == "activity":
        candidates = Item.objects.filter(day__trip=trip).select_related("day")
        candidates = candidates.filter(day__date=found["activity_date"]) if found["activity_date"] else candidates[:40]
    elif trip:
        candidates = trip.legs.filter(mode__in=[Leg.Mode.CAR, Leg.Mode.SHUTTLE, Leg.Mode.BUS, Leg.Mode.OTHER]).select_related("origin", "destination")
        candidates = candidates.filter(depart_date=found["activity_date"]) if found["activity_date"] else candidates[:40]
    else:
        candidates = []

    if request.method == "POST" and request.POST.get("action") == "retrip":
        record.trip = trip
        record.save(update_fields=["trip"])
        return redirect("manage:import_review", record.pk)
    if request.method == "POST" and request.POST.get("action") == "dismiss":
        record.status = BookingImport.Status.DISMISSED
        record.save(update_fields=["status"])
        messages.info(request, "Dismissed.")
        return redirect("manage:imports")
    if request.method == "POST" and request.POST.get("action") == "apply":
        if not trip:
            messages.error(request, "Choose which trip this booking belongs to.")
            return redirect("manage:import_review", record.pk)
        fields, choice = set(request.POST.getlist("fields")), request.POST.get("target", "")
        day = trip.days.filter(date=found["activity_date"]).first() if found["activity_date"] else None
        with transaction.atomic():
            chosen = None
            if kind == "activity":
                if choice == "new":
                    if not day:
                        messages.error(request, "The booking's date isn't one of this trip's days, so a new activity can't be added. Add it under Activities instead.")
                        return redirect("manage:import_review", record.pk)
                    chosen = Item(day=day, title=(found["title"] or found["name"] or "Booked activity")[:200], added_from=AddedFrom.IMPORT)
                    fields |= {"title", "meeting_point", "start_time", "name_local", "address_local"}
                elif choice.isdigit():
                    chosen = get_object_or_404(Item, pk=choice, day__trip=trip)
                if chosen:
                    booking_import.apply_to_activity(chosen, found, fields)
                    _attach_confirmation(record, chosen)
                    if request.POST.get("budget") and found["amount"]:
                        booking_costs.record(chosen, found["amount"], found["currency"] or "AUD", site=found["site"])
            else:
                if choice == "new":
                    origin, destination = _find_place(trip, found["pickup"]), _find_place(trip, found["dropoff"])
                    if not (day and origin and destination):
                        messages.error(request, "Couldn't place the pick-up and drop-off (or the date isn't in this trip). Add it under Transport instead.")
                        return redirect("manage:import_review", record.pk)
                    chosen = Leg(trip=trip, mode=leg_import.mode_for(found["title"]) or Leg.Mode.CAR, origin=origin, destination=destination,
                                 depart_date=found["activity_date"], added_from=AddedFrom.IMPORT)
                    fields |= {"booking_ref", "start_time"}
                elif choice.isdigit():
                    chosen = get_object_or_404(Leg, pk=choice, trip=trip)
                if chosen:
                    booking_import.apply_to_transfer(chosen, found, fields)
                    _attach_confirmation(record, chosen)
                    routing.refresh_path(chosen, allow_network=False)
                    if request.POST.get("budget") and found["amount"]:
                        booking_costs.record(chosen, found["amount"], found["currency"] or "AUD", site=found["site"])
            record.status, record.trip, record.applied_at = BookingImport.Status.APPLIED, trip, timezone.now()
            record.save()
        messages.success(request, f"Added to the trip: {chosen}." if chosen else "Marked as done; nothing was changed.")
        return redirect("manage:activities" if kind == "activity" else "manage:legs", trip.pk)

    def current(key):
        attr = CURRENT[kind].get(key)
        return _show(getattr(target, attr, None)) if target and attr else ""

    rows = _review_rows(ACTIVITY_FIELDS if kind == "activity" else TRANSFER_FIELDS, found, read, record.edits or {}, current)
    return render(request, "manage/import_review.html", {
        "record": record, "found": found, "rows": rows, "chosen_trip": trip, "trips": trips, "kind": kind,
        "target": target, "candidates": candidates, "legs": [], "review_kinds": REVIEW_KINDS,
    })


def _link_request(request):
    """(link, pasted text, the body) from a Fill in request; the body's "capture" is a page sent from
    the browser by the Send to Trips bookmarklet (see capture())."""
    try:
        data = json.loads(request.body)
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    if not isinstance(data.get("capture"), dict):
        data["capture"] = None
    return str(data.get("url", "")).strip(), str(data.get("text", "")), data


@staff_required
@require_POST
def api_activity_extract(request, pk):
    """A sight's details (name, map position, price, hours, contact) from a link or pasted page text."""
    trip = _trip(request, pk)
    url, text, data = _link_request(request)
    if not (url or text.strip() or data["capture"]):
        return JsonResponse({"error": "Paste a link or the page text first."}, status=400)
    day = trip.days.filter(pk=data.get("day")).first() if str(data.get("day", "")).isdigit() else None
    title = str(data.get("title", ""))[:200]  # as typed: stands in when the site won't show the page
    try:
        result = link_details.read_activity(trip, url, text, day, title=title, capture=data["capture"])
    except stay_import.PageError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    place = result["place"]
    return JsonResponse({"fields": result["fields"], "place": place_json(place) if place else None, "missing": result["missing"],
                         "note": result.get("note", "")})


@staff_required
@require_POST
def api_leg_extract(request, pk):
    """A bus, coach, shuttle or car trip's route and details from a booking link (or pasted page text)."""
    trip = _trip(request, pk)
    url, text, data = _link_request(request)
    if not (url or text.strip() or data["capture"]):
        return JsonResponse({"error": "Paste a link or the page text first."}, status=400)
    try:
        result = link_details.read_leg(trip, url, text, capture=data["capture"])
    except stay_import.PageError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    return JsonResponse({"fields": result["fields"], "missing": result["missing"],
                         "origin": place_json(result["origin"]) if result["origin"] else None,
                         "destination": place_json(result["destination"]) if result["destination"] else None})


_find_place = link_details.find_place  # the booking imports place pick-ups and drop-offs the same way


# ---------- transport legs ----------


@staff_required
def legs(request, pk):
    """Transport: every leg, or with ?show=to-book or ?show=booked only those (to_book.py), under a
    count of what's booked and what's still to book."""
    trip = _trip(request, pk)
    legs = to_book.mark(presenters.legs_for(trip), trip)
    counts = to_book.summary(legs)
    show = request.GET.get("show") if request.GET.get("show") in to_book.SHOW else "all"
    legs = to_book.only(legs, show)
    for leg in legs:
        leg.missing = booking_costs.missing_details(leg)
    return render(request, "manage/legs.html", _context(trip, "transport", legs=legs, counts=counts, show=show))


@staff_required
def leg_form(request, pk, leg_pk=None):
    trip = _trip(request, pk)
    leg = get_object_or_404(Leg, pk=leg_pk, trip=trip) if leg_pk else None
    before = leg.route_key() if leg else None
    before_dates = (leg.depart_date, leg.arrive_date) if leg else ()
    initial = {}
    if not leg:
        initial["depart_date"] = _parse_day(request.GET["date"]) if request.GET.get("date") else trip.start_date
        if request.GET.get("mode") in Leg.Mode.values:
            initial["mode"] = request.GET["mode"]
    form = LegForm(request.POST or None, instance=leg, initial=initial, trip=trip)
    if request.method == "POST" and form.is_valid():
        leg = form.save(commit=False)
        leg.trip = trip
        if not leg.operator and leg.number:
            if leg.mode == Leg.Mode.FLIGHT:
                airline = Airline.objects.filter(code=leg.number[:2].upper()).first()
                leg.operator = airline.name if airline else ""
            elif leg.mode == Leg.Mode.TRAIN and leg.origin.country in ("CN", "HK"):
                leg.operator = "China Railway"
        if leg.mode in routing.TIMETABLE_MODES:
            transit.fill_leg(leg)  # Brisbane, Melbourne and Sydney: line operator and arrival time
        leg.save()
        _record_booking_cost(request, form, leg, created=before is None)
        if leg.route_key() != before or not leg.path:
            routing.refresh_path(leg, allow_network=False)
        if leg.route_key() != before or before_dates != (leg.depart_date, leg.arrive_date):
            metro.legs_changed(trip, *before_dates, leg.depart_date, leg.arrive_date)  # metro or taxi to the hotels
        if leg.path_status == Leg.PathStatus.PENDING:
            messages.info(request, "Saved. The route along the track or road is being traced and will appear on the map within a few minutes.")
        else:
            messages.success(request, f"Saved {leg}.")
        return redirect(_next_url(request, reverse("manage:legs", args=[trip.pk])))
    back = _next_url(request, reverse("manage:legs", args=[trip.pk]))
    delete_url = reverse("manage:leg_delete", args=[trip.pk, leg.pk]) if leg else None
    return _form_page(request, trip, "transport", form, f"Edit {leg}" if leg else "Add transport", back, delete_url,
                      extra={"quick_entry": True, "mode_kinds": json.dumps({k: v for k, v in MODE_KINDS.items()}), "leg": leg,
                             "live_flights": flights.enabled(), "leg_import": True, "creating": leg is None, **_plan_extra(leg)})


@staff_required
@require_POST
def leg_toggle(request, pk, leg_pk):
    """Make a transport leg visible on the itinerary, or hidden (only on the Transport page)."""
    trip = _trip(request, pk)
    leg = get_object_or_404(Leg, pk=leg_pk, trip=trip)
    changes.record_updates(Leg.objects.filter(pk=leg.pk), visible=not leg.visible)
    return redirect(_next_url(request, reverse("manage:legs", args=[trip.pk])))


@staff_required
def leg_delete(request, pk, leg_pk):
    trip = _trip(request, pk)
    leg = get_object_or_404(Leg, pk=leg_pk, trip=trip)
    back = _next_url(request, reverse("manage:legs", args=[trip.pk]))
    if request.method == "POST":
        leg.delete()
        metro.legs_changed(trip, leg.depart_date, leg.arrive_date)
        messages.success(request, "Transport deleted.")
        return redirect(back)
    return render(request, "manage/confirm_delete.html", _context(trip, "transport", thing=str(leg), back=back))


@staff_required
@require_POST
def leg_retrace(request, pk, leg_pk):
    trip = _trip(request, pk)
    leg = get_object_or_404(Leg, pk=leg_pk, trip=trip)
    routing.refresh_path(leg, allow_network=False)
    if leg.path_status == Leg.PathStatus.PENDING:
        messages.info(request, f"Queued {leg} to be traced again; it'll update within a few minutes.")
    return redirect(_next_url(request, reverse("manage:legs", args=[trip.pk])))


# ---------- stays ----------


@staff_required
def stays(request, pk):
    trip = _trip(request, pk)
    stays = presenters.stay_extras(trip, metro.for_stays(trip, trip.stays.select_related("city", "location").prefetch_related("budget_items")), full=True)
    for stay in stays:
        stay.missing = booking_costs.missing_details(stay)
    return render(request, "manage/stays.html", _context(trip, "stays", stays=stays))


@staff_required
def stay_form(request, pk, stay_pk=None):
    trip = _trip(request, pk)
    stay = get_object_or_404(Stay, pk=stay_pk, trip=trip) if stay_pk else None
    start = _parse_day(request.GET["date"]) if not stay and request.GET.get("date") else trip.start_date
    form = StayForm(request.POST or None, instance=stay, initial={} if stay else {"check_in_date": start, "check_out_date": start + timedelta(days=1)})
    if request.method == "POST" and form.is_valid():
        created = stay is None
        stay = form.save(commit=False)
        stay.trip = trip
        metro.reset(stay, address_changed="address" in form.changed_data, location_changed="location" in form.changed_data)
        stay.save()
        _record_booking_cost(request, form, stay, created)
        messages.success(request, f"Saved {stay}.")
        return redirect(_next_url(request, reverse("manage:stays", args=[trip.pk])))
    delete_url = reverse("manage:stay_delete", args=[trip.pk, stay.pk]) if stay else None
    return _form_page(request, trip, "stays", form, f"Edit {stay}" if stay else "Add a stay", _next_url(request, reverse("manage:stays", args=[trip.pk])), delete_url,
                      extra={"stay_import": True, "creating": stay is None, **_plan_extra(stay)})


@staff_required
@require_POST
def stay_toggle(request, pk, stay_pk):
    """Make a stay visible on the itinerary, or hidden (only on the Stays page)."""
    trip = _trip(request, pk)
    stay = get_object_or_404(Stay, pk=stay_pk, trip=trip)
    changes.record_updates(Stay.objects.filter(pk=stay.pk), visible=not stay.visible)
    return redirect(_next_url(request, reverse("manage:stays", args=[trip.pk])))


@staff_required
def stay_delete(request, pk, stay_pk):
    trip = _trip(request, pk)
    stay = get_object_or_404(Stay, pk=stay_pk, trip=trip)
    back = _next_url(request, reverse("manage:stays", args=[trip.pk]))
    if request.method == "POST":
        stay.delete()
        messages.success(request, "Stay deleted.")
        return redirect(back)
    return render(request, "manage/confirm_delete.html", _context(trip, "stays", thing=str(stay), back=back))


@staff_required
@require_POST
def stays_bulk(request, pk):
    """Act on the stays ticked on the Stays page: make them visible or hidden on the itinerary, or delete them
    (after a page listing exactly what will go)."""
    trip = _trip(request, pk)
    back = reverse("manage:stays", args=[trip.pk])
    ids = [value for value in request.POST.getlist("stays") if value.isdigit()]
    stays = trip.stays.filter(pk__in=ids).select_related("city").order_by("check_in_date", "id")
    count = stays.count()
    if not count:
        messages.info(request, "Tick at least one stay first.")
        return redirect(back)
    noun = f"{count} stay{'s' if count != 1 else ''}"
    action = request.POST.get("action")
    if action in ("visible", "hidden"):
        changes.record_updates(stays, visible=action == "visible")
        messages.success(request, f"Made {noun} {'visible on the itinerary' if action == 'visible' else 'hidden: only on this page'}.")
    elif action == "delete":
        if request.POST.get("confirm") != "yes":
            rows = [{"pk": stay.pk, "title": stay.label, "detail": f"{stay.check_in_date:%a %-d %b} – {stay.check_out_date:%a %-d %b}"
                     + (f" · {stay.name}" if stay.name else "")} for stay in stays]
            return render(request, "manage/confirm_bulk_delete.html", _context(
                trip, "stays", rows=rows, field="stays", noun="stay" if count == 1 else "stays", back=back))
        stays.delete()
        messages.success(request, f"Deleted {noun}.")
    else:
        messages.info(request, "Choose what to do with them.")
    return redirect(back)


# ---------- budget ----------


@staff_required
@require_POST
def budget_bulk(request, pk):
    """Set who paid for the budget lines ticked on the Budget page (or clear it)."""
    trip = _trip(request, pk)
    back = reverse("manage:budget", args=[trip.pk])
    ids = [value for value in request.POST.getlist("lines") if value.isdigit()]
    lines = trip.budget_items.filter(pk__in=ids)
    count = lines.count()
    if not count:
        messages.info(request, "Tick at least one line first.")
        return redirect(back)
    choice = request.POST.get("paid_by", "")
    if choice == "none":
        traveller = None
    elif choice.isdigit() and (traveller := trip.travellers.filter(pk=choice).first()):
        pass
    else:
        messages.info(request, "Choose who paid.")
        return redirect(back)
    lines.update(paid_by=traveller)
    noun = f"{count} line{'s' if count != 1 else ''}"
    messages.success(request, f"Set {noun} as paid by {traveller.initials}." if traveller else f"Cleared who paid for {noun}.")
    return redirect(back)


@staff_required
def budget(request, pk):
    trip = _trip(request, pk)
    latest = ExchangeRate.objects.order_by("-date").first()
    rates = ExchangeRate.objects.filter(date=latest.date) if latest else []
    return render(request, "manage/budget.html", _context(trip, "budget", totals=_budget_totals(trip), rates=rates, rates_date=latest.date if latest else None))


@staff_required
def budget_form(request, pk, item_pk=None):
    trip = _trip(request, pk)
    item = get_object_or_404(BudgetItem, pk=item_pk, trip=trip) if item_pk else None
    form = BudgetItemForm(request.POST or None, instance=item, trip=trip)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.trip = trip
        item.save()
        messages.success(request, f"Saved '{item}'.")
        return redirect("manage:budget", trip.pk)
    delete_url = reverse("manage:budget_delete", args=[trip.pk, item.pk]) if item else None
    return _form_page(request, trip, "budget", form, f"Edit '{item}'" if item else "Add a budget item", reverse("manage:budget", args=[trip.pk]), delete_url)


@staff_required
def budget_delete(request, pk, item_pk):
    trip = _trip(request, pk)
    item = get_object_or_404(BudgetItem, pk=item_pk, trip=trip)
    back = reverse("manage:budget", args=[trip.pk])
    if request.method == "POST":
        item.delete()
        messages.success(request, "Budget item deleted.")
        return redirect(back)
    return render(request, "manage/confirm_delete.html", _context(trip, "budget", thing=f"'{item}'", back=back))


@staff_required
@require_POST
def refresh_rates(request, pk):
    try:
        count = money.refresh_rates()
        messages.success(request, f"Updated {count} exchange rates.")
    except Exception as exc:
        messages.error(request, f"Couldn't update exchange rates: {exc}")
    return redirect("manage:budget", pk)


# ---------- checklist ----------


@staff_required
def checklist(request, pk):
    trip = _trip(request, pk)
    form = ChecklistItemForm(request.POST or None, trip=trip)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.trip = trip
        item.save()
        messages.success(request, f"Added '{item}'.")
        return redirect("manage:checklist", trip.pk)
    items = trip.checklist.select_related("leg__origin", "leg__destination", "stay", "item")
    return render(request, "manage/checklist.html", _context(trip, "checklist", items=items, form=form, today=timezone.localdate()))


@staff_required
def checklist_edit(request, pk, item_pk):
    trip = _trip(request, pk)
    item = get_object_or_404(ChecklistItem, pk=item_pk, trip=trip)
    form = ChecklistItemForm(request.POST or None, instance=item, trip=trip)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("manage:checklist", trip.pk)
    return _form_page(request, trip, "checklist", form, "Edit to-do", reverse("manage:checklist", args=[trip.pk]),
                      reverse("manage:checklist_delete", args=[trip.pk, item.pk]))


@staff_required
@require_POST
def checklist_toggle(request, pk, item_pk):
    item = get_object_or_404(ChecklistItem, pk=item_pk, trip=_trip(request, pk))
    item.done = not item.done
    item.done_at = timezone.now() if item.done else None
    item.save(update_fields=["done", "done_at"])
    return redirect(_next_url(request, reverse("manage:checklist", args=[pk])))


@staff_required
def checklist_delete(request, pk, item_pk):
    trip = _trip(request, pk)
    item = get_object_or_404(ChecklistItem, pk=item_pk, trip=trip)
    back = reverse("manage:checklist", args=[trip.pk])
    if request.method == "POST":
        item.delete()
        messages.success(request, "To-do deleted.")
        return redirect(back)
    return render(request, "manage/confirm_delete.html", _context(trip, "checklist", thing=f"'{item}'", back=back))


@staff_required
@require_POST
def checklist_ticket_reminders(request, pk):
    trip = _trip(request, pk)
    created = 0
    for leg in trip.legs.filter(mode=Leg.Mode.TRAIN).exclude(reminders__days_before__isnull=False).select_related("origin", "destination"):
        ChecklistItem.objects.create(
            trip=trip, leg=leg, days_before=trip.train_ticket_window,
            text=f"Train tickets open: {leg.number} {leg.origin.name} → {leg.destination.name}".replace("  ", " "),
        )
        created += 1
    messages.success(request, f"Added {created} ticket reminder(s)." if created else "Every train already has a reminder.")
    return redirect("manage:checklist", trip.pk)


# ---------- documents ----------


@staff_required
def documents(request, pk):
    trip = _trip(request, pk)
    form = DocumentForm(request.POST or None, request.FILES or None, trip=trip)
    if request.method == "POST" and form.is_valid():
        doc = form.save(commit=False)
        doc.trip = trip
        doc.save()
        messages.success(request, f"Uploaded '{doc}'.")
        return redirect("manage:documents", trip.pk)
    docs = trip.documents.select_related("leg__origin", "leg__destination", "stay")
    return render(request, "manage/documents.html", _context(trip, "documents", documents=docs, form=form))


@staff_required
def document_download(request, pk, doc_pk):
    doc = get_object_or_404(Document, pk=doc_pk, trip=_trip(request, pk))
    try:
        handle = doc.file.open("rb")
    except FileNotFoundError:
        raise Http404
    content_type = mimetypes.guess_type(doc.file.name)[0] or "application/octet-stream"
    inline = content_type == "application/pdf" or content_type.startswith("image/")
    response = FileResponse(handle, content_type=content_type, as_attachment=not inline, filename=doc.file.name.rsplit("/", 1)[-1])
    response["Cache-Control"] = "private, no-store"
    return response


@staff_required
def document_delete(request, pk, doc_pk):
    trip = _trip(request, pk)
    doc = get_object_or_404(Document, pk=doc_pk, trip=trip)
    back = reverse("manage:documents", args=[trip.pk])
    if request.method == "POST":
        doc.file.delete(save=False)
        doc.delete()
        messages.success(request, "Document deleted.")
        return redirect(back)
    return render(request, "manage/confirm_delete.html", _context(trip, "documents", thing=f"'{doc}'", back=back))


# ---------- booking confirmations ----------

IMPORT_FIELDS = [
    ("booking_ref", "Booking number"), ("name", "Property"), ("address", "Address"), ("name_local", "Local name"),
    ("address_local", "Local address"), ("phone", "Phone"), ("email", "Email"),
    ("check_in_date", "Check-in date"), ("check_in_time", "Check-in time"), ("check_out_date", "Check-out date"),
    ("check_out_time", "Check-out time"), ("room", "Room"), ("special_requests", "Special requests"),
]
ACTIVITY_FIELDS = [
    ("booking_ref", "Booking number"), ("title", "Activity"), ("activity_date", "Date"), ("start_time", "Start time"),
    ("meeting_point", "Meeting point"), ("name_local", "Local name"), ("address_local", "Local address"), ("travellers", "Travellers"),
]
TRANSFER_FIELDS = [
    ("booking_ref", "Booking number"), ("title", "Service"), ("activity_date", "Departure date"), ("start_time", "Departure time"),
    ("pickup", "Departure location"), ("dropoff", "Arrival location"), ("travellers", "Travellers"),   # (Aaron, 5 Dec 2026: not pick-up and drop-off)
]
CURRENT = {  # what each detail is called on the activity or leg it's added to
    "activity": {"title": "title", "meeting_point": "address", "start_time": "start_time", "name_local": "name_local",
                 "address_local": "address_local"},
    "transfer": {"booking_ref": "booking_ref", "start_time": "depart_time", "activity_date": "depart_date"},
}


CONFIRM_KINDS = {"stay": (Stay, "trip", "stays"), "leg": (Leg, "trip", "legs"), "item": (Item, "day__trip", "activities")}

# Editing a booking under review (Aaron, 5 Dec 2026): every detail read from the confirmation can be typed over (or filled
# in), and what it is (a stay, an activity, transport) changed; what was typed is kept on the booking (BookingImport.edits)
# and wins over what was read, on the page and when it is added to the trip.
REVIEW_KINDS = [("stay", "A hotel or other stay"), ("activity", "An activity or tour"), ("transfer", "Transport")]
REVIEW_DATES = {"check_in_date", "check_out_date", "activity_date"}
REVIEW_TIMES = {"check_in_time", "check_out_time", "start_time"}
REVIEW_LONG = {"title", "address", "address_local", "meeting_point", "special_requests"}
REVIEW_LABELS = {key: label for fields in (IMPORT_FIELDS, ACTIVITY_FIELDS, TRANSFER_FIELDS) for key, label in fields} | {"amount": "Amount paid", "currency": "Currency"}


def _show(value):
    """A detail as the review page shows it: 'Thu 11 Feb 2027', '17:55', or the text."""
    if hasattr(value, "strftime"):
        return value.strftime("%a %-d %b %Y") if hasattr(value, "year") else value.strftime("%H:%M")
    return value or ""


def _with_edits(found, edits):
    """What was read from a confirmation, with every detail the review page shows (empty where nothing was read) and
    what the reviewer typed over it (BookingImport.edits)."""
    for key in REVIEW_LABELS:
        found.setdefault(key, None if key in REVIEW_DATES or key == "amount" else "")
    for key, value in (edits or {}).items():
        if key not in REVIEW_LABELS:
            continue
        if key in REVIEW_DATES:
            try:
                found[key] = date.fromisoformat(value) if value else None
            except (TypeError, ValueError):
                pass
        elif key == "amount":
            found[key] = value or None
        else:
            found[key] = value
    return found


def _typed_edits(request):
    """The details typed on the review page (value_<detail>), checked: ({detail: value}, [what's wrong])."""
    edits, problems = {}, []
    for key, label in REVIEW_LABELS.items():
        if f"value_{key}" not in request.POST:
            continue
        value = request.POST[f"value_{key}"].strip()
        if value and key in REVIEW_DATES:
            try:
                date.fromisoformat(value)
            except ValueError:
                problems.append(f"{label}: give a date.")
                continue
        elif value and key in REVIEW_TIMES:
            clock = re.fullmatch(r"([01]?\d|2[0-3])[:.]?([0-5]\d)", value)
            if not clock:
                problems.append(f"{label}: give a 24-hour time, like 14:30.")
                continue
            value = f"{int(clock[1]):02d}:{clock[2]}"
        elif value and key == "amount":
            try:
                amount = Decimal(value.replace(",", ""))
            except ArithmeticError:
                amount = None
            if amount is None or not amount.is_finite() or amount <= 0:
                problems.append(f"{label}: give an amount, like 354.66.")
                continue
            value = f"{amount:.2f}"
        elif key == "currency":
            value = re.sub(r"[^A-Za-z]", "", value).upper()[:3]
        else:
            value = value[:500]
        edits[key] = value
    return edits, problems


def _review_rows(fields, found, read, edits, current=lambda key: ""):
    """The review table: each detail, what it is now (as read, or as typed), its kind of box, and what was read under a
    detail that was typed over."""
    rows = []
    for key, label in fields:
        value = found.get(key)
        edited = key in edits and _show(read.get(key)) != _show(value)
        rows.append({
            "key": key, "label": label, "value": _show(value), "current": current(key),
            "raw": value.isoformat() if key in REVIEW_DATES and value else (value or "") if key not in REVIEW_DATES else "",
            "type": "date" if key in REVIEW_DATES else "time" if key in REVIEW_TIMES else "long" if key in REVIEW_LONG else "text",
            "edited": edited, "read": _show(read.get(key)) if edited else "",
        })
    return rows
CONFIRM_TABS = {"stays": "stays", "legs": "transport", "activities": "activities"}
LEG_FIELDS = [("booking_ref", "Booking number"), ("start_time", "Departure or pick-up time"), ("travellers", "Travellers")]
CONFIRM_FIELDS = {"stay": IMPORT_FIELDS, "item": ACTIVITY_FIELDS, "leg": LEG_FIELDS}
CONFIRM_CURRENT = {  # what each detail is called on the plan now
    "stay": {key: key for key, _ in IMPORT_FIELDS if key not in ("room", "special_requests")},
    "item": CURRENT["activity"] | {"booking_ref": None},
    "leg": {"booking_ref": "booking_ref", "start_time": "depart_time"},
}


def _keep_upload(record, upload):
    """Keep an uploaded confirmation with its import, so the plan it's added to can open it."""
    if upload:
        upload.seek(0)
        record.file.save(upload.name.rsplit("/", 1)[-1][:100], upload, save=True)


def _attach_confirmation(record, plan):
    """Once a confirmation is added to a plan: what View confirmation opens, the link it was read from
    or its uploaded file (kept as one of the trip's documents). A pasted confirmation gives neither."""
    from django.core.files import File

    fields = []
    if record.link:
        plan.confirmation_url, fields = record.link[:500], fields + ["confirmation_url"]
    if record.file:
        kind = "stay" if isinstance(plan, Stay) else "leg" if isinstance(plan, Leg) else "item"
        doc = Document(trip=booking_costs.trip_of(plan), title=f"Confirmation: {plan}"[:200], **{kind: plan})
        with record.file.open("rb") as handle:
            doc.file.save(record.file.name.rsplit("/", 1)[-1], File(handle), save=True)
        plan.confirmation_document, fields = doc, fields + ["confirmation_document"]
    if fields:
        plan.save(update_fields=fields)


@staff_required
def confirm_booking(request, pk, kind, plan_pk):
    """"Add confirmation" on a booked stay, transport or activity: read its confirmation (a link, pasted
    text or a file), show what was found next to what's there now, then fill in the details chosen and
    put what it cost on the budget (which keeps it booked)."""
    trip = _trip(request, pk)
    if kind not in CONFIRM_KINDS:
        raise Http404
    model, trip_field, page = CONFIRM_KINDS[kind]
    plan = get_object_or_404(model, pk=plan_pk, **{trip_field: trip})
    back = reverse(f"manage:{page}", args=[trip.pk])
    record = None
    if request.GET.get("import", "").isdigit():
        record = get_object_or_404(BookingImport, pk=request.GET["import"], trip=trip)

    if record and request.method == "POST" and request.POST.get("action") == "apply":
        found = booking_import.parse(record.text, trip, record.subject)
        fields = set(request.POST.getlist("fields"))
        with transaction.atomic():
            if kind == "stay":
                booking_import.apply_to_stay(plan, found, fields)
            elif kind == "item":
                booking_import.apply_to_activity(plan, found, fields)
            else:
                booking_import.apply_to_transfer(plan, found, fields)
            if request.POST.get("budget") and found["amount"]:
                booking_costs.record(plan, found["amount"], found["currency"] or "AUD", site=found["site"])
            _attach_confirmation(record, plan)
            record.status, record.applied_at = BookingImport.Status.APPLIED, timezone.now()
            setattr(record, kind, plan)
            record.save()
        messages.success(request, f"Added the confirmed details to {plan}.")
        return redirect(back)

    if record:
        found = booking_import.parse(record.text, trip, record.subject)

        def show(value):
            if hasattr(value, "strftime"):
                return value.strftime("%a %-d %b %Y") if hasattr(value, "year") else value.strftime("%H:%M")
            return value or ""

        current = CONFIRM_CURRENT[kind]
        rows = [{"key": key, "label": label, "value": show(found.get(key)),
                 "current": show(getattr(plan, current[key], None)) if current.get(key) else ""} for key, label in CONFIRM_FIELDS[kind]]
        return render(request, "manage/confirm_booking.html", _context(
            trip, CONFIRM_TABS[page], plan=plan, kind=kind, back=back, record=record, found=found, rows=rows,
            nothing=not any(row["value"] for row in rows) and not found["amount"]))

    form = ConfirmationForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        link, upload = form.cleaned_data.get("link"), form.cleaned_data.get("file")
        subject = ""
        if upload:
            subject, _sender, text = booking_import.text_from_upload(upload)
            source = BookingImport.Source.UPLOAD
        elif form.cleaned_data.get("text", "").strip():
            text, source = form.cleaned_data["text"], BookingImport.Source.PASTE
        else:
            try:
                text = booking_import.html_to_text(stay_import.fetch_page(link)[:2_000_000])
            except stay_import.PageError as exc:
                text = ""
                form.add_error("link", f"{exc} Booking sites usually need you signed in: paste the confirmation or upload it instead.")
            source = BookingImport.Source.LINK
        if text.strip() and not form.errors:
            record = BookingImport.objects.create(trip=trip, owner=request.user, source=source, subject=(subject or link or "")[:300], link=(link or "")[:500],
                                                  text=booking_import.redact(booking_import.clean_text(text))[:200_000])
            _keep_upload(record, upload)
            return redirect(f"{reverse('manage:confirm_booking', args=[trip.pk, kind, plan.pk])}?import={record.pk}")
        if not form.errors:
            form.add_error(None, "Couldn't read any text from that.")
    return render(request, "manage/confirm_booking.html", _context(trip, CONFIRM_TABS[page], plan=plan, kind=kind, back=back, form=form))


@functools.cache
def _bookmarklet_source():
    """journeys/bookmarklet.js without its comment lines."""
    text = Path(__file__).with_name("bookmarklet.js").read_text()
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith("//"))


def _bookmarklet(request):
    """The Send to Trips bookmarklet: a javascript: link to drag to the bookmarks bar."""
    target = request.build_absolute_uri(reverse("manage:capture"))
    return "javascript:" + urllib.parse.quote(_bookmarklet_source().replace("__CAPTURE_URL__", target), safe="")


@staff_required
def capture(request):
    """Send to Trips: where the bookmarklet brings a page from the browser, in the address's #fragment
    (which only this page's script reads, static/js/capture.js). Pick the trip, whether it's an activity,
    a stay or transport, and the day; the page is read (by Claude too, when it's set up), and the new
    plan's form opens filled in. Without a page, it shows how to add the bookmarklet."""
    trips = [{"id": trip.pk, "title": trip.title, "start": trip.start_date.isoformat(), "end": trip.end_date.isoformat(),
              "days": [{"id": day.pk, "date": day.date.isoformat(), "label": f"{day.date:%a %-d %b} · Day {day.number}"}
                       for day in trip.days.all()]}
             for trip in Trip.objects.owned_by(request.user).prefetch_related("days")]
    urls = {"activity": reverse("manage:api_activity_extract", args=[0]), "stay": reverse("manage:api_stay_extract", args=[0]),
            "leg": reverse("manage:api_leg_extract", args=[0]), "activity_form": reverse("manage:item_create", args=[0]),
            "stay_form": reverse("manage:stay_create", args=[0]), "leg_form": reverse("manage:leg_create", args=[0])}
    return render(request, "manage/capture.html", {"trips": trips, "urls": urls, "bookmarklet": _bookmarklet(request),
                                                   "claude": claude_read.enabled()})


@staff_required
def imports(request):
    """The bookings inbox: forwarded emails waiting for review, and a form to paste or upload a confirmation."""
    initial = {"trip": request.GET.get("trip")} if request.GET.get("trip", "").isdigit() else {}
    form = BookingImportForm(request.POST or None, request.FILES or None, initial=initial)
    form.fields["trip"].queryset = Trip.objects.owned_by(request.user)   # only this person's trips can be chosen
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data.get("file")
        if upload:
            subject, sender, text = booking_import.text_from_upload(upload)
            source = BookingImport.Source.UPLOAD
            subject = subject or upload.name
        else:
            subject, sender, text = "", "", form.cleaned_data["text"]
            source = BookingImport.Source.PASTE
        if not text.strip():
            messages.error(request, "Couldn't read any text from that file.")
            return redirect("manage:imports")
        trip = form.cleaned_data.get("trip") or booking_import.guess_trip(booking_import.parse(text), Trip.objects.owned_by(request.user))
        record = BookingImport.objects.create(trip=trip, owner=request.user, source=source, subject=subject[:300], sender=sender[:200],
                                              text=booking_import.redact(booking_import.clean_text(text))[:200_000])
        _keep_upload(record, upload)
        return redirect("manage:import_review", record.pk)
    waiting = _imports(request.user).filter(status=BookingImport.Status.NEW).select_related("trip")
    done = _imports(request.user).exclude(status=BookingImport.Status.NEW).select_related("trip", "stay", "leg", "item")[:20]
    # The one receiving address, for setting up Mailgun or a Worker: on the planner's own server only (in the Hub its mail
    # service is set up on the server, and every trip can have an address of its own instead).
    inbound = (request.build_absolute_uri(reverse("inbound_email", args=[settings.INBOUND_EMAIL_TOKEN]))
               if settings.INBOUND_EMAIL_TOKEN and not settings.HUB_MODE else None)
    addresses = [(t, t.email_address()) for t in Trip.objects.owned_by(request.user).exclude(email_name=None).order_by("start_date")] if settings.TRIP_EMAIL_DOMAIN else []
    return render(request, "manage/imports.html", {"form": form, "waiting": waiting, "done": done, "inbound_url": inbound,
                                                   "allowed_senders": settings.INBOUND_ALLOWED_SENDERS,
                                                   "email_domain": settings.TRIP_EMAIL_DOMAIN, "trip_addresses": addresses})


@staff_required
@require_POST
def imports_dismiss(request):
    """Dismiss bookings waiting for review, from the inbox (Aaron, 5 Dec 2026): one (its own Dismiss: only=<pk>) or the
    ticked ones (imports=<pk>...). They go to Recently handled as Dismissed, where Put back returns them."""
    chosen = [request.POST["only"]] if request.POST.get("only") else request.POST.getlist("imports")
    records = _imports(request.user).filter(pk__in=[int(pk) for pk in chosen if pk.isdigit()], status=BookingImport.Status.NEW)
    names = [str(record) for record in records]
    BookingImport.objects.filter(pk__in=[record.pk for record in records]).update(status=BookingImport.Status.DISMISSED)
    if len(names) == 1:
        messages.info(request, f"Dismissed {names[0]}. It's under Recently handled if you want it back.")
    elif names:
        messages.info(request, f"Dismissed {len(names)} bookings. They're under Recently handled if you want them back.")
    else:
        messages.info(request, "Nothing was dismissed: choose a booking waiting for review.")
    return redirect("manage:imports")


@staff_required
@require_POST
def import_restore(request, import_pk):
    """Put a dismissed booking back in Waiting for review."""
    record = get_object_or_404(_imports(request.user), pk=import_pk, status=BookingImport.Status.DISMISSED)
    record.status = BookingImport.Status.NEW
    record.save(update_fields=["status"])
    messages.success(request, f"Put {record} back in Waiting for review.")
    return redirect("manage:imports")


@staff_required
def import_review(request, import_pk):
    record = get_object_or_404(_imports(request.user), pk=import_pk)
    trips = Trip.objects.owned_by(request.user)
    if request.method == "POST":   # what was typed over the details (or what it is) is kept on the booking first
        edits, problems = _typed_edits(request)
        if request.POST.get("kind") in dict(REVIEW_KINDS):
            edits["kind"] = request.POST["kind"]
        if edits:
            record.edits = {**(record.edits or {}), **edits}
            record.save(update_fields=["edits"])
        for problem in problems:
            messages.error(request, problem)
        if request.POST.get("action") == "save" or (problems and request.POST.get("action") == "apply"):
            if not problems:
                messages.success(request, "Saved your changes.")
            return redirect("manage:import_review", record.pk)
    trip = record.trip
    if request.method == "POST" and request.POST.get("trip", "").isdigit():
        trip = get_object_or_404(trips, pk=request.POST["trip"])
    found = booking_import.parse(record.text, trip, record.subject)
    read = dict(found)   # as read, to show under a detail that was typed over
    found = _with_edits(found, record.edits)
    kind = (record.edits or {}).get("kind") or found.get("kind", "stay")
    stay = booking_import.match_stay(trip, found) if trip and kind == "stay" else None
    legs = list(Leg.objects.filter(pk__in=found["legs"], trip__in=trips).select_related("origin", "destination"))
    if kind != "stay":
        return _import_review_other(request, record, trips, trip, found, kind, read)

    if request.method == "POST" and request.POST.get("action") == "retrip":
        record.trip = trip
        record.save(update_fields=["trip"])
        return redirect("manage:import_review", record.pk)

    if request.method == "POST" and request.POST.get("action") == "dismiss":
        record.status = BookingImport.Status.DISMISSED
        record.save(update_fields=["status"])
        messages.info(request, "Dismissed.")
        return redirect("manage:imports")

    if request.method == "POST" and request.POST.get("action") == "apply":
        if not trip:
            messages.error(request, "Choose which trip this booking belongs to.")
            return redirect("manage:import_review", record.pk)
        fields = set(request.POST.getlist("fields"))
        target = request.POST.get("stay", "")
        chosen = None
        with transaction.atomic():
            if target == "new":
                if not found["check_in_date"]:
                    messages.error(request, "No check-in date was found, so a new stay can't be created. Add it under Stays instead.")
                    return redirect("manage:import_review", record.pk)
                city = booking_import.city_for(found)
                chosen = Stay(trip=trip, label=(city.name if city else "New stay")[:100], city=city, added_from=AddedFrom.IMPORT,  # visitors see the label: never the hotel
                              check_in_date=found["check_in_date"],
                              check_out_date=found["check_out_date"] or found["check_in_date"] + timedelta(days=found["nights"] or 1))
                fields |= {"check_in_date", "check_out_date"}
            elif target.isdigit():
                chosen = get_object_or_404(Stay, pk=target, trip=trip)
            if chosen:
                booking_import.apply_to_stay(chosen, found, fields)
                _attach_confirmation(record, chosen)
                if request.POST.get("budget") and found["amount"]:
                    booking_costs.record(chosen, found["amount"], found["currency"] or "AUD")
            updated_legs = booking_import.apply_to_legs(found, fields) if request.POST.get("legs") else []
            record.status, record.trip, record.stay, record.applied_at = BookingImport.Status.APPLIED, trip, chosen, timezone.now()
            record.save()
        parts = ([f"updated stay '{chosen}'"] if chosen else []) + ([f"marked {len(updated_legs)} leg(s) booked"] if updated_legs else [])
        messages.success(request, "Added to the trip: " + (", ".join(parts) or "nothing to change") + ".")
        return redirect("manage:stays", trip.pk) if chosen else redirect("manage:trip", trip.pk)

    def current(key):
        return _show(getattr(stay, key, None)) if stay and key not in ("room", "special_requests") else ""

    rows = _review_rows(IMPORT_FIELDS, found, read, record.edits or {}, current)
    return render(request, "manage/import_review.html", {
        "record": record, "found": found, "rows": rows, "trip": None, "chosen_trip": trip, "trips": trips,
        "stay": stay, "stays": trip.stays.all() if trip else [], "legs": legs, "kind": "stay", "review_kinds": REVIEW_KINDS,
        "budget_item": booking_import.budget_item_for(stay),
    })


# ---------- JSON helpers for the forms ----------


@staff_required
@require_GET
def api_places(request):
    kinds = [k for k in request.GET.get("kinds", "").split(",") if k in Place.Kind.values]
    return JsonResponse({"results": [place_json(p) for p in find_places(request.GET.get("q", ""), kinds or None)]})


@staff_required
@require_GET
def api_transit_journey(request):
    """The timetabled journey between two Brisbane, Melbourne or Sydney stations, for the transport form."""
    ids = [request.GET.get(key, "") for key in ("from", "to")]
    places = {p.pk: p for p in Place.objects.filter(pk__in=[i for i in ids if i.isdigit()])}
    origin, destination = (places.get(int(i)) if i.isdigit() else None for i in ids)
    journey = transit.journey_between(origin, destination) if origin and destination else None
    if not journey:
        return JsonResponse({"found": False})
    found = journey[1]
    operators = list(dict.fromkeys(ride["operator"] for ride in found["rides"] if ride.get("operator")))
    return JsonResponse({"found": True, "summary": transit.summary(found), "minutes": round(found["minutes"]), "operator": " / ".join(operators)})


@staff_required
@require_GET
def api_place_search(request):
    query = request.GET.get("q", "").strip()
    if len(query) < 2:
        return JsonResponse({"results": []})
    try:
        return JsonResponse({"results": geocode.search(query)})
    except Exception as exc:
        return JsonResponse({"results": [], "error": f"Map search failed: {exc}"}, status=502)


@staff_required
@require_POST
def api_place_create(request):
    try:
        data = json.loads(request.body)
        result = {key: data[key] for key in ("source_id", "name", "name_local", "kind", "lat", "lon", "country")}
        result["city"] = str(data.get("city", ""))[:120]
        result["lat"], result["lon"] = float(result["lat"]), float(result["lon"])
        if not (math.isfinite(result["lat"]) and math.isfinite(result["lon"]) and -90 <= result["lat"] <= 90 and -180 <= result["lon"] <= 180):
            raise ValueError("not a position on Earth")
        if result["kind"] not in Place.Kind.values:
            result["kind"] = Place.Kind.OTHER
    except (KeyError, ValueError, TypeError):
        return JsonResponse({"error": "Bad place data"}, status=400)
    return JsonResponse(place_json(geocode.save_result(result)))


@staff_required
@require_POST
def api_stay_extract(request, pk):
    """Stay details from a hotel or booking page link, or from page text pasted in."""
    _trip(request, pk)
    url, text, data = _link_request(request)
    if not (url or text.strip() or data["capture"]):
        return JsonResponse({"error": "Paste a link or the page text first."}, status=400)
    try:
        result = link_details.read_stay(url, text, capture=data["capture"])
    except stay_import.PageError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    return JsonResponse({"fields": result["fields"], "missing": result["missing"],
                         "city": place_json(result["city"]) if result["city"] else None,
                         "location": place_json(result["location"]) if result["location"] else None})


@staff_required
@require_POST
def api_parse_leg(request):
    try:
        data = json.loads(request.body)
    except ValueError:
        data = {}
    trip = Trip.objects.owned_by(request.user).filter(pk=data.get("trip")).first() if str(data.get("trip", "")).isdigit() else None
    try:
        depart = date.fromisoformat(data.get("date") or "")
    except (TypeError, ValueError):
        depart = None
    return JsonResponse(parse_leg(str(data.get("text", ""))[:300], trip=trip, depart_date=depart))


# ---------- taxi cards, the trip check and stop guides ----------


@staff_required
def taxi_cards(request, pk):
    """Each stay's and activity's name and address as written locally, big enough to show a driver.
    Private: hotels' names and addresses never reach visitors."""
    trip = _trip(request, pk)
    stays = list(trip.stays.select_related("city").order_by("check_in_date", "id"))
    items = list(Item.objects.filter(day__trip=trip).select_related("day").order_by("day__date", "start_time", "id"))
    cards, without = [], []
    for plan in stays + items:
        is_stay = isinstance(plan, Stay)
        entry = {
            "plan": plan, "is_stay": is_stay, "name": (plan.name or plan.label) if is_stay else plan.title,
            "when": (f"{plan.check_in_date:%a} {plan.check_in_date.day} – {plan.check_out_date:%a} {plan.check_out_date.day} {plan.check_out_date:%b}"
                     if is_stay else f"{plan.day.date:%a} {plan.day.date.day} {plan.day.date:%b}"),
            "edit": reverse("manage:stay_edit" if is_stay else "manage:item_edit", args=[trip.pk, plan.pk]),
        }
        (cards if plan.name_local or plan.address_local else without).append(entry)
    return render(request, "manage/taxi_cards.html", _context(trip, "stays", cards=cards, without=without))


@staff_required
def trip_check_page(request, pk):
    """The trip check: the rules' findings (always fresh) and Claude's last review, run again on request."""
    trip = _trip(request, pk)
    if request.method == "POST":
        if not claude_read.enabled():
            messages.error(request, "Claude isn't set up on this site, so only the checks below ran.")
        elif trip_check.review(trip):
            messages.success(request, "Claude has reviewed the plan.")
        else:
            messages.error(request, "Claude didn't answer in time. Try again in a minute.")
        return redirect("manage:check", trip.pk)
    review = getattr(trip, "claude_check", None)
    context = _context(
        trip, "check", findings=trip_check.with_dates(trip_check.rules(trip)), review=review,
        review_findings=trip_check.with_dates(list(review.findings)) if review else [],
        review_stale=bool(review) and review.plan_key != trip_check.plan_key(trip_check.plan_text(trip)),
        claude=claude_read.enabled(),
    )
    return render(request, "manage/check.html", context)


def _stop_places(trip):
    """The trip's overnight stops that are places (cities), each with its guide (or None)."""
    stops = [stop for stop in presenters.stops(trip) if stop["place"]]
    found = {guide.place_id: guide for guide in PlaceGuide.objects.filter(place__in=[stop["place"] for stop in stops])}
    for stop in stops:
        stop["guide"] = found.get(stop["place"].pk)
    return stops


@staff_required
def guides_page(request, pk):
    trip = _trip(request, pk)
    public = trip.get_public_url()
    stops = _stop_places(trip)
    for stop in stops:
        stop["public_url"] = reverse("journeys:stop", args=[trip.slug, stop["place"].pk]) if trip.visibility == Trip.Visibility.PUBLIC else (
            reverse("journeys:shared_stop", args=[trip.share_token, stop["place"].pk]) if public else "")
    return render(request, "manage/guides.html", _context(trip, "guides", stops=stops, claude=claude_read.enabled()))


def _trip_stop(trip, place_pk):
    for stop in _stop_places(trip):
        if stop["place"].pk == place_pk:
            return stop
    raise Http404


@staff_required
@require_POST
def guide_draft(request, pk, place_pk):
    """Draft with Claude (or Draft again): the guide is saved unpublished, for checking."""
    trip = _trip(request, pk)
    stop = _trip_stop(trip, place_pk)
    if not claude_read.enabled():
        messages.error(request, "Claude isn't set up on this site, so guides have to be written by hand.")
        return redirect("manage:guide_edit", trip.pk, place_pk)
    guide = guides.draft(stop["place"], when=stop["first"], again=bool(stop["guide"]))
    if guide:
        messages.success(request, f"Claude drafted the guide to {stop['name']}. Check the facts, change anything that's off, then publish it.")
    else:
        messages.error(request, "Claude didn't answer in time. Try again in a minute.")
    return redirect("manage:guide_edit", trip.pk, place_pk)


@staff_required
def guide_edit(request, pk, place_pk):
    trip = _trip(request, pk)
    stop = _trip_stop(trip, place_pk)
    guide = stop["guide"] or PlaceGuide(place=stop["place"])
    form = PlaceGuideForm(request.POST or None, instance=guide)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Saved the guide to {stop['name']}" + (" (published)." if form.instance.is_published else " as a draft."))
        return redirect("manage:guides", trip.pk)
    return render(request, "manage/guide_form.html", _context(
        trip, "guides", form=form, stop=stop, guide=guide, claude=claude_read.enabled(), pinyin=guides.pinyin(stop["place"])))
