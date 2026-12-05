"""Receive forwarded booking confirmations by email.

Works with a Mailgun route ("forward" to this URL, form data) or anything that can
POST the raw email (Content-Type: message/rfc822): on the Hub, its mail service
(the Hub's deploy/mail/), or a Cloudflare Email Worker. The secret token in the URL
is required; a Mailgun signature is checked when MAILGUN_WEBHOOK_SIGNING_KEY is set;
INBOUND_ALLOWED_SENDERS limits who may forward. Emails land in the planner's Bookings
inbox for review.

A trip's own address (Trip.email_name, as china@TRIP_EMAIL_DOMAIN) files the email
under that trip, from the people planning it only: the address it was sent to comes
in X-Envelope-To (the mail service, a Worker), Mailgun's "recipient", or else the
email's To/Cc lines. Whatever received it may also say whether it could confirm the
sender (X-Hub-Mail-Verified: yes or no, from SPF and DKIM); "no" is turned away.

A workflow that reads someone's own mailbox (n8n, picking out travel sites' booking emails) passes each one to
inbound/email/ (no token in the address): the raw email as the body, the token as "Authorization: Bearer <token>" (so
the workflow keeps it as a credential), and in X-Inbound-Owner the address of the person whose mailbox it is. It goes
into their Bookings inbox, matched to one of their trips, with its real sender kept (Aaron, 5 Dec 2026).

GET ?to=<address> answers whether a trip has that address ({"trip": true/false}),
so the mail service can turn away a mistyped address before the email is sent.
With "Accept: application/json" a delivery is answered {"result", "message"}:
ok, empty, ignored, no_trip, not_allowed or unverified (the message says why,
for the bounce); otherwise in plain text, as before.
"""

import email.policy
import hashlib
import hmac
import logging
import time
from email.parser import BytesHeaderParser
from email.utils import getaddresses, parseaddr

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import booking_import
from .models import BookingImport, Trip

log = logging.getLogger(__name__)

WHY = {
    "no_trip": "No trip has this address. Check it in the trip's settings in the Trip Planner.",
    "not_allowed": "Only the people planning this trip can send to its address, from the email address they sign in with.",
    "unverified": "This email could not be confirmed as coming from its sender (SPF and DKIM), so it was not accepted.",
    "empty": "There was no text in this email to read.",
}


