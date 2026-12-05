"""Public/private per item becomes visible/hidden on the itinerary (Aaron, 5 Dec 2026).

Who can see a trip is now only the trip's own setting (private, unlisted or public); each transport,
activity and stay is instead visible (part of the itinerary, under its day) or hidden (only on its own
page). Every existing item starts visible. Activities can be marked all day. And the notes the
spreadsheet import wrote ("The spreadsheet says 'Guilin'; Guilin station is assumed (...). Please
confirm.") are taken out, at Aaron's request; any other words in those notes stay.
"""

import re

from django.db import migrations, models

HELP = ("Visible: part of the itinerary, under its day. Hidden: only on its own page (Transport, Activities or Stays). "
        "Who can see the trip at all is the trip's own setting (private, unlisted or public).")
SPREADSHEET = re.compile(r"\s*The spreadsheet says '[^']*';[^.()]*(?:\([^)]*\))?[^.]*\.(?:\s*Please confirm\.)?")


def forward(apps, schema_editor):
    for name in ("Leg", "Item", "Stay"):
        apps.get_model("journeys", name).objects.update(visible=True)
    Leg = apps.get_model("journeys", "Leg")
    for leg in Leg.objects.filter(models.Q(notes__icontains="The spreadsheet says") | models.Q(public_note__icontains="The spreadsheet says")):
        leg.notes = SPREADSHEET.sub("", leg.notes).strip()
        leg.public_note = SPREADSHEET.sub("", leg.public_note).strip()
        leg.save(update_fields=["notes", "public_note"])


class Migration(migrations.Migration):
    dependencies = [("journeys", "0034_trip_email_name")]

    operations = [
        migrations.RenameField("leg", "is_public", "visible"),
        migrations.RenameField("item", "is_public", "visible"),
        migrations.RenameField("stay", "is_public", "visible"),
        migrations.AlterField("leg", "visible", models.BooleanField("visible on the itinerary", default=True, help_text=HELP)),
        migrations.AlterField("item", "visible", models.BooleanField("visible on the itinerary", default=True, help_text=HELP)),
        migrations.AlterField("stay", "visible", models.BooleanField("visible on the itinerary", default=True, help_text=HELP)),
        migrations.AddField("item", "all_day", models.BooleanField(
            "all day", default=False,
            help_text="It takes the whole day: on the itinerary it becomes the day's title instead of the city you sleep in.")),
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
