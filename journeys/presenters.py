"""Turn a trip into what the pages show: the day-by-day plan, map data, stops, stays and activities.

Who's looking decides how things are shown; who may look at all is the trip's own setting (private,
unlisted with its secret link, or public). Each transport, stay and activity is also visible (part of
the itinerary, under its day) or hidden (only on its own page: Transport, Stays or Activities).
- Visitors (full=False) see every item. Flights show the airline and times rounded to the hour,
  trains the railway and times rounded up to the quarter hour, never the number; stays show the
  city and dates, never the hotel; metro and taxi directions are fine (no hotel position). A
  journey that starts or ends at a hotel (a taxi to the airport, say) reads "Hotel" in its city and
  isn't drawn on their map.
- The secret link, or the owner signed in (full=True), see exact times, numbers and hotel names,
  but no booking references, costs or private notes.
- The planner (private=True) sees everything, with edit links.
"""

import copy
import math
from collections import defaultdict
from datetime import datetime, time, timedelta

from .models import BLOCK_ORDER, Block, Item, Leg, Place
from . import metro, nights, transit, weather

MODE_LABELS = dict(Leg.Mode.choices)
BLOCK_LABELS = {
    Block.NIGHT: "Night",
    Block.MORNING: "Morning",
    Block.AFTERNOON: "Afternoon",
    Block.EVENING: "Evening",
}
BLOCK_HOURS = {Block.NIGHT: "00–06", Block.MORNING: "06–12", Block.AFTERNOON: "12–18", Block.EVENING: "18–24"}
ROUGH_MODES = (Leg.Mode.FLIGHT, Leg.Mode.TRAIN)  # shown with rounded times and no number to visitors


def date_label(trip, value, full, fmt="%a %-d %b %Y"):
    if trip.hide_dates and not full:
        return f"Day {(value - trip.start_date).days + 1}"
    return value.strftime(fmt)


def legs_for(trip, full=True, only_visible=False):
    legs = trip.legs.select_related("origin", "destination").order_by("depart_date", "depart_time", "id")
    return [show_leg(leg, full) for leg in (legs.filter(visible=True) if only_visible else legs)]


def _quarter_up(moment):
    return moment + timedelta(minutes=(-moment.minute) % 15)


def _nearest_hour(moment):
    return (moment + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)


def rough_time(moment, mode):
    """A time as visitors see it: a flight's to the nearest hour, a train's rounded up to the quarter hour."""
    return _nearest_hour(moment) if mode == Leg.Mode.FLIGHT else _quarter_up(moment)


def _duration(minutes):
    hours, minutes = divmod(minutes, 60)
    return " ".join(filter(None, [f"{hours} h" if hours else "", f"{minutes} min" if minutes else ""]))


def visitor_place(place):
    """A place as visitors see it at the end of a journey: a hotel becomes "Hotel" in its city, without
    its name (a stand-in copy: the leg keeps pointing at the same place and is never saved from here)."""
    if place.kind != Place.Kind.HOTEL:
        return place
    hidden = copy.copy(place)
    hidden.name, hidden.name_local, hidden.aliases = "Hotel", "", ""  # city_name is then its city, else "Hotel"
    return hidden


def show_leg(leg, exact):
    """Set what this viewer sees of a leg's times, number, ends and journey time (see the notes above)."""
    leg.hides_hotel = not exact and Place.Kind.HOTEL in (leg.origin.kind, leg.destination.kind)
    if leg.hides_hotel:
        leg.origin, leg.destination = visitor_place(leg.origin), visitor_place(leg.destination)
    leg.rough = not exact and leg.mode in ROUGH_MODES
    depart = leg.departs_at if leg.depart_time else None
    arrive = leg.arrives_at
    if leg.rough:
        depart, arrive = depart and rough_time(depart, leg.mode), arrive and rough_time(arrive, leg.mode)
    leg.shown_departs_at, leg.shown_arrives_at = depart, arrive
    leg.shown_depart = f"{depart:%H:%M}" if depart else ""
    leg.shown_arrive = f"{arrive:%H:%M}" if arrive else ""
    # Against the day it's listed on: a departure at 23:50 rounded up to ~00:00 still arrives "+1".
    leg.shown_next_day = bool(depart and arrive and arrive.date() > leg.depart_date)
    leg.shown_number = leg.number if exact else ""
    leg.shown_duration = ""
    if leg.depart_time and arrive and leg.arrives_at > leg.departs_at:
        minutes = (leg.arrives_at - leg.departs_at).total_seconds() / 60
        leg.shown_duration = _duration(math.ceil(minutes / 15) * 15 if leg.rough else round(minutes))
    return leg


