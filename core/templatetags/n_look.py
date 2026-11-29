"""Small helpers for the New look's own page layouts (templates/new/, core/looks.py)."""

from datetime import date

from django import template
from django.utils import timezone

register = template.Library()


@register.filter
def days_until(day):
    """Whole days from today to a date (negative once it has passed); None without one."""
    if not isinstance(day, date):
        return None
    return (day - timezone.localdate()).days


@register.filter
def count_true(items, attr):
    """How many of the items have the attribute (or key) set."""
    return sum(1 for item in items or () if (item.get(attr) if isinstance(item, dict) else getattr(item, attr, None)))


@register.filter
def percent(part, whole):
    """part as a whole-number percentage of whole, 0 to 100 (0 when whole is nothing)."""
    try:
        part, whole = float(part or 0), float(whole or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, round(part * 100 / whole))) if whole > 0 else 0


@register.filter
def mode_icon(mode):
    """The icon for a transport mode (css/n.css .n-i--*)."""
    return {"ferry": "boat", "shuttle": "bus", "other": "car", "hsr": "hsr"}.get(mode, mode or "car")


@register.filter
def soonest(trips):
    """The trip that starts next (today or later), or the one under way; None if every trip is over."""
    today = timezone.localdate()
    live = [t for t in trips or () if getattr(t, "end_date", None) and t.end_date >= today]
    return min(live, key=lambda t: t.start_date) if live else None


@register.filter
def upcoming(trips):
    today = timezone.localdate()
    return sorted((t for t in trips or () if t.end_date >= today), key=lambda t: t.start_date)


@register.filter
def past(trips):
    today = timezone.localdate()
    return [t for t in trips or () if t.end_date < today]


@register.filter
def times(n):
    """range(n), to draw n of something (a dot per leg)."""
    try:
        return range(max(0, min(int(n or 0), 400)))
    except (TypeError, ValueError):
        return range(0)