def _mailgun_signature_ok(post):
    timestamp, token, signature = post.get("timestamp", ""), post.get("token", ""), post.get("signature", "")
    if not (timestamp.isdigit() and token and signature) or abs(time.time() - int(timestamp)) > 15 * 60:
        return False
    expected = hmac.new(settings.MAILGUN_WEBHOOK_SIGNING_KEY.encode(), (timestamp + token).encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def _answer(request, result):
    """The reply to whatever delivered the email: JSON for the mail service (it bounces with the message), else plain text."""
    if "application/json" in request.headers.get("Accept", ""):
        return JsonResponse({"result": result, "message": WHY.get(result, "")})
    return HttpResponse(result if result in ("ok", "empty") else "ignored")  # look accepted, so senders learn nothing


def _recipients(request, raw=None):
    """The addresses the email was delivered to: what the mail service, a Worker or Mailgun says (the envelope), or else
    the email's own To, Cc, Delivered-To and X-Original-To lines."""
    found = [request.headers.get("X-Envelope-To", "") or (request.POST.get("recipient", "") if raw is None else "")]
    if not found[0]:
        if raw is not None:
            headers = BytesHeaderParser(policy=email.policy.compat32).parsebytes(raw)   # the header lines only
            lines = [str(v) for name in ("to", "cc", "delivered-to", "x-original-to") for v in headers.get_all(name, [])]
        else:
            lines = [request.POST.get(name, "") for name in ("To", "Cc")]
        found = [address for _name, address in getaddresses(lines)]
    out = []
    for value in found:
        for part in value.split(","):
            address = part.strip().lower()
            if address and "@" in address and address not in out:
                out.append(address)
    return out


@csrf_exempt
@require_http_methods(["GET", "POST"])
def inbound_email(request, token):
    if not settings.INBOUND_EMAIL_TOKEN or not constant_time_compare(token, settings.INBOUND_EMAIL_TOKEN):
        raise Http404
    if request.method == "GET":   # the mail service asking whether to take an email for this address at all
        return JsonResponse({"trip": Trip.for_email(request.GET.get("to", "")) is not None})

    # Who sent it first; its text (and attachments, which may go to Claude) only once the sender is accepted: read().
    if request.content_type == "message/rfc822":
        subject, sender = booking_import.email_headers(request.body)
        recipients = _recipients(request, request.body)

        def read():
            return booking_import.text_from_email(request.body)[2]
    else:
        if settings.MAILGUN_WEBHOOK_SIGNING_KEY and not _mailgun_signature_ok(request.POST):
            return HttpResponseForbidden("Bad signature")
        subject = request.POST.get("subject", "")
        sender = request.POST.get("from") or request.POST.get("sender", "")
        recipients = _recipients(request)

        def read():
            text = request.POST.get("body-plain") or booking_import.html_to_text(request.POST.get("body-html", ""))
            for upload in request.FILES.values():
                if upload.name.lower().endswith((".pdf", ".eml", ".html", ".htm", ".txt")):
                    text += "\n" + booking_import.text_from_upload(upload)[2]
            return text

    address = parseaddr(sender)[1].lower()
    if request.headers.get("X-Hub-Mail-Verified", "").lower() == "no":
        log.warning("Turned away a booking email from %s: its sender could not be confirmed (%s)", address or "unknown",
                    request.headers.get("X-Hub-Mail-Auth", "")[:200])
        return _answer(request, "unverified")
    listed = not settings.INBOUND_ALLOWED_SENDERS or address in settings.INBOUND_ALLOWED_SENDERS

    # Sent to a trip's own address: into that trip, from someone planning it.
    domain = settings.TRIP_EMAIL_DOMAIN
    trip = next((t for t in map(Trip.for_email, recipients) if t is not None), None)
    if trip is None and domain and any(r.endswith("@" + domain) for r in recipients):
        log.warning("Turned away a booking email to %s: no trip has that address", next(r for r in recipients if r.endswith("@" + domain)))
        return _answer(request, "no_trip")
    if trip is not None:
        planner = next((u for u in trip.planners() if u.is_active and u.email and u.email.lower() == address), None) if address else None
        if planner is None and (settings.HUB_MODE or not (settings.INBOUND_ALLOWED_SENDERS and listed)):
            log.warning("Turned away a booking email to %s from %s: not someone planning the trip", trip.email_address(), address or "unknown")
            return _answer(request, "not_allowed")
        text = read()
        if not text.strip():
            return _answer(request, "empty")
        BookingImport.objects.create(
            trip=trip, owner=planner, source=BookingImport.Source.EMAIL, subject=subject[:300], sender=sender[:200],
            text=booking_import.redact(booking_import.clean_text(text))[:200_000],
        )
        log.info("Received a booking email for %s: %s", trip.email_address(), subject[:80])
        return _answer(request, "ok")

    # Sent to the planner's one receiving address: into the inbox of whoever forwarded it, matched to one of their trips.
    return _answer(request, _into_inbox(address, subject, sender, read))


def _into_inbox(address, subject, sender, read, once=False):
    """Into the Bookings inbox of the person with this address (who forwarded it, or whose mailbox a workflow read),
    matched to one of their trips: ok, or ignored (not someone here), empty, or with once, duplicate (already in their
    inbox: a workflow may pass the same email on again). read() gives its text, asked for only once it's accepted."""
    listed = not settings.INBOUND_ALLOWED_SENDERS or address in settings.INBOUND_ALLOWED_SENDERS
    if not listed:
        log.warning("Ignored a forwarded email from %s (not an allowed sender)", address or "unknown")
        return "ignored"

    owner, trips = None, Trip.objects.all()
    if settings.HUB_MODE:
        # Into the inbox of the Hub person who forwarded it (their Hub email address), matched to one of their own trips.
        owner = get_user_model().objects.filter(email__iexact=address, username__startswith="hub-", is_active=True).first() if address else None
        if owner is None:
            log.warning("Ignored a forwarded email from %s (no Hub person has that address)", address or "unknown")
            return "ignored"
        trips = Trip.objects.owned_by(owner)
    text = read()
    if not text.strip():
        return "empty"
    kept = booking_import.redact(booking_import.clean_text(text))[:200_000]
    if once and BookingImport.objects.filter(owner=owner, source=BookingImport.Source.EMAIL, subject=subject[:300], sender=sender[:200], text=kept).exists():
        return "duplicate"
    trip = booking_import.guess_trip(booking_import.parse(text, subject=subject), trips)
    BookingImport.objects.create(trip=trip, owner=owner, source=BookingImport.Source.EMAIL, subject=subject[:300], sender=sender[:200], text=kept)
    log.info("Received a booking email: %s", subject[:80])
    return "ok"


RELAY_WHY = {
    "ignored": "Nobody here signs in with the address in X-Inbound-Owner, so there is no Bookings inbox to put it in.",
    "empty": WHY["empty"],
    "duplicate": "This email is already in that Bookings inbox.",
}


def _bearer(request):
    kind, _, value = request.headers.get("Authorization", "").partition(" ")
    return value.strip() if kind.lower() == "bearer" else ""


@csrf_exempt
@require_http_methods(["POST"])
def inbound_relay(request):
    """An email passed on by a workflow that reads someone's own mailbox (see the top of this file). The body is the raw
    email whatever its Content-Type, as Outlook's and Gmail's own "the whole message" downloads give it, attachments and
    all. Answered in JSON: {"result": ok, duplicate, empty or ignored, "message"}."""
    if not settings.INBOUND_EMAIL_TOKEN or not constant_time_compare(_bearer(request), settings.INBOUND_EMAIL_TOKEN):
        raise Http404
    subject, sender = booking_import.email_headers(request.body)
    owner = parseaddr(request.headers.get("X-Inbound-Owner", ""))[1].lower()
    result = _into_inbox(owner, subject, sender, lambda: booking_import.text_from_email(request.body)[2], once=True)
    return JsonResponse({"result": result, "message": RELAY_WHY.get(result, "")})