def timeline(trip, private=False, full=False, activities=False, only_visible=False):
    """Days in order, each with its blocks of transport (and, with activities=True, the day's
    activities). Each flight, train or boat gets leg.transfers: the metro or taxi to the hotel
    after it and from the hotel before it. With only_visible, the itinerary's own view: what is
    hidden (only on its own page) is left out."""
    full = full or private
    moves = metro.transfers_by_leg(trip, exact=full)
    legs_by_date = defaultdict(list)
    for leg in legs_for(trip, full, only_visible):
        leg.transfers = moves.get(leg.pk)
        legs_by_date[leg.depart_date].append(leg)

    days, all_items = [], []
    night_names = nights.night_names(trip)  # where each night is spent, from the stays
    for day in trip.days.prefetch_related("items__place").order_by("date"):
        entries = defaultdict(list)
        for leg in legs_by_date.pop(day.date, []):
            entries[leg.block].append(("leg", leg.sort_key, leg))
        if activities:
            for item in day.items.all():
                if item.visible or not only_visible:
                    entries[item.block].append(("item", item.sort_key, item))
                    all_items.append(item)
        blocks = [
            {
                "key": block,
                "label": BLOCK_LABELS[block],
                "hours": BLOCK_HOURS[block],
                "entries": [{"type": kind, "obj": obj} for kind, _key, obj in sorted(entries[block], key=lambda e: e[1])],
            }
            for block in sorted(entries, key=lambda b: BLOCK_ORDER[b])
        ]
        days.append({
            "day": day,
            "number": day.number,
            "label": date_label(trip, day.date, full),
            "short_label": date_label(trip, day.date, full, "%a %-d %b"),
            "blocks": blocks,
            "night": night_names.get(day.date),
        })
    if all_items:
        metro.for_activities(trip, all_items, exact=full)  # how to get there from the night's hotel
    return days


MODE_GROUPS = {Leg.Mode.FLIGHT: "flight", Leg.Mode.TRAIN: "rail"}  # anything else: "road" (boats, buses, cars…)
MODE_WORDS = {
    "flight": ("flight", "flights"), "hsr": ("high-speed train", "high-speed trains"), "train": ("train", "trains"),
    "boat": ("boat", "boats"), "ferry": ("ferry", "ferries"), "bus": ("bus", "buses"), "shuttle": ("shuttle", "shuttles"),
    "car": ("car", "cars"), "metro": ("metro ride", "metro rides"), "walk": ("walk", "walks"), "other": ("transfer", "transfers"),
}


def _mode_summary(legs):
    """'2 flights', 'Car, 2 flights' or 'High-speed train, flight' for a day's journeys."""
    counts = {}
    for leg in legs:
        counts[leg.mode_class] = counts.get(leg.mode_class, 0) + 1
    if len(counts) == 1:
        (kind, count), = counts.items()
        return f"{count} {MODE_WORDS[kind][count != 1]}"
    parts = [MODE_WORDS[kind][0] if count == 1 else f"{count} {MODE_WORDS[kind][1]}" for kind, count in counts.items()]
    text = ", ".join(parts)
    return text[0].upper() + text[1:]


def _in_travel_order(legs):
    """Timed journeys by time; one without a time goes after the journey that ends where it starts
    (a shuttle from the station the train arrives at), else first."""
    ordered = [leg for leg in legs if leg.depart_time]
    for leg in (leg for leg in legs if not leg.depart_time):
        after = next((i for i, other in enumerate(ordered) if other.destination.city_name == leg.origin.city_name), None)
        ordered.insert(0 if after is None else after + 1, leg)
    return ordered


