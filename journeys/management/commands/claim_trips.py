"""Give every trip and booking import that has no owner yet to one person (deploy/hub/README.md).

Run once after bringing a planner database from its own server into the Hub, where every trip needs an owner:

    python manage.py claim_trips --hub-user 1      the Hub person with id 1 (their account is "hub-1")
    python manage.py claim_trips --username aaron  an existing planner account, by name

The Hub account is made if it does not exist yet; its name, email and role are filled in from the Hub the first time the
person opens the planner.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from journeys.models import BookingImport, Trip


class Command(BaseCommand):
    help = "Give every trip and booking import without an owner to one person."

    def add_arguments(self, parser):
        who = parser.add_mutually_exclusive_group(required=True)
        who.add_argument("--hub-user", type=int, help="the person's id in the Hub")
        who.add_argument("--username", help="an existing planner account")

    @transaction.atomic
    def handle(self, *args, hub_user=None, username=None, **options):
        User = get_user_model()
        if hub_user is not None:
            if hub_user <= 0:
                raise CommandError("--hub-user is a positive number.")
            user, created = User.objects.get_or_create(username=f"hub-{hub_user}")
            if created:
                user.set_unusable_password()
                user.save()
        else:
            user = User.objects.filter(username=username).first()
            if user is None:
                raise CommandError(f"No planner account called {username!r}.")
        trips = Trip.objects.filter(owner__isnull=True).update(owner=user)
        imports = BookingImport.objects.filter(owner__isnull=True).update(owner=user)
        self.stdout.write(f"{user.username} now owns {trips} more trip(s) and {imports} more booking import(s).")
