"""The two looks: Original and New (the switch in the header; Aaron, 29 Nov 2026).

The New look has page layouts of its own, in templates/new/, under the same names as the Original's: new/manage/legs.html
is the New look's manage/legs.html. A page that has no New layout yet is drawn from the Original's template inside the
New look's frame (its base.html), so every page works in both looks. Which look a request gets is the "planner_look"
cookie that js/look.js sets with the switch (in the Hub, the choice itself is kept with the person's account by the
Hub's kit, and the page's head puts the cookie right if this browser has not caught up yet).

- LookMiddleware notes the look for the request (a context variable, so the template loader can see it).
- NewLookLoader finds templates/new/<name> for a New-look request; for anything else it finds nothing, and the usual
  loaders carry on. It keeps what it has compiled (except while DEBUG, so edits show at once).
- context() gives templates `look` ("new" or "original") and the cookie's path.
"""

import contextvars

from django.conf import settings
from django.template import TemplateDoesNotExist
from django.template.loaders.filesystem import Loader as FilesystemLoader

COOKIE = "planner_look"
NEW = "new"
ORIGINAL = "original"

_look = contextvars.ContextVar("planner_look", default=ORIGINAL)


def current():
    return _look.get()


def from_request(request):
    return NEW if request.COOKIES.get(COOKIE) == NEW else ORIGINAL


class LookMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.look = from_request(request)
        token = _look.set(request.look)
        try:
            response = self.get_response(request)
        finally:
            _look.reset(token)
        if hasattr(response, "headers"):
            response.headers.setdefault("Vary", "Cookie")
        return response


class NewLookLoader(FilesystemLoader):
    """The New look's own templates (templates/new/), for New-look requests only."""

    def __init__(self, engine, dirs=None):
        super().__init__(engine, dirs)
        self._compiled = {}

    def get_dirs(self):
        return [settings.BASE_DIR / "templates" / "new"] if current() == NEW else []

    def get_template(self, template_name, skip=None):
        if current() != NEW:
            raise TemplateDoesNotExist(template_name)
        if settings.DEBUG:
            return super().get_template(template_name, skip=skip)
        if template_name not in self._compiled:
            try:
                self._compiled[template_name] = super().get_template(template_name)
            except TemplateDoesNotExist:
                self._compiled[template_name] = None
        found = self._compiled[template_name]
        # One file per name here, so a template that skips it (one extending a template of the same name) gets nothing.
        if found is None or (skip and found.origin in skip):
            raise TemplateDoesNotExist(template_name)
        return found


def context(request):
    path = getattr(settings, "SESSION_COOKIE_PATH", "/") or "/"
    return {"look": getattr(request, "look", ORIGINAL), "look_cookie_path": path}