def _moves_text(transfers):
    """'Metro from Taipei · Metro to Hong Kong 1': the hotel transfers around a journey, in a line."""
    parts = []
    for slot, word in (("before", "from"), ("after", "to")):
        for move in (transfers or {}).get(slot, []):
            kind = "Metro" if move["metro"] else "Walk" if move["taxi"] and move["taxi"].get("walk") else "Taxi"
            parts.append(f"{kind} {word} {move['stay']}")
    return " · ".join(parts)


def itinerary(trip, full=False, stop_list=None):
    """The trip page's day list and journeys. Rows are travel days (with their journeys) and, between
    them, a band for each run of quiet days ("2–4 · Taipei · 4 nights"). Journeys carry what the
    details panel shows: the times and numbers this viewer may see, transfers and fare links."""
    stop_on = {}
    for stop in stop_list if stop_list is not None else stops(trip):
        for night in range(stop["nights"]):
            stop_on[stop["first"] + timedelta(days=night)] = stop
    rows, quiet, journeys = [], [], []

    def close_band():
        if not quiet:
            return
        first, last = quiet[0]["number"], quiet[-1]["number"]
        places = list(dict.fromkeys(day["night"]["name"] for day in quiet if day["night"]))
        text = ", ".join(places) if places else "No travel"
        stop = stop_on.get(quiet[0]["day"].date)
        if len(places) == 1 and stop:
            text += f" · {stop['nights']} night{'s' if stop['nights'] != 1 else ''}"
        rows.append({"band": True, "range": f"{first}–{last}" if last != first else str(first), "text": text})
        quiet.clear()

    for day in timeline(trip, full=full, only_visible=True):
        legs = _in_travel_order([entry["obj"] for block in day["blocks"] for entry in block["entries"] if entry["type"] == "leg"])
        if not legs:
            quiet.append(day)
            continue
        close_band()
        cities = []
        for leg in legs:
            leg.group = MODE_GROUPS.get(leg.mode, "road")
            leg.moves = _moves_text(leg.transfers)
            leg.day_number, leg.day_label = day["number"], day["short_label"]
            journeys.append(leg)
            for city in (leg.origin.city_name, leg.destination.city_name):
                if not cities or cities[-1] != city:
                    cities.append(city)
        rows.append({
            "band": False, "number": day["number"], "date": day["day"].date, "hide_date": trip.hide_dates and not full,
            "title": " → ".join(cities), "summary": _mode_summary(legs), "legs": legs,
            "kinds": list(dict.fromkeys(leg.mode_class for leg in legs)),
            "groups": " ".join(sorted({leg.group for leg in legs})),
        })
    close_band()
    return rows, journeys


def stay_list(trip, full=False):
    """The trip's stays, with their metro and taxi transfers (stay.metro_view; for visitors, no hotel position)."""
    stays = metro.for_stays(trip, trip.stays.select_related("city", "location"), exact=full)
    for stay in stays:
        stay.day_number = (stay.check_in_date - trip.start_date).days + 1
    return stays


def weather_text(entry):
    """'Typical 15–19 °C · rain 42% of days', or '' without weather."""
    found = (entry.data or {}).get("summary") if entry else None
    if not found:
        return ""
    text = f"{'Forecast' if entry.kind == 'forecast' else 'Typical'} {found['min']}–{found['max']} °C"
    return text + (f" · rain {found['rain_share']}% of days" if found.get("rain_share") is not None else "")


def stay_extras(trip, stays, full=False):
    """Add to each stay what the Stays pages show beside it: the trip days it covers (first_day,
    last_day), the weather for its city on those nights, whether its check-in and check-out times
    may be shown, and the activities planned on its days."""
    weather_for = {}
    for stop in stops(trip):
        for stay in stop["stays"]:
            weather_for[stay.pk] = stop["weather"]
    items = Item.objects.filter(day__trip=trip).select_related("day").order_by("day__date", "order", "start_time", "id")
    items = list(items)
    for stay in stays:
        stay.first_day = (stay.check_in_date - trip.start_date).days + 1
        stay.last_day = (stay.check_out_date - trip.start_date).days + 1
        stay.weather = weather_for.get(stay.pk)
        stay.weather_text = weather_text(stay.weather)
        stay.show_times = True
        stay.planned = [item for item in items if stay.check_in_date <= item.day.date < stay.check_out_date]
    return stays


