from django.db import migrations, models


class Migration(migrations.Migration):
    """A day's own title on the itinerary, typed in (Aaron, 5 Dec 2026); empty, it's the location as before."""

    dependencies = [("journeys", "0038_leg_high_speed")]

    operations = [
        migrations.AddField(
            model_name="day",
            name="custom_title",
            field=models.CharField(
                blank=True, max_length=120, verbose_name="itinerary title",
                help_text="The day's title on the itinerary and the calendar, as you want it. Empty: the city you sleep in "
                          "(or an all-day activity).",
            ),
        ),
    ]
