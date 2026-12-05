from django.db import migrations, models


class Migration(migrations.Migration):
    """When you plan to get to the hotel on the day you check in (the itinerary's day panel), apart from its check-in time."""

    dependencies = [("journeys", "0035_visible_on_itinerary")]

    operations = [
        migrations.AddField(
            model_name="stay",
            name="arrival_time",
            field=models.TimeField(
                blank=True, null=True, verbose_name="arrive at the hotel",
                help_text="When you plan to get there on the day you check in, for that day's plan (to leave bags before "
                          "check-in, say). Empty: at its check-in time. Moving the hotel in the itinerary's day panel sets it.",
            ),
        ),
    ]