def stay_cards(trip, full=False):
    """The public Stays page: every stay, with its metro or taxi transfers; visitors get its city, days,
    weather and the way there, never the hotel (its name and address are for full viewers only)."""
    cards = sorted(stay_list(trip, full), key=lambda stay: (stay.check_in_date, stay.id))
    for card in cards:
        card.city_label, card.city_local = nights.city_of(card)[:2]
    return stay_extras(trip, cards, full)


def activity_days(trip, full=False):
    """The activities this viewer may see, by day (with the city that night's stay is in), with
    directions from that night's hotel."""
    items = Item.objects.filter(day__trip=trip).select_related("day", "place").order_by("day__date", "order", "start_time", "id")
    items = metro.for_activities(trip, items, exact=full)
    night_names = nights.night_names(trip)
    days = []
    for item in items:
        if not days or days[-1]["day"] != item.day:
            days.append({"day": item.day, "label": date_label(trip, item.day.date, full, "%a %-d %b"),
                         "night": night_names.get(item.day.date), "items": []})
        days[-1]["items"].append(item)
    return days


def day_titles(trip):
    """{date: title} for a trip's days, as the planner's itinerary and the activity form's day list show them:
    a title typed in for the day (Day.custom_title), else the title of a visible activity marked all day, else the city
    slept in that night (Aaron, 5 Dec 2026), else, with no stay that night, where the day's visible travel ends."""
    titles = {}
    for leg in trip.legs.filter(visible=True).select_related("destination").order_by("depart_date", "depart_time", "id"):
        titles[leg.depart_date] = leg.destination.city_name
    titles.update({night: nights.city_of(stay)[0] for night, stay in nights.by_night(trip).items()})
    all_day = Item.objects.filter(day__trip=trip, all_day=True, visible=True).select_related("day")
    for item in sorted(all_day, key=lambda i: (i.day.date, i.start_time or time(0), i.order, i.id), reverse=True):
        titles[item.day.date] = item.title   # the earliest wins
    titles.update(dict(trip.days.exclude(custom_title="").values_list("date", "custom_title")))   # a title typed in wins over all
    return titles


BLOCK_START = {Block.NIGHT: time(0), Block.MORNING: time(6), Block.AFTERNOON: time(12), Block.EVENING: time(18)}
EVENT_ORDER = {"leg": 1, "item": 2, "check_in": 3}
MOVE_ICONS = {"flight": "plane", "hsr": "train", "train": "train", "metro": "metro", "boat": "boat", "ferry": "boat",
              "walk": "walk", "bus": "bus", "shuttle": "bus"}


