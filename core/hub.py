"""The planner inside the Hub (settings.HUB_MODE; deploy/hub/README.md).

The Hub signs people in. Before passing a request on, the Hub's web server (Caddy) asks the Hub's gatekeeper whether this
visitor may have the page and copies its answer into these headers (anything a browser sent under the same names is
removed first):

    X-Hub-User   the person's id in the Hub          X-Hub-Role   "admin" or "member"
    X-Hub-Email  their email address                 X-Hub-Name   their name, percent-encoded

Caddy also adds X-Hub-Proxy-Key, a secret shared only with this app (settings.HUB_PROXY_KEY). Without the right key the
headers are ignored, so nothing else on the network can claim to be someone. Each Hub person gets a planner account
"hub-<id>" the first time they arrive; Hub admins are the planner's admins. The planner's own login is not used.
"""

import hmac
import json
import logging
import urllib.request
from urllib.parse import quote, unquote

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.shortcuts import redirect


def _person(meta):
    """The Hub person named in this request's headers, as a planner account; None when there is no trustworthy name."""
    key = meta.get("HTTP_X_HUB_PROXY_KEY", "")
    hub_id = meta.get("HTTP_X_HUB_USER", "")
    if not (settings.HUB_PROXY_KEY and key and hmac.compare_digest(key.encode(), settings.HUB_PROXY_KEY.encode())):
        return None
    if not hub_id.isdigit():
        return None
    admin = meta.get("HTTP_X_HUB_ROLE", "") == "admin"
    email = meta.get("HTTP_X_HUB_EMAIL", "")[:254]
    name = unquote(meta.get("HTTP_X_HUB_NAME", ""))[:150]
    User = get_user_model()
    user, created = User.objects.get_or_create(username=f"hub-{hub_id}", defaults={"email": email, "first_name": name})
    if created:
        user.set_unusable_password()   # Hub accounts never sign in with a planner password
    wanted = {"email": email, "first_name": name, "is_staff": admin, "is_superuser": admin, "is_active": True}
    changed = [field for field, value in wanted.items() if getattr(user, field) != value]
    if created or changed:
        for field in changed:
            setattr(user, field, wanted[field])
        user.save()
    return user


log = logging.getLogger(__name__)
# Straight to the Hub's service on its own network: no proxy from the environment.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def people():
    """Everyone the Hub lets open the planner, as [{"id": Hub id, "name": their name}] (never email addresses): who may be
    picked to plan a trip with someone ("Planning with"). Asked server to server (the Hub's server/src/routes/planner.js)
    with the key only the planner and the Hub's web server know. None when the Hub cannot be asked just now."""
    request = urllib.request.Request(settings.HUB_API + "/api/internal/planner/people",
                                     headers={"X-Hub-Proxy-Key": settings.HUB_PROXY_KEY, "Accept": "application/json"})
    try:
        with _opener.open(request, timeout=4) as response:
            data = json.load(response)
    except (OSError, ValueError) as error:
        log.warning("Could not ask the Hub who can plan trips: %s", error)
        return None
    found = data.get("people") if isinstance(data, dict) else None
    if not isinstance(found, list):
        return None
    out = []
    for p in found:
        if isinstance(p, dict) and type(p.get("id")) is int and p["id"] > 0 and isinstance(p.get("name"), str):
            out.append({"id": p["id"], "name": p["name"][:150]})
    return out


def send_email(hub_ids, subject, text, html, unsubscribe=None, kind="mail"):
    """Ask the Hub to email these Hub people (the planner's daily summary of a trip's changes: journeys/updates.py). The Hub
    sends to the address it has for each, and only to people whose account is active and who can still open the planner
    (the Hub's server/src/routes/planner.js), so the planner never needs anyone's address. Server to server, with the same
    key as people(). Returns {"sent": [ids], "skipped": [...], "email_ready": bool}, or None when the Hub can't be asked."""
    body = {"to": list(hub_ids), "subject": subject, "text": text, "html": html, "kind": kind}
    if unsubscribe:
        body["unsubscribe"] = unsubscribe
    request = urllib.request.Request(settings.HUB_API + "/api/internal/planner/mail", data=json.dumps(body).encode(), method="POST",
                                     headers={"X-Hub-Proxy-Key": settings.HUB_PROXY_KEY, "Content-Type": "application/json",
                                              "Accept": "application/json"})
    try:
        with _opener.open(request, timeout=60) as response:
            data = json.load(response)
    except (OSError, ValueError) as error:
        log.warning("Could not ask the Hub to send an email: %s", error)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("sent"), list):
        return None
    return {"sent": [i for i in data["sent"] if type(i) is int], "skipped": data.get("skipped") or [],
            "email_ready": bool(data.get("emailReady"))}


def hub_id(user):
    """The Hub person's id of a planner account ("hub-<id>"), or None for an account of the planner's own."""
    rest = user.username[4:] if user.username.startswith("hub-") else ""
    return int(rest) if rest.isdigit() else None


def account_for(person):
    """The planner account of a Hub person ({"id", "name"} from people()). Someone who has never opened the planner gets
    one now, with their name only; their email address and role arrive the first time they open it (_person)."""
    User = get_user_model()
    user, created = User.objects.get_or_create(username=f"hub-{person['id']}", defaults={"first_name": person["name"]})
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    return user


class HubIdentityMiddleware:
    """In HUB_MODE: request.user is the Hub person (or nobody), whatever the planner's own session says."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.HUB_MODE:
            return self.get_response(request)
        request.user = _person(request.META) or AnonymousUser()
        # The planner's own sign-in and sign-out pages hand over to the Hub's.
        if request.path_info.startswith("/manage/login"):
            return redirect("/auth/?next=" + quote(request.GET.get("next") or settings.HUB_BASE + "/manage/", safe="/"))
        if request.path_info.startswith("/manage/logout"):
            return redirect("/")
        return self.get_response(request)


def context(request):
    """hub_mode for templates, and hub_kit: load the Hub's shared kit (the corner menu) for people signed in to the Hub."""
    hub = settings.HUB_MODE
    return {"hub_mode": hub, "hub_kit": hub and getattr(request, "user", None) is not None and request.user.is_authenticated}
