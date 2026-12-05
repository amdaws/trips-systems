from django.db import migrations, models


class Migration(migrations.Migration):
    """The Bookings inbox's review: what the reviewer typed over what was read from the confirmation (5 Dec 2026)."""

    dependencies = [("journeys", "0036_stay_arrival_time")]

    operations = [
        migrations.AddField(
            model_name="bookingimport",
            name="edits",
            field=models.JSONField(
                blank=True, default=dict,
                help_text="What the reviewer typed over what was read from the confirmation ({detail: value}, dates as YYYY-MM-DD, "
                          "times as HH:MM), and 'kind' if they said it is a stay, an activity or transport.",
            ),
        ),
    ]