def planner_days(trip):
    """The planner's itinerary (the New look's trip page): each day with only what is visible on the itinerary.
    The short list shows its date, its title (day_titles), its journeys ("Guilin → Chengdu", with a plane or train),
    where it sleeps ("Guilin (Ritz-Carlton)", a hidden stay by its city alone) and its first three timed activities.
    The day panel shows its stays at the top (the hotel you leave with its check-out time, the one you arrive at with
    its check-in time and the way there by metro; on other days, the one you're staying in), all-day activities, then
    everything else by time: journeys, activities and the hotel you arrive at (at its planned arrival, else its check-in
    time). Activities and that hotel can be moved (day_moves.py): each event has a key ("item:12") and, for fitting a
    moved one between its neighbours, where it sorts (`at`) and when it ends (`end`, minutes, or None)."""
    titles = day_titles(trip)
    sleeping = nights.by_night(trip)
    stays = metro.for_stays(trip, trip.stays.filter(visible=True).select_related("city", "location"))
    days = timeline(trip, private=True, activities=True, only_visible=True)
    for day in days:
        date_ = day["day"].date
        legs, items = [], []
        for block in day["blocks"]:
            for entry in block["entries"]:
                (legs if entry["type"] == "leg" else items).append(entry["obj"])
        legs = _in_travel_order(legs)
        for leg in legs:
            leg.icon = MOVE_ICONS.get(leg.mode_class, "car")
        all_day = [item for item in items if item.all_day]
        timed = sorted((item for item in items if not item.all_day), key=lambda i: (i.start_time is None, i.sort_key))
        stay = sleeping.get(date_)
        shown_stay = stay if stay and stay.visible else None
        # In the day's order: by time, or, without one, from the start of its part of the day; at the same time,
        # travel, then plans, then into the hotel.
        events = [_event("leg", leg, leg.depart_time, leg.depart_time or BLOCK_START[leg.block], _leg_end(leg)) for leg in legs]
        events += [_event("item", item, item.start_time, item.start_time or BLOCK_START[item.block], _item_end(item)) for item in timed]
        arriving = [s for s in stays if s.check_in_date == date_]
        for s in arriving:
            at = s.arrival_time or s.check_in_time
            events.append(_event("check_in", s, at, at or time(15), None, key=f"stay:{s.pk}",
                                 moved=s.arrival_time is not None and s.arrival_time != s.check_in_time))
        events.sort(key=lambda e: (e["at"], EVENT_ORDER[e["kind"]]))
        leaving = [s for s in stays if s.check_out_date == date_]
        staying = [s for s in stays if s.check_in_date < date_ < s.check_out_date]
        day.update({
            "date": date_,
            "title": titles.get(date_) or (legs[-1].destination.city_name if legs else ""),
            "legs": legs,
            "sleep": ({"city": nights.city_of(stay)[0], "name": shown_stay.name or shown_stay.label if shown_stay else ""} if stay else None),
            "preview": timed[:3],
            "more": max(0, len(timed) - 3),
            "all_day": all_day,
            "events": events,
            "stays": ([_stay_row("out", s, time=s.check_out_time) for s in leaving]
                      + [_stay_row("in", s, time=s.check_in_time) for s in arriving]
                      + [_stay_row("staying", s, night=(date_ - s.check_in_date).days + 1) for s in staying]),
        })
    return days


def _stay_row(kind, stay, exact=True, **extra):
    """A line of the day panel's stays: the hotel's name, then its label, city and (arriving) nights. Visitors (not
    exact) get the city in the hotel's place, never its name."""
    nights_text = f"{stay.nights} night{'s' if stay.nights != 1 else ''}" if kind == "in" else ""
    if exact:
        city = stay.city.name if stay.city and stay.city.name not in stay.label else ""
        name, parts = stay.name or stay.label, [stay.label if stay.name else "", city, nights_text]
    else:
        name = nights.city_of(stay)[0]
        parts = [stay.label if stay.label != name else "", nights_text]
    return {"kind": kind, "stay": stay, "name": name, "nights": stay.nights, "meta": " · ".join(part for part in parts if part), **extra}


def visitor_days(trip, full=False):
    """A trip's days as its public Calendar page shows them (a visitor, or with full, its secret link or planner):
    what is visible on the itinerary, with the visitor rules (legs as show_leg leaves them: rounded times, no
    numbers; stays by their city, never the hotel). The same shape as planner_days, read only: each day's number,
    date, title, stays rows, all-day activities and the rest by time (journeys and activities)."""
    titles = day_titles(trip)
    stays = metro.for_stays(trip, trip.stays.filter(visible=True).select_related("city", "location"), exact=full)
    days = timeline(trip, full=full, activities=True, only_visible=True)
    for day in days:
        date_ = day["day"].date
        legs, items = [], []
        for block in day["blocks"]:
            for entry in block["entries"]:
                (legs if entry["type"] == "leg" else items).append(entry["obj"])
        legs = _in_travel_order(legs)
        for leg in legs:
            leg.icon = MOVE_ICONS.get(leg.mode_class, "car")
        all_day = [item for item in items if item.all_day]
        events = [_event("leg", leg, None, leg.depart_time or BLOCK_START[leg.block], None) for leg in legs]   # shown as leg.shown_depart
        events += [_event("item", item, item.start_time, item.start_time or BLOCK_START[item.block], None) for item in items if not item.all_day]
        events.sort(key=lambda e: (e["at"], EVENT_ORDER[e["kind"]]))
        day.update({
            "date": date_,
            "title": titles.get(date_) or (legs[-1].destination.city_name if legs else ""),
            "legs": legs,
            "all_day": all_day,
            "events": events,
            "stays": ([_stay_row("out", s, full, time=s.check_out_time) for s in stays if s.check_out_date == date_]
                      + [_stay_row("in", s, full, time=s.check_in_time) for s in stays if s.check_in_date == date_]
                      + [_stay_row("staying", s, full, night=(date_ - s.check_in_date).days + 1) for s in stays
                         if s.check_in_date < date_ < s.check_out_date]),
        })
    return days


# The Calendar page (Aaron, 5 Dec 2026): each date of the trip with a dot for each kind of plan on it.
CALENDAR_KINDS = [("flight", "Flight"), ("hsr", "High-speed train"), ("train", "Train"), ("boat", "Boat"), ("road", "Road"), ("item", "Activity"),
                  ("stay", "Check in or out")]
CALENDAR_MODE = {"flight": "flight", "hsr": "hsr", "train": "train", "metro": "train", "boat": "boat", "ferry": "boat"}
CALENDAR_WORDS = {"flight": ("flight", "flights"), "hsr": ("high-speed train", "high-speed trains"), "train": ("train", "trains"), "boat": ("boat", "boats"), "road": ("drive or ride", "drives and rides"),
                  "item": ("activity", "activities"), "stay": ("check-in or out", "check-ins and outs")}


def calendar_months(days, today=None):
    """Months for the Calendar page from a trip's days (planner_days or visitor_days): each a list of weeks, Monday
    first, each week 7 cells {"date", "day" (the trip's day, or None outside the trip), "kinds" (the dots, in the
    legend's order), "said" (what the dots mean, in words), "today"}."""
    if not days:
        return []
    by_date = {day["date"]: day for day in days}
    for day in days:   # how many plans, for the list of dates with plans (the Original look)
        day["count"] = sum(_calendar_counts(day).values())
    first, last = days[0]["date"], days[-1]["date"]
    months, start = [], first.replace(day=1)
    while start <= last:
        following = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        cursor, weeks = start - timedelta(days=start.weekday()), []
        while cursor < following:
            week = []
            for _ in range(7):
                day = by_date.get(cursor) if cursor.month == start.month else None
                counts = _calendar_counts(day) if day else {}
                week.append({
                    "date": cursor, "in_month": cursor.month == start.month, "day": day, "today": cursor == today,
                    "kinds": [kind for kind, _label in CALENDAR_KINDS if counts.get(kind)],
                    "said": ", ".join(f"{n} {CALENDAR_WORDS[k][n != 1]}" for k, _label in CALENDAR_KINDS for n in [counts.get(k, 0)] if n),
                })
                cursor += timedelta(days=1)
            weeks.append(week)
        months.append({"first": start, "weeks": weeks})
        start = following
    return months


def _calendar_counts(day):
    counts = defaultdict(int)
    for leg in day["legs"]:
        counts[CALENDAR_MODE.get(leg.mode_class, "road")] += 1
    counts["item"] += len(day["all_day"]) + sum(1 for event in day["events"] if event["kind"] == "item")
    counts["stay"] += sum(1 for row in day["stays"] if row["kind"] in ("in", "out"))
    return counts


def _event(kind, obj, shown, at, end, key=None, moved=False):
    return {"kind": kind, "obj": obj, "time": shown, "at": at, "end": end, "key": key or f"{kind}:{obj.pk}",
            "movable": kind != "leg", "moved": moved}


def _leg_end(leg):
    """When a journey ends, if that is later the same day."""
    same_day = leg.arrive_date in (None, leg.depart_date)
    return leg.arrive_time if same_day and leg.depart_time and leg.arrive_time and leg.arrive_time >= leg.depart_time else None


def _item_end(item):
    return item.end_time if item.start_time and item.end_time and item.end_time > item.start_time else None


def stops(trip):
    """Overnight stops in order, from the stays: consecutive nights in one city become one stop,
    named after the city (every viewer sees it, never the hotel), with weather where there's a city."""
    result = []
    for index, stop in enumerate(nights.stops(trip), start=1):
        place, first, last = stop["place"], stop["first"], stop["last"]
        result.append({
            "index": index,
            "name": stop["name"],
            "local": stop["local"],
            "place": place,
            "first": first,
            "last": last,
            "nights": (last - first).days + 1,
            "weather": weather.for_stop(place, first, last) if place else None,
            "stays": stop["stays"],
        })
    return result


def leg_times(leg):
    """'00:50–07:20', or 'about 01:00–07:30' for visitors (call show_leg first)."""
    if not leg.shown_depart:
        return ""
    text = ("about " if leg.rough else "") + leg.shown_depart
    if leg.shown_arrive:
        text += "–" + leg.shown_arrive + (" (+1)" if leg.shown_next_day else "")
    return text


def map_data(trip, private=False, full=False):
    """JSON for the trip map: the legs this viewer may see with their drawn paths, the overnight
    stops, and the metro routes to and from the stays they may see (hotels pinned for full viewers)."""
    full = full or private
    legs = []
    for leg in legs_for(trip, full):
        if leg.hides_hotel:
            continue  # its path would start or end at the hotel
        entry = {
            "id": leg.pk,
            "mode": leg.mode,
            "mode_label": leg.mode_label,
            "high_speed": leg.is_high_speed,
            "group": MODE_GROUPS.get(leg.mode, "road"),
            "path": leg.path or [leg.origin.coords, leg.destination.coords],
            "approx": leg.path_status != Leg.PathStatus.OK,
            "from": leg.origin.name,
            "from_local": leg.origin.name_local,
            "from_pinyin": leg.origin.pinyin,
            "from_city": leg.origin.city_name,
            "to": leg.destination.name,
            "to_local": leg.destination.name_local,
            "to_pinyin": leg.destination.pinyin,
            "to_city": leg.destination.city_name,
            "day": (leg.depart_date - trip.start_date).days + 1,
            "date": date_label(trip, leg.depart_date, full, "%a %-d %b"),
            "times": leg_times(leg),
            "duration": ("about " if leg.rough else "") + leg.shown_duration if leg.shown_duration else "",
            "operator": leg.operator,
            "note": leg.public_note,
        }
        if full:
            entry["number"] = leg.number
        if private:
            entry.update({"status": leg.get_status_display(), "seat": leg.seat_class})
        legs.append(entry)

    stop_list, pins = [], hotel_pins(trip, full)
    placed = {pin["id"] for pin in pins if pin.get("lat") is not None}
    stop_of = {}
    for stop in stops(trip):
        for stay in stop["stays"]:
            stop_of[stay.pk] = stop
    for pin in pins:  # full viewers: the hotel pin carries its city's number and name, instead of a marker of its own
        stop = stop_of.get(pin["id"])
        if stop and pin.get("lat") is not None:
            pin.update({"index": stop["index"], "city": stop["name"], "city_local": stop["local"], "nights": stop["nights"],
                        "weather": weather_text(stop["weather"])})
    for stop in stops(trip):
        place = stop["place"]
        if not place:
            continue  # a stay without a city: the hotel's own position is never a map pin for its city
        if any(stay.pk in placed for stay in stop["stays"]):
            continue  # labelled on the hotel pin
        stop_list.append({
            "index": stop["index"],
            "name": stop["name"],
            "local": stop["local"],
            "lat": place.lat,
            "lon": place.lon,
            "nights": stop["nights"],
            "dates": (
                date_label(trip, stop["first"], full, "%-d %b")
                + ("" if stop["first"] == stop["last"] else " – " + date_label(trip, stop["last"] + timedelta(days=1), full, "%-d %b"))
            ),
            "days": [(stop["first"] - trip.start_date).days + 1 + i for i in range(stop["nights"])],
        })
    return {"legs": legs, "stops": stop_list, "stays": pins, "lines": transit.map_lines(timetable_networks(trip, full))}


def timetable_networks(trip, full=True):
    """Brisbane, Melbourne or Sydney, where the trip stays or travels on the ground (not just flies).
    Every viewer sees each night's city and every journey, so all of them count."""
    points = [stay.city.coords for stay in trip.stays.select_related("city") if stay.city]
    for leg in trip.legs.exclude(mode=Leg.Mode.FLIGHT).select_related("origin", "destination"):
        points += [leg.origin.coords, leg.destination.coords]
    return transit.networks_near(points)


def hotel_pins(trip, full=True):
    """Each stay this viewer may see, with its nearest metro station and metro routes. Full viewers
    also get the hotel itself (name, address and map position); visitors never do."""
    pins = []
    for stay in stay_list(trip, full):
        view = stay.metro_view or {}
        pin = {
            "id": stay.pk,
            "label": stay.label,  # never the hotel's name: Stay.save() sees to that
            "dates": date_label(trip, stay.check_in_date, full, "%-d %b") + " – " + date_label(trip, stay.check_out_date, full, "%-d %b"),
            "days": [(stay.check_in_date - trip.start_date).days + 1 + i for i in range(stay.nights)],
            "metro": view.get("station"),
            "arrival": view.get("arrival"),
            "departure": view.get("departure"),
            "network": view.get("network", ""),
            "map_url": view.get("map_url", ""),
            "map_label": view.get("map_label", ""),
        }
        if full and stay.location:
            pin.update({"name": stay.name, "address": stay.address, "lat": stay.location.lat, "lon": stay.location.lon})
        elif not (pin["metro"] or pin["arrival"] or pin["departure"]):
            continue
        pins.append(pin)
    return pins


def summary(trip, full=True):
    legs = legs_for(trip, full)
    by_mode = defaultdict(int)
    for leg in legs:
        by_mode[leg.mode] += 1
    cities = {stop["place"].pk if stop["place"] else stop["name"].lower() for stop in stops(trip)}  # stays without a city count by name
    return {
        "days": trip.duration_days,
        "cities": len(cities),
        "flights": by_mode[Leg.Mode.FLIGHT],
        "trains": by_mode[Leg.Mode.TRAIN],
        "other_legs": sum(n for mode, n in by_mode.items() if mode not in (Leg.Mode.FLIGHT, Leg.Mode.TRAIN)),
    }


def countdown(trip, full, now=None):
    """The countdown above the itinerary: the time left until it ends (by default the first
    departure), then which day of the trip it is, and nothing once the trip is over. Visitors
    don't get it on trips that hide their dates: it would give the date away."""
    from django.utils import timezone

    if not trip.show_countdown or (trip.hide_dates and not full):
        return None
    now = now or timezone.now()
    zone, target = trip.countdown_zone(), trip.countdown_target()
    rough = not full and not trip.countdown_to  # visitors see the departure rounded, as on the itinerary
    first = trip.first_departure()
    if rough:
        target = rough_time(target.astimezone(zone), first.mode if first else None).replace(second=0, microsecond=0)
    end = datetime.combine(trip.end_date + timedelta(days=1), time(0), tzinfo=zone)
    if now >= end:
        return None
    if now >= target:
        day = (now.astimezone(zone).date() - trip.start_date).days + 1
        return {"underway": True, "day": max(1, min(day, trip.duration_days)), "of": trip.duration_days}
    left = int((target - now).total_seconds())
    local = target.astimezone(zone)
    return {
        "target": target.isoformat(), "days": left // 86400, "hours": left % 86400 // 3600, "minutes": left % 3600 // 60, "seconds": left % 60,
        "label": trip.countdown_label or "until the trip starts",
        "when": local.strftime("%a %-d %b %Y, ") + ("about " if rough else "") + local.strftime("%H:%M")
                + (f" {(first.origin.city_name if full else first.origin.visitor_city_name)} time" if first else f" {local:%Z}"),
    }
